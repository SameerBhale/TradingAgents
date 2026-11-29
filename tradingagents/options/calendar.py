"""Expiry dates per index.

History (backtest): the union of the expiries listed in the official bhavcopies, so every change
(Nifty Thursday -> Tuesday, Bank Nifty weeklies ending Nov 2024, Sensex Friday -> Tuesday -> Thursday,
holiday shifts) comes from the exchange's own files rather than hand-written rules.
Live: NSE's option-chain contract info and BSE's expiry list (see live.py).
"""

from __future__ import annotations

import bisect
import glob
import json
import os
from datetime import date, datetime, time

import pandas as pd

from tradingagents.options.data import INDICES, _cache_dir

EXPIRY_BELL = time(15, 30)
_FILE = "expiries.json"
_cal: dict[str, list[date]] | None = None


def build_from_bhavcopy() -> dict[str, list[str]]:
    out: dict[str, set] = {s: set() for s in INDICES}
    for path in glob.glob(os.path.join(_cache_dir(), "bhav", "*.parquet")):
        df = pd.read_parquet(path, columns=["symbol", "expiry"])
        for sym, exp in df.drop_duplicates().itertuples(index=False):
            if sym in out:
                out[sym].add(pd.Timestamp(exp).date().isoformat())
    data = {s: sorted(v) for s, v in out.items()}
    json.dump(data, open(os.path.join(_cache_dir(), _FILE), "w"))
    global _cal
    _cal = None
    return data


def calendar() -> dict[str, list[date]]:
    global _cal
    if _cal is None:
        path = os.path.join(_cache_dir(), _FILE)
        raw = json.load(open(path)) if os.path.exists(path) else build_from_bhavcopy()
        _cal = {s: [date.fromisoformat(x) for x in v] for s, v in raw.items()}
    return _cal


def add_live(symbol: str, expiries: list[date]) -> None:
    """Merge expiries read from the live option chain (future dates the bhavcopy has not seen)."""
    cal = calendar()
    cal[symbol] = sorted(set(cal.get(symbol, [])) | set(expiries))


def next_expiry(symbol: str, on: date, min_days: int = 0) -> date | None:
    """Nearest expiry on or after `on` + min_days."""
    lst = calendar().get(symbol, [])
    target = date.fromordinal(on.toordinal() + min_days)
    i = bisect.bisect_left(lst, target)
    return lst[i] if i < len(lst) else None


def expiry_dt(d: date) -> datetime:
    return datetime.combine(d, EXPIRY_BELL)


def is_expiry_day(symbol: str, on: date) -> bool:
    return next_expiry(symbol, on) == on
