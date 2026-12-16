"""Figures every stage reads: profit factor, drawdown, recovery factor, Monte Carlo, deflated Sharpe."""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from tradingagents.desk import settings as S

_N = NormalDist()
EULER = 0.5772156649


def profit_factor(rets) -> float:
    r = np.asarray(rets, dtype=float)
    loss = -r[r < 0].sum()
    return float(r[r > 0].sum() / loss) if loss > 0 else (math.inf if (r > 0).any() else 0.0)


def max_drawdown(daily: pd.Series) -> float:
    eq = (1 + daily.fillna(0)).cumprod()
    return float((1 - eq / eq.cummax()).max()) if len(eq) else 0.0


def summary(daily: pd.Series, trades: pd.DataFrame, bench: pd.Series | None = None) -> dict:
    daily = daily.fillna(0)
    eq = (1 + daily).cumprod()
    years = max(len(daily) / S.SESSIONS_PER_YEAR, 1e-9)
    net = float(eq.iloc[-1] - 1) if len(eq) else 0.0
    dd = max_drawdown(daily)
    sd = float(daily.std(ddof=1)) if len(daily) > 2 else 0.0
    out = {
        "start": str(daily.index[0].date()) if len(daily) else None,
        "end": str(daily.index[-1].date()) if len(daily) else None,
        "years": round(years, 2),
        "trades": int(len(trades)),
        "pf": round(profit_factor(trades["ret"]) if len(trades) else 0.0, 3),
        "win_pct": round(float((trades["ret"] > 0).mean() * 100), 1) if len(trades) else None,
        "avg_trade_pct": round(float(trades["ret"].mean() * 100), 3) if len(trades) else None,
        "net_pct": round(net * 100, 2),
        "cagr_pct": round(((1 + net) ** (1 / years) - 1) * 100, 2) if net > -1 else -100.0,
        "max_dd_pct": round(dd * 100, 2),
        "recovery": round(net / dd, 3) if dd > 0 else (math.inf if net > 0 else 0.0),
        "sharpe": round(float(daily.mean() / sd * math.sqrt(S.SESSIONS_PER_YEAR)), 3) if sd > 0 else 0.0,
        "in_market_pct": round(float((daily != 0).mean() * 100), 1),
    }
    if bench is not None and len(daily):
        b = bench.reindex(daily.index).fillna(0)
        bnet = float((1 + b).prod() - 1)
        out["bench_cagr_pct"] = round(((1 + bnet) ** (1 / years) - 1) * 100, 2)
    return out


def trades_needed(years: float) -> int:
    return math.ceil(S.MIN_TRADES_PER_8_YEARS * years / 8)


def monte_carlo(daily: pd.Series, runs: int = S.MC_RUNS, block: int = S.MC_BLOCK_DAYS, seed: int = 7) -> dict:
    """Reorder the daily returns in blocks (keeps a few days' clustering); drawdown of each reordering."""
    r = daily.fillna(0).to_numpy()
    n = len(r) // block
    if n < 4:
        return {"error": "too short"}
    blocks = r[: n * block].reshape(n, block)
    rng = np.random.default_rng(seed)
    dds, ruined = [], 0
    for _ in range(runs):
        eq = np.cumprod(1 + blocks[rng.permutation(n)].ravel())
        dds.append(float((1 - eq / np.maximum.accumulate(eq)).max()))
        ruined += eq.min() <= 0.10
    return {"dd_p50": round(float(np.percentile(dds, 50)), 4), "dd_p95": round(float(np.percentile(dds, 95)), 4),
            "ruined_share": ruined / runs}


def monte_carlo_trades(r_mult, risk: float = 0.02, runs: int = S.MC_RUNS, seed: int = 7) -> dict:
    """Shuffle a trade list (R multiples, each risking ``risk`` of equity)."""
    r = np.asarray(r_mult, dtype=float) * risk
    rng = np.random.default_rng(seed)
    dds, ruined = [], 0
    for _ in range(runs):
        eq = np.cumprod(1 + rng.permutation(r))
        dds.append(float((1 - eq / np.maximum.accumulate(eq)).max()))
        ruined += eq.min() <= 0.10
    return {"dd_p50": round(float(np.percentile(dds, 50)), 4), "dd_p95": round(float(np.percentile(dds, 95)), 4),
            "ruined_share": ruined / runs}


def _moments(x: np.ndarray) -> tuple[float, float, float]:
    sd = x.std(ddof=1)
    sr = x.mean() / sd if sd > 0 else 0.0
    z = (x - x.mean()) / sd if sd > 0 else x * 0
    return float(sr), float((z ** 3).mean()), float((z ** 4).mean())


def independent_tries(series: list[np.ndarray], corr: float = 0.9) -> list[int]:
    """Greedy clusters of runs whose returns move together (correlation >= corr). Returns one index per cluster."""
    reps: list[int] = []
    for i, s in enumerate(series):
        if not any(len(s) == len(series[j]) and s.std() > 0 and series[j].std() > 0
                   and np.corrcoef(s, series[j])[0, 1] >= corr for j in reps):
            reps.append(i)
    return reps


def deflated_sharpe(returns, trial_srs: list[float] | None = None, n_trials: int | None = None) -> dict:
    """Bailey & Lopez de Prado (2014). ``returns`` per period; ``trial_srs`` per-period Sharpe of each
    independent try (their spread sets the expected maximum); without enough of them, the estimator's own
    variance stands in."""
    x = np.asarray(returns, dtype=float)
    x = x[~np.isnan(x)]
    t = len(x)
    sr, skew, kurt = _moments(x)
    est_var = max((1 - skew * sr + (kurt - 1) / 4 * sr * sr) / (t - 1), 1e-12)
    n = n_trials or (len(trial_srs) if trial_srs else 1)
    var = float(np.var(trial_srs, ddof=1)) if trial_srs and len(trial_srs) >= 5 else est_var
    if n <= 1:
        sr0 = 0.0
    else:
        sr0 = math.sqrt(var) * ((1 - EULER) * _N.inv_cdf(1 - 1 / n) + EULER * _N.inv_cdf(1 - 1 / (n * math.e)))
    p = _N.cdf((sr - sr0) / math.sqrt(est_var))
    return {"probability": round(p, 4), "sr": round(sr, 5), "sr_expected_max": round(sr0, 5), "tries": n,
            "periods": t}
