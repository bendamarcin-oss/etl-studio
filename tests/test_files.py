"""Pliki: wiele plików CSV/Excel naraz, zapis do Excela, import folderu z archiwizacją."""

import json
import shutil
import sqlite3
from pathlib import Path

import polars as pl
import pytest

from etl_studio import engine
from etl_studio.model import Flow

EXAMPLES = Path(__file__).parent.parent / "examples" / "folder"


def _flow(nodes, edges, kind="data", parameters=None):
    return Flow.model_validate({
        "id": "t", "name": "t", "kind": kind, "parameters": parameters or {},
        "nodes": [{"id": i, "type": t, "config": c, "position": {"x": 0, "y": 0}} for i, t, c in nodes],
        "edges": [{"from": a, "to": b} for a, b in edges],
    })


def test_csv_pattern_concatenates_files_with_file_column(tmp_path):
    (tmp_path / "a.csv").write_text("x;y\n1;a\n2;b\n")
    (tmp_path / "b.csv").write_text("x;z\n3;c\n")
    out = tmp_path / "out.parquet"
    flow = _flow(
        [("src", "source.csv", {"path": str(tmp_path / "*.csv"), "separator": ";", "file_column": "plik"}),
         ("dst", "target.parquet", {"path": str(out)})],
        [("src.out", "dst.in")],
    )
    assert engine.run(flow).ok
    df = pl.read_parquet(out).sort("x")
    assert df["plik"].to_list() == ["a.csv", "a.csv", "b.csv"]
    assert df["z"].to_list() == [None, None, "c"]


def test_missing_files_error_or_empty(tmp_path):
    src = {"path": str(tmp_path / "brak" / "*.csv")}
    nodes = lambda cfg: [("src", "source.csv", cfg), ("dst", "target.csv", {"path": str(tmp_path / "o.csv")})]  # noqa: E731
    res = engine.run(_flow(nodes(src), [("src.out", "dst.in")]))
    assert not res.ok and "Brak plików" in res.stats("src").error
    res = engine.run(_flow(nodes({**src, "empty_if_none": True}), [("src.out", "dst.in")]))
    assert res.ok and res.stats("dst").message == "brak danych"
    assert not (tmp_path / "o.csv").exists()


def test_excel_target_and_source_roundtrip(tmp_path):
    xlsx = tmp_path / "r" / "raport.xlsx"
    rows = [{"kod": "USD", "kurs": 4.0512}, {"kod": "EUR", "kurs": 4.2733}]
    write = lambda sheet, mode, data: engine.run(_flow(  # noqa: E731
        [("src", "source.inline", {"rows": data}),
         ("xl", "target.excel", {"path": str(xlsx), "sheet": sheet, "if_exists": mode})],
        [("src.out", "xl.in")],
    ))
    assert write("Kursy", "replace_file", rows).ok
    assert write("Inne", "replace_sheet", [{"a": 1}]).ok
    assert write("Kursy", "replace_sheet", rows[:1]).ok
    sheets = pl.read_excel(xlsx, sheet_id=0)
    assert list(sheets) == ["Kursy", "Inne"]
    assert sheets["Kursy"].to_dicts() == rows[:1]
    assert write("Nowy", "replace_file", [{"a": 2}]).ok
    assert list(pl.read_excel(xlsx, sheet_id=0)) == ["Nowy"]


def test_excel_source_skip_rows_pattern(tmp_path):
    import xlsxwriter

    for name, val in (("s1.xlsx", 1), ("s2.xlsx", 2)):
        with xlsxwriter.Workbook(str(tmp_path / name)) as wb:
            ws = wb.add_worksheet()
            ws.write_row(0, 0, ["Raport sprzedaży"])
            ws.write_row(2, 0, ["kod", "ilosc"])
            ws.write_row(3, 0, ["A", val])
    out = tmp_path / "o.parquet"
    flow = _flow(
        [("src", "source.excel", {"path": str(tmp_path / "s*.xlsx"), "skip_rows": 2, "file_column": "plik"}),
         ("dst", "target.parquet", {"path": str(out)})],
        [("src.out", "dst.in")],
    )
    res = engine.run(flow)
    assert res.ok, res.nodes
    assert pl.read_parquet(out).sort("plik").to_dicts() == [
        {"kod": "A", "ilosc": 1, "plik": "s1.xlsx"}, {"kod": "A", "ilosc": 2, "plik": "s2.xlsx"}]


def test_file_task_timestamp_and_exact_name(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    odd = src / "raport [1].txt"
    odd.write_text("x")
    flow = _flow([("mv", "task.file", {"operation": "move", "source": str(odd), "target": str(tmp_path / "arch"),
                                       "add_timestamp": True})], [], kind="control")
    res = engine.run(flow)
    assert res.ok, res.nodes
    moved = list((tmp_path / "arch").iterdir())
    assert len(moved) == 1 and moved[0].name.startswith("raport [1]_") and moved[0].suffix == ".txt"


def test_folder_example_imports_and_archives(tmp_path):
    import xlsxwriter

    flows = tmp_path / "flows"
    shutil.copytree(EXAMPLES, flows)
    inbox = tmp_path / "wejscie"
    inbox.mkdir()
    for name, rows in (("styczen.xlsx", [["a", 1], ["b", 2]]), ("luty.xlsx", [["c", 3]])):
        with xlsxwriter.Workbook(str(inbox / name)) as wb:
            ws = wb.add_worksheet()
            ws.write_row(0, 0, ["nazwa", "wartosc"])
            for i, r in enumerate(rows, 1):
                ws.write_row(i, 0, r)
    (inbox / "zepsuty.xlsx").write_text("to nie jest Excel")
    params = {"wejscie": str(inbox), "archiwum": str(tmp_path / "archiwum"), "bledy": str(tmp_path / "bledy"),
              "baza": str(tmp_path / "import.sqlite")}
    loop = Flow.model_validate(json.loads((flows / "folder_excel.json").read_text(encoding="utf-8")))
    res = engine.run(loop, params=params, flows_dir=flows)
    # Zepsuty plik trafia do „bledy”, a pętla zgłasza błąd jednej iteracji; dobre pliki są zaimportowane.
    assert not res.ok
    assert "1 z 3 iteracji" in res.stats("pliki").error
    assert list(inbox.iterdir()) == []
    assert sorted(p.name.split("_")[0] for p in (tmp_path / "archiwum").iterdir()) == ["luty", "styczen"]
    assert [p.name.split("_")[0] for p in (tmp_path / "bledy").iterdir()] == ["zepsuty"]
    with sqlite3.connect(tmp_path / "import.sqlite") as con:
        assert sorted(con.execute("SELECT plik, nazwa, wartosc FROM import_excel").fetchall()) == [
            ("luty.xlsx", "c", 3), ("styczen.xlsx", "a", 1), ("styczen.xlsx", "b", 2)]


@pytest.mark.parametrize("name", ["folder_excel", "folder_excel_plik", "folder_excel_import"])
def test_folder_examples_valid(name, tmp_path):
    flows = tmp_path / "flows"
    shutil.copytree(EXAMPLES, flows)
    flow = Flow.model_validate(json.loads((flows / f"{name}.json").read_text(encoding="utf-8")))
    assert engine.validate(flow) == []
