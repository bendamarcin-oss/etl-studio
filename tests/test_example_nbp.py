"""Przykład NBP: przepływ danych z /examples/nbp na odpowiedzi API podstawionej w teście i SQLite."""

import json
from datetime import date
import shutil
from pathlib import Path

import httpx
import sqlalchemy as sa

from etl_studio import engine
from etl_studio.components.sources import RestSource
from etl_studio.model import Flow

EXAMPLES = Path(__file__).parent.parent / "examples" / "nbp"
NBP = [
    {"table": "B", "no": "047/B/2026", "effectiveDate": "2026-11-25",
     "rates": [{"currency": "afgani (Afganistan)", "code": "AFN", "mid": 0.0551},
               {"currency": "dram (Armenia)", "code": "AMD", "mid": 0.0095}]},
    {"table": "B", "no": "048/B/2026", "effectiveDate": "2026-12-02",
     "rates": [{"currency": "afgani (Afganistan)", "code": "AFN", "mid": 0.0571},
               {"currency": "dram (Armenia)", "code": "AMD", "mid": 0.0097}]},
]


def test_nbp_flow(tmp_path, store, monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=NBP)

    monkeypatch.setattr(RestSource, "client_factory", staticmethod(
        lambda timeout: httpx.Client(transport=httpx.MockTransport(handler))))
    db = tmp_path / "exch.db"
    store.save("EXCH", {"kind": "sql", "dialect": "sqlite", "database": str(db)})
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as c:  # SQLite: schemat „Exchange” jako dołączona baza, tabele jak w DDL przykładu
        c.exec_driver_sql(f"ATTACH DATABASE '{tmp_path / 'ex.db'}' AS Exchange")
    eng.dispose()

    flow = Flow.load(EXAMPLES / "nbp_kursy_b.json")
    shutil.copy(EXAMPLES / "nbp_kursy_b.json", tmp_path)
    assert engine.validate(flow, store) == []
    # Docelowe tabele tworzy krok SQL przepływu sterowania (T-SQL); tu tworzymy je przez cel z create_table.
    for n in flow.nodes:
        if n.type == "target.sql":
            n.config["create_table"] = True
            n.config["db_schema"] = None
    res = engine.run(flow, connections=store, params={"data_od": "2026-11-20", "data_do": "2026-12-05"})
    assert res.ok, [(n.node, n.error) for n in res.nodes]
    assert seen == ["https://api.nbp.pl/api/exchangerates/tables/B/2026-11-20/2026-12-05/?format=json"]
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.connect() as c:
        assert c.execute(sa.text("SELECT count(*) FROM Kursy_walut_stg")).scalar() == 4
        agg = c.execute(sa.text("SELECT kod_waluty, waluta, kurs_min, kurs_max, kurs_avg, liczba_notowan, data_od "
                                "FROM Kursy_walut_agg ORDER BY kod_waluty")).all()
    eng.dispose()
    assert [tuple(r[:2]) for r in agg] == [("AFN", "afgani (Afganistan)"), ("AMD", "dram (Armenia)")]
    assert agg[0][2:6] == (0.0551, 0.0571, 0.0561, 2) and str(agg[0][6]).startswith("2026-11-20")
    # Ponowne uruchomienie (upsert) nie dubluje wierszy.
    assert engine.run(flow, connections=store, params={"data_od": "2026-11-20", "data_do": "2026-12-05"}).ok
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.connect() as c:
        assert c.execute(sa.text("SELECT count(*) FROM Kursy_walut_stg")).scalar() == 4
        assert c.execute(sa.text("SELECT count(*) FROM Kursy_walut_agg")).scalar() == 2
    eng.dispose()


def test_nbp_control_flow_is_valid(store):
    store.save("EXCH", {"kind": "sql", "dialect": "sqlite", "database": ":memory:"})
    flow = Flow.model_validate(json.loads((EXAMPLES / "nbp_kursy.json").read_text(encoding="utf-8")))
    assert engine.validate(flow, store) == []


def test_nbp_daily_flow_is_valid(store):
    store.save("EXCH", {"kind": "sql", "dialect": "sqlite", "database": ":memory:"})
    for name in ("nbp_kursy_codziennie", "nbp_kursy_b_stg"):
        flow = Flow.model_validate(json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8")))
        assert engine.validate(flow, store) == [], name


def test_nbp_daily_range_logic():
    from etl_studio import expr

    for ostatnia, expected_od in ((None, "2026-01-01"), ("2026-12-02", "2026-12-03")):
        v = {"ostatnia": ostatnia, "data_start": "2026-01-01"}
        v["data_od"] = expr.evaluate("add_days(ostatnia, 1) if ostatnia else data_start", v)
        v["data_do"] = expr.evaluate("min(today(), add_days(data_od, 92))", v)
        assert v["data_od"] == expected_od and v["data_do"] <= date.today().isoformat()
        assert expr.evaluate("days_between(data_od, data_do)", v) <= 92
