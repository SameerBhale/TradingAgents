"""5-minute bars for the three indices and India VIX from Upstox's public candle API (no key).

History starts in January 2022 (Upstox keeps intraday candles from then); one request covers one
calendar month. Months before the current one are cached for good; the current month is re-fetched.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote

import pandas as pd
import requests

from tradingagents.dataflows.config import get_config

logger = logging.getLogger(__name__)

INDICES = {
    "NIFTY": {"key": "NSE_INDEX|Nifty 50", "step": 50, "exchange": "NSE", "name": "Nifty 50"},
    "BANKNIFTY": {"key": "NSE_INDEX|Nifty Bank", "step": 100, "exchange": "NSE", "name": "Bank Nifty"},
    "SENSEX": {"key": "BSE_INDEX|SENSEX", "step": 100, "exchange": "BSE", "name": "Sensex"},
}
VIX_KEY = "NSE_INDEX|India VIX"
START = date(2022, 1, 1)

_HIST = "https://api.upstox.com/v3/historical-candle/{key}/minutes/{n}/{to}/{frm}"
_INTRA = "https://api.upstox.com/v3/historical-candle/intraday/{key}/minutes/{n}"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"}


def _cache_dir() -> str:
    base = os.path.join(os.path.expanduser("~"), ".tradingagents", "cache", "options")
    try:
        base = os.path.join(get_config().get("data_cache_dir") or "", "options") or base
    except Exception:
        pass
    os.makedirs(base, exist_ok=True)
    return base


# When the last Upstox request could not connect at all (no internet), else None. The watcher uses it to
# tell the user that alerts were paused for a while.
offline_since: datetime | None = None


def _get(url: str, retries: int = 4) -> list:
    global offline_since
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=_HEADERS, timeout=30)
            offline_since = None
        except requests.RequestException as exc:
            logger.warning("upstox fetch failed (%s); retry %d", type(exc).__name__, attempt + 1)
            if attempt == retries - 1:
                offline_since = offline_since or datetime.now()
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 429:
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code != 200:
            return []
        try:
            return r.json().get("data", {}).get("candles", []) or []
        except ValueError:
            return []
    return []


def _frame(candles: list) -> pd.DataFrame:
    if not candles:
        # float columns: an object-dtype empty frame turns every column of a later concat into object
        # (pandas 3), which crashed the live engine on the first day of a new month
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"], dtype=float)
    df = pd.DataFrame(candles, columns=["ts", "open", "high", "low", "close", "volume", "oi"])
    df["ts"] = pd.to_datetime(df["ts"]).dt.tz_localize(None)
    return df.set_index("ts").sort_index()[["open", "high", "low", "close", "volume"]].astype(float)


def _month_ranges(start: date, end: date):
    d = date(start.year, start.month, 1)
    while d <= end:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        yield max(d, start), min(nxt - timedelta(days=1), end)
        d = nxt


def bars(key: str, start: date = START, end: date | None = None, minutes: int = 5) -> pd.DataFrame:
    """Bars for one instrument between two dates (inclusive), oldest first, cached by month."""
    end = end or date.today()
    tag = key.replace("|", "_").replace(" ", "")
    this_month = date.today().replace(day=1)
    parts = []
    for frm, to in _month_ranges(start, end):
        path = os.path.join(_cache_dir(), f"{tag}_{minutes}m_{frm:%Y%m}.parquet")
        final = frm < this_month and os.path.exists(path)
        if final:
            parts.append(pd.read_parquet(path))
            continue
        month_end = date(frm.year + (frm.month == 12), frm.month % 12 + 1, 1) - timedelta(days=1)
        df = _frame(_get(_HIST.format(key=quote(key, safe=""), n=minutes, to=month_end.isoformat(),
                                      frm=frm.replace(day=1).isoformat())))
        if frm < this_month and len(df):
            df.to_parquet(path)
        parts.append(df)
    parts = [p for p in parts if len(p)]
    if not parts:
        return _frame([])
    df = pd.concat(parts).astype(float)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df[(df.index.date >= start) & (df.index.date <= end)]


def intraday(key: str, minutes: int = 1) -> pd.DataFrame:
    """Today's bars so far (live session). Empty outside market hours."""
    return _frame(_get(_INTRA.format(key=quote(key, safe=""), n=minutes)))


def index_bars(symbol: str, start: date = START, end: date | None = None) -> pd.DataFrame:
    """Index OHLC only (an index has no volume)."""
    return bars(INDICES[symbol]["key"], start, end)[["open", "high", "low", "close"]]


def vix_bars(start: date = START, end: date | None = None) -> pd.DataFrame:
    return bars(VIX_KEY, start, end)


def resample(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Session-aligned resample (09:15 start) of 1- or 5-minute bars to `minutes`."""
    if df.empty:
        return df
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    out = df.resample(f"{minutes}min", origin="start_day", offset="15min", label="left", closed="left").agg(agg)
    return out.dropna()


def is_trading_now(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    return now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) < (15, 30)
