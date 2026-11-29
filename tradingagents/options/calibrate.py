"""Fit the IV model (IV = India VIX x ratio by days to expiry) on official bhavcopy closes, and
measure how well the model reproduces real option prices (close, and the day's high / low path).
"""

from __future__ import annotations

import glob
import os
from datetime import datetime, time

import numpy as np
import pandas as pd

from tradingagents.options import calendar as cal
from tradingagents.options import pricing
from tradingagents.options.data import INDICES, _cache_dir, index_bars, vix_bars


def _bhav(symbol: str) -> pd.DataFrame:
    ex = INDICES[symbol]["exchange"]
    files = glob.glob(os.path.join(_cache_dir(), "bhav", f"{ex}_*.parquet"))
    parts = [pd.read_parquet(f) for f in files]
    df = pd.concat([p for p in parts if len(p)], ignore_index=True)
    return df[df["symbol"] == symbol]


def atm_rows(symbol: str) -> pd.DataFrame:
    """Per day and expiry (nearest 3): ATM CE+PE close, spot close, VIX close, real ATM IV."""
    b = _bhav(symbol)
    spot = index_bars(symbol)["close"].groupby(lambda ts: ts.date()).last()
    vix = vix_bars()["close"].groupby(lambda ts: ts.date()).last()
    step = INDICES[symbol]["step"]
    out = []
    for d, g in b.groupby("date"):
        d = pd.Timestamp(d).date()
        if d not in spot.index or d not in vix.index:
            continue
        s, vx = float(spot[d]), float(vix[d])
        atm = round(s / step) * step
        for exp in sorted(g["expiry"].unique())[:3]:
            e = pd.Timestamp(exp).date()
            if e <= d:
                continue
            t = pricing.years_to_expiry(datetime.combine(d, time(15, 30)), cal.expiry_dt(e))
            ivs = []
            for kind in ("CE", "PE"):
                r = g[(g["expiry"] == exp) & (g["strike"] == atm) & (g["type"] == kind)]
                if len(r) and float(r["volume"].iloc[0]) > 0:
                    iv = pricing.implied_vol(float(r["close"].iloc[0]), s, atm, t, kind)
                    if iv:
                        ivs.append(iv)
            if ivs:
                out.append({"date": d, "expiry": e, "dte": t * 365, "spot": s, "vix": vx, "iv": float(np.mean(ivs)),
                            "ratio": float(np.mean(ivs)) / (vx / 100)})
    return pd.DataFrame(out)


def fit(symbols=None) -> dict:
    res = {}
    for s in symbols or list(INDICES):
        df = atm_rows(s)
        if df.empty:
            continue
        df["bucket"] = df["dte"].apply(pricing.bucket)
        med = df.groupby("bucket")["ratio"].median()
        res[s] = {k: round(float(v), 4) for k, v in med.items()}
        res[s]["all"] = round(float(df["ratio"].median()), 4)
        res[s]["_n"] = int(len(df))
    pricing.save_ratios(res)
    return res


def check_prices(symbol: str, sample: int = 400, seed: int = 7) -> pd.DataFrame:
    """Model vs real for the ATM option of the nearest expiry: close, day high, day low (pct error).

    The modelled day path prices the option on every 5-minute index bar with that bar's VIX, so the
    high / low test checks the intraday moves the backtest relies on.
    """
    b = _bhav(symbol)
    df5 = index_bars(symbol)
    vix = vix_bars()["close"].reindex(df5.index).ffill()
    step = INDICES[symbol]["step"]
    days = sorted(b["date"].unique())
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(days), size=min(sample, len(days)), replace=False)
    rows = []
    for i in pick:
        d = pd.Timestamp(days[i]).date()
        g5 = df5[df5.index.date == d]
        if len(g5) < 70:
            continue
        g = b[b["date"] == days[i]]
        exps = sorted(e for e in g["expiry"].unique() if pd.Timestamp(e).date() > d)
        if not exps:
            continue
        e = pd.Timestamp(exps[0]).date()
        atm = round(float(g5["open"].iloc[0]) / step) * step   # strike near the open: traded all day
        for kind in ("CE", "PE"):
            r = g[(g["expiry"] == exps[0]) & (g["strike"] == atm) & (g["type"] == kind)]
            if not len(r) or float(r["volume"].iloc[0]) < 1000:
                continue
            path = []
            for ts, bar in g5.iterrows():
                vx = float(vix.loc[ts])
                for px, dt in ((bar["high"], ts), (bar["low"], ts), (bar["close"], ts + pd.Timedelta(minutes=5))):
                    t = pricing.years_to_expiry(dt.to_pydatetime(), cal.expiry_dt(e))
                    path.append(pricing.bs(px, atm, t, pricing.model_iv(symbol, vx, t * 365), kind))
            real = r.iloc[0]
            rows.append({"date": d, "kind": kind, "dte": (e - d).days,
                         "close_err": path[-1] / float(real["close"]) - 1,
                         "high_err": max(path) / float(real["high"]) - 1,
                         "low_err": min(path) / float(real["low"]) - 1,
                         "real_range": float(real["high"]) / float(real["low"]) - 1,
                         "model_range": max(path) / min(path) - 1})
    return pd.DataFrame(rows)
