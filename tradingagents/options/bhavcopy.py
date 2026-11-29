"""NSE / BSE F&O bhavcopy (official end-of-day files) for the index options: real expiry dates and
real daily option prices. Used to (1) build the expiry calendar, (2) fit IV = India VIX x ratio by
days to expiry, (3) check the backtest's modelled premiums against what options actually closed at.

Only index-option rows for NIFTY / BANKNIFTY / SENSEX are kept, one small parquet per day.
"""

from __future__ import annotations

import concurrent.futures as cf
import io
import logging
import os
import zipfile
from datetime import date, timedelta

import pandas as pd
import requests

from tradingagents.options.data import _cache_dir

logger = logging.getLogger(__name__)

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
       "Accept": "*/*"}
_NSE_NEW = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
_NSE_OLD = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{d:%Y}/{mon}/fo{d:%d}{mon}{d:%Y}bhav.csv.zip"
_BSE_NEW = "https://www.bseindia.com/download/Bhavcopy/Derivative/BhavCopy_BSE_FO_0_0_0_{d:%Y%m%d}_F_0000.CSV"
_COLS = ["date", "symbol", "expiry", "strike", "type", "open", "high", "low", "close", "settle", "oi", "volume",
         "underlying"]


def _dir() -> str:
    p = os.path.join(_cache_dir(), "bhav")
    os.makedirs(p, exist_ok=True)
    return p


def _norm_new(df: pd.DataFrame, d: date, symbols: set[str]) -> pd.DataFrame:
    df = df[(df["FinInstrmTp"].isin(["IDO"])) & (df["TckrSymb"].isin(symbols))]
    out = pd.DataFrame({
        "date": pd.Timestamp(d), "symbol": df["TckrSymb"], "expiry": pd.to_datetime(df["XpryDt"]),
        "strike": df["StrkPric"].astype(float), "type": df["OptnTp"], "open": df["OpnPric"], "high": df["HghPric"],
        "low": df["LwPric"], "close": df["ClsPric"], "settle": df["SttlmPric"], "oi": df["OpnIntrst"],
        "volume": df["TtlTradgVol"], "underlying": df.get("UndrlygPric")})
    return out


def _norm_old(df: pd.DataFrame, d: date) -> pd.DataFrame:
    df = df[(df["INSTRUMENT"] == "OPTIDX") & (df["SYMBOL"].isin(["NIFTY", "BANKNIFTY"]))]
    return pd.DataFrame({
        "date": pd.Timestamp(d), "symbol": df["SYMBOL"], "expiry": pd.to_datetime(df["EXPIRY_DT"], format="%d-%b-%Y"),
        "strike": df["STRIKE_PR"].astype(float), "type": df["OPTION_TYP"], "open": df["OPEN"], "high": df["HIGH"],
        "low": df["LOW"], "close": df["CLOSE"], "settle": df["SETTLE_PR"], "oi": df["OPEN_INT"],
        "volume": df["CONTRACTS"], "underlying": float("nan")})


def _fetch_nse(d: date, session: requests.Session) -> pd.DataFrame | None:
    new = d >= date(2024, 7, 8)
    url = _NSE_NEW.format(d=d) if new else _NSE_OLD.format(d=d, mon=d.strftime("%b").upper())
    try:
        r = session.get(url, timeout=40)
    except requests.RequestException:
        return None
    if r.status_code != 200 or not r.content.startswith(b"PK"):
        return pd.DataFrame(columns=_COLS) if r.status_code == 404 else None
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        raw = pd.read_csv(z.open(z.namelist()[0]), low_memory=False)
    raw.columns = [c.strip() for c in raw.columns]
    return _norm_new(raw, d, {"NIFTY", "BANKNIFTY"}) if new else _norm_old(raw, d)


def _fetch_bse(d: date, session: requests.Session) -> pd.DataFrame | None:
    try:
        r = session.get(_BSE_NEW.format(d=d), timeout=40, headers={**_UA, "Referer": "https://www.bseindia.com/"})
    except requests.RequestException:
        return None
    if r.status_code != 200 or b"TckrSymb" not in r.content[:2000]:
        return pd.DataFrame(columns=_COLS) if r.status_code == 404 else None
    raw = pd.read_csv(io.BytesIO(r.content), low_memory=False)
    raw.columns = [c.strip() for c in raw.columns]
    return _norm_new(raw, d, {"SENSEX"})


def day(d: date, exchange: str, session: requests.Session | None = None) -> pd.DataFrame | None:
    """One day's index-option rows (cached). Empty frame = no file (holiday); None = fetch failed."""
    path = os.path.join(_dir(), f"{exchange}_{d:%Y%m%d}.parquet")
    if os.path.exists(path):
        return pd.read_parquet(path)
    session = session or requests.Session()
    session.headers.update(_UA)
    df = _fetch_nse(d, session) if exchange == "NSE" else _fetch_bse(d, session)
    if df is not None:
        df.to_parquet(path)
    return df


def load(days: list[date], exchange: str, workers: int = 4) -> pd.DataFrame:
    session = requests.Session()
    session.headers.update(_UA)
    out = []
    with cf.ThreadPoolExecutor(workers) as ex:
        for df in ex.map(lambda d: day(d, exchange, session), days):
            if df is not None and len(df):
                out.append(df)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=_COLS)


def weekdays(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out
