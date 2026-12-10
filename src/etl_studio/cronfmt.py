"""Opis wyrażenia cron po polsku dla typowych przypadków; inne zwraca bez zmian."""

from __future__ import annotations

import re

DAYS = {"0": "niedziele", "1": "poniedziałki", "2": "wtorki", "3": "środy", "4": "czwartki",
        "5": "piątki", "6": "soboty", "7": "niedziele"}


def _time(h: str, m: str) -> str:
    return f"{int(h)}:{int(m):02d}"


def describe(cron: str) -> str:
    parts = cron.split()
    if len(parts) != 5:
        return cron
    m, h, dom, mon, dow = parts
    num = re.compile(r"^\d+$")
    if mon != "*":
        return cron
    if (step := re.fullmatch(r"\*/(\d+)", m)) and h == "*" and dom == "*" and dow == "*":
        n = int(step.group(1))
        return "co minutę" if n == 1 else f"co {n} minut"
    if m == "*" and h == "*" and dom == "*" and dow == "*":
        return "co minutę"
    if num.match(m) and h == "*" and dom == "*" and dow == "*":
        return "co godzinę" if int(m) == 0 else f"co godzinę, w {int(m)}. minucie"
    if num.match(m) and (step := re.fullmatch(r"\*/(\d+)", h)) and dom == "*" and dow == "*":
        return f"co {int(step.group(1))} godz., w {int(m)}. minucie"
    if not (num.match(m) and re.fullmatch(r"\d+(,\d+)*", h)):
        return cron
    hours = h.split(",")
    at = " i ".join(_time(x, m) for x in hours)
    if dom == "*" and dow == "*":
        return f"codziennie o {at}"
    if dom == "*" and dow == "1-5":
        return f"w dni robocze o {at}"
    if dom == "*" and dow in ("6,0", "0,6", "6,7", "6-7"):
        return f"w weekendy o {at}"
    if dom == "*" and re.fullmatch(r"[0-7](,[0-7])*", dow):
        names = [DAYS[d] for d in dow.split(",")]
        return f"w {', '.join(names)} o {at}"
    if num.match(dom) and dow == "*":
        return f"{int(dom)}. dnia miesiąca o {at}"
    return cron
