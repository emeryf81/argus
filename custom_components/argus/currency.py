"""Prices of a shop outside the euro (Amazon.co.uk), turned into euros with the daily rate of the European Central Bank.

A price is never guessed: without a rate it doesn't count. The rate in use only moves when the official one differs by more
than 1 %, so an unchanged price in pounds doesn't look like a price drop every day."""
from __future__ import annotations

import re
import time
from typing import Any

RATES_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
RATES_MAX_AGE = 86400
RATES_RETRY = 1800
POUNDS_RE = re.compile(r"GBP|£|&pound;|&#163;|&#xa3;", re.I)          # as written in the source of a page
CURRENCIES = {"EUR": "€", "GBP": "£"}
RATES: dict[str, float] = {"EUR": 1.0}           # units of the currency per euro
STATE: dict[str, float] = {"ts": 0.0, "tried": 0.0}


def parse_rates(xml: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for cur, rate in re.findall(r"currency=['\"]([A-Z]{3})['\"]\s+rate=['\"]([\d.]+)['\"]", xml or ""):
        try:
            if cur in CURRENCIES and (v := float(rate)) > 0:
                out[cur] = v
        except ValueError:
            continue
    return out


def set_rates(rates: dict[str, Any], ts: float | None = None) -> None:
    for cur, rate in (rates or {}).items():
        if cur == "EUR" or cur not in CURRENCIES or not isinstance(rate, (int, float)) or rate <= 0:
            continue
        old = RATES.get(cur)
        if not old or abs(rate - old) / old > 0.01:
            RATES[cur] = float(rate)
    STATE["ts"] = ts if ts is not None else time.time()


def due() -> bool:
    now = time.time()
    return now - STATE["ts"] > RATES_MAX_AGE and now - STATE["tried"] > RATES_RETRY


def currency_of(retailer: str) -> str:
    from .const import RETAILERS

    return RETAILERS.get(retailer, ("", "EUR"))[1]


def to_eur(price: float | None, currency: str) -> float | None:
    if price is None or currency == "EUR":
        return price
    rate = RATES.get(currency)
    return round(price / rate, 2) if rate else None
