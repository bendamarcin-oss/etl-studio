"""Linia poleceń: etl-studio validate|run|components."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import engine, registry
from .model import Flow


def _param(text: str) -> tuple[str, str]:
    name, sep, value = text.partition("=")
    if not sep or not name:
        raise argparse.ArgumentTypeError("oczekiwano NAZWA=WARTOŚĆ")
    return name.strip(), value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="etl-studio")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_val = sub.add_parser("validate", help="Sprawdź przepływ bez uruchamiania")
    p_val.add_argument("flow")
    p_run = sub.add_parser("run", help="Uruchom przepływ")
    p_run.add_argument("flow")
    p_run.add_argument("--json", action="store_true", help="Wynik jako JSON")
    p_run.add_argument("--param", "-p", action="append", default=[], type=_param, metavar="NAZWA=WARTOŚĆ",
                       help="Parametr przepływu (można powtarzać)")
    sub.add_parser("components", help="Wypisz komponenty i ich schematy (dla edytora)")
    args = parser.parse_args(argv)

    if args.cmd == "components":
        print(json.dumps([c.describe() for c in registry.all_components()], indent=2, ensure_ascii=False))
        return 0

    flow = Flow.load(args.flow)
    if args.cmd == "validate":
        problems = engine.validate(flow)
        for p in problems:
            print(f"BŁĄD {p}", file=sys.stderr)
        if not problems:
            print(f"Przepływ {flow.id!r} jest poprawny ({len(flow.nodes)} węzłów).")
        return 1 if problems else 0

    try:
        result = engine.run(flow, params=dict(args.param), flows_dir=Path(args.flow).resolve().parent)
    except engine.FlowInvalid as e:
        for p in e.problems:
            print(f"BŁĄD {p}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"flow": result.flow, "ok": result.ok, "nodes": [asdict(n) for n in result.nodes]}, indent=2, ensure_ascii=False))
    else:
        for n in result.nodes:
            rows = ", ".join(f"{p}={r}" for p, r in n.rows_out.items()) or "-"
            line = f"{n.status:8} {n.node:20} {n.type:22} {n.seconds:>8.3f}s  " + (n.message or f"wiersze: {rows}")
            print(line + (f"\n         {n.error}" if n.error else ""))
        print("OK" if result.ok else "BŁĄD")
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
