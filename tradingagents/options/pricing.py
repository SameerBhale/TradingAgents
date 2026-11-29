"""Black-Scholes premium and Greeks for index options, and the IV model used by the backtest.

IV model: ATM implied vol = India VIX / 100 x ratio[symbol][days-to-expiry bucket]. The ratios are
fitted on NSE / BSE bhavcopy closes (calibrate.py) and saved to iv_ratio.json next to the cache.
India VIX is Nifty's 30-day IV, so the ratio carries the term structure (near expiry IV differs)
and the index (Bank Nifty is more volatile than Nifty).
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime

from tradingagents.options.data import _cache_dir

R = 0.065   # risk-free (91-day T-bill area)
Q = 0.012   # index dividend yield
YEAR_SECONDS = 365.0 * 86400.0
MIN_T = 1.0 / (365.0 * 375.0)   # one trading minute: keeps the formula finite at the bell


def _n(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs(spot: float, strike: float, t: float, iv: float, kind: str) -> float:
    """Premium. kind 'CE' or 'PE'. t in years."""
    t = max(t, MIN_T)
    iv = max(iv, 0.01)
    sq = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (R - Q + 0.5 * iv * iv) * t) / sq
    d2 = d1 - sq
    if kind == "CE":
        return spot * math.exp(-Q * t) * _n(d1) - strike * math.exp(-R * t) * _n(d2)
    return strike * math.exp(-R * t) * _n(-d2) - spot * math.exp(-Q * t) * _n(-d1)


def greeks(spot: float, strike: float, t: float, iv: float, kind: str) -> dict:
    """delta, gamma, theta (per calendar day, in premium points), vega (per 1 vol point)."""
    t = max(t, MIN_T)
    iv = max(iv, 0.01)
    sq = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (R - Q + 0.5 * iv * iv) * t) / sq
    d2 = d1 - sq
    disc_q, disc_r = math.exp(-Q * t), math.exp(-R * t)
    gamma = disc_q * _pdf(d1) / (spot * sq)
    vega = spot * disc_q * _pdf(d1) * math.sqrt(t) / 100.0
    common = -spot * disc_q * _pdf(d1) * iv / (2 * math.sqrt(t))
    if kind == "CE":
        delta = disc_q * _n(d1)
        theta = common - R * strike * disc_r * _n(d2) + Q * spot * disc_q * _n(d1)
    else:
        delta = -disc_q * _n(-d1)
        theta = common + R * strike * disc_r * _n(-d2) - Q * spot * disc_q * _n(-d1)
    return {"delta": delta, "gamma": gamma, "theta": theta / 365.0, "vega": vega}


def implied_vol(price: float, spot: float, strike: float, t: float, kind: str) -> float | None:
    """IV by bisection; None when the price is below intrinsic or above the bounds."""
    lo, hi = 0.01, 3.0
    if price <= 0 or bs(spot, strike, t, lo, kind) > price or bs(spot, strike, t, hi, kind) < price:
        return None
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if bs(spot, strike, t, mid, kind) > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def years_to_expiry(now: datetime, expiry: datetime) -> float:
    """Calendar time to the 15:30 expiry bell, in years."""
    return max((expiry - now).total_seconds() / YEAR_SECONDS, 0.0)


# ---- IV model ---------------------------------------------------------------------------------
_RATIO_FILE = "iv_ratio.json"
_DEFAULT = {"NIFTY": 1.0, "BANKNIFTY": 1.2, "SENSEX": 1.0}
_ratios: dict | None = None


def bucket(dte_days: float) -> str:
    d = int(math.floor(max(dte_days, 0.0) + 1e-6))
    if d <= 6:
        return str(d)
    if d <= 14:
        return "7-14"
    if d <= 30:
        return "15-30"
    return "31+"


def ratios() -> dict:
    global _ratios
    if _ratios is None:
        path = os.path.join(_cache_dir(), _RATIO_FILE)
        _ratios = json.load(open(path)) if os.path.exists(path) else {}
    return _ratios


def save_ratios(r: dict) -> str:
    global _ratios
    path = os.path.join(_cache_dir(), _RATIO_FILE)
    json.dump(r, open(path, "w"), indent=1)
    _ratios = r
    return path


def model_iv(symbol: str, vix: float, dte_days: float) -> float:
    """ATM IV estimate from India VIX and days to expiry (calendar days, fractional)."""
    table = ratios().get(symbol, {})
    b = bucket(max(dte_days, 1.0))   # expiry-day intraday uses the 1-day ratio (see module doc)
    ratio = table.get(b) or table.get("all") or _DEFAULT[symbol]
    return vix / 100.0 * ratio
