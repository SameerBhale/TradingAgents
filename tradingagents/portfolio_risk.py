"""How much of an open book is really one bet: correlation, risk shares and loss figures.

Ported from upstream TradingAgents 1.0 (src/compute/portfolio.ts and risk.ts). Holdings are held at
constant weights; daily simple returns on the dates every holding shares; covariance is the sample
covariance; a holding's share of risk is w_i (Sigma w)_i / w' Sigma w (the shares sum to 1); the
effective number of holdings is 1 / sum of squares of the weights (by money), and the square of the
diversification ratio sum(w_i sigma_i) / sigma_p (by risk: 1 when every stock moves as one, N when
they are independent and alike; upstream's 1 / sum of squared risk shares stays near N for twins). VaR and
expected shortfall are historical, one day, 95%, stated as positive losses.
Information only: it changes no setup, verdict or rule.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LOOKBACK = 120          # sessions of returns used
MIN_RETURNS = 60        # fewer shared returns than this and the figures mean little
HIGH_CORR = 0.5         # a pair at or above this moves together: closer to one position than two
SESSIONS_PER_YEAR = 248


def portfolio_risk(closes: dict[str, pd.Series], weights: dict[str, float],
                   lookback: int = LOOKBACK) -> dict:
    """Risk of holding ``weights`` (any positive scale, e.g. rupees) of the stocks in ``closes``."""
    syms = [s for s in weights if s in closes and weights[s] > 0]
    missing = [s for s in weights if s not in syms]
    if len(syms) < 2:
        return {"error": "needs two or more holdings with prices", "missing": missing}
    frame = pd.concat({s: closes[s] for s in syms}, axis=1).dropna()
    rets = frame.pct_change().dropna().tail(lookback)
    if len(rets) < MIN_RETURNS:
        return {"error": f"only {len(rets)} shared daily returns (need {MIN_RETURNS})", "missing": missing}
    w = np.array([weights[s] for s in syms], dtype=float)
    w = w / w.sum()
    sigma = np.cov(rets.to_numpy().T, ddof=1)
    variance = float(w @ sigma @ w)
    shares = w * (sigma @ w) / variance if variance > 0 else np.full(len(w), np.nan)
    corr = rets.corr()
    daily = rets.to_numpy() @ w
    cut = np.quantile(daily, 0.05)
    pairs = sorted(((a, b, float(corr.at[a, b])) for i, a in enumerate(syms) for b in syms[i + 1:]),
                   key=lambda p: -p[2])
    return {
        "sessions": len(rets),
        "holdings": [{"symbol": s, "weight_pct": round(w[i] * 100, 1),
                      "risk_share_pct": round(float(shares[i]) * 100, 1)} for i, s in enumerate(syms)],
        "volatility_pct": round(float(np.sqrt(variance * SESSIONS_PER_YEAR)) * 100, 1),
        "var95_pct": round(float(-cut) * 100, 2),
        "shortfall95_pct": round(float(-daily[daily <= cut].mean()) * 100, 2),
        "effective_by_weight": round(float(1 / (w @ w)), 2),
        "effective_by_risk": round(float((w @ np.sqrt(np.diag(sigma))) ** 2 / variance), 2) if variance > 0 else None,
        "pairs": [(a, b, round(c, 2)) for a, b, c in pairs],
        "high_pairs": [(a, b, round(c, 2)) for a, b, c in pairs if c >= HIGH_CORR],
        "missing": missing,
    }
