"""The cards' rules as code. Each strategy reads only a price panel cut at the run's end (so a development run
cannot see the hold-out) and returns its net daily returns and its trades over [start, end]."""

from __future__ import annotations

import glob
import os
import pickle
import warnings
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

NIFTY = "^NSEI"
JUMP = 0.45
MIN_PRICE = 50.0
LIQ_DAYS = 126
UNIVERSE = 200
MIN_HISTORY = 500
NOT_STOCKS = {"LIQUIDBEES.NS"}   # ETFs that slipped into the stock cache (found 2026-12-16)


@dataclass
class Panel:
    close: pd.DataFrame      # sessions x symbols (Nifty's calendar), NaN where a stock did not trade
    value: pd.DataFrame      # traded value, Rs
    nifty: pd.Series

    def __post_init__(self):
        self.c = self.close.to_numpy()
        self.v = self.value.to_numpy()
        self.n = self.nifty.to_numpy()

    def cut(self, end: date) -> "Panel":
        ts = pd.Timestamp(end)
        return Panel(self.close.loc[:ts], self.value.loc[:ts], self.nifty.loc[:ts])


def research_cache() -> str:
    hits = sorted(glob.glob(os.path.join(os.path.expanduser("~"), ".tradingagents", "cache", "bulk",
                                         "daily-research-10y-*.pkl")))
    if not hits:
        raise FileNotFoundError("the 10-year research cache (daily-research-10y-*.pkl) is missing")
    return hits[-1]


def panel_from_frames(frames: dict[str, pd.DataFrame]) -> Panel:
    frames = {s: f for s, f in frames.items() if s not in NOT_STOCKS}
    nifty = frames[NIFTY]["Close"].astype(float)
    idx = nifty.index
    close = pd.DataFrame({s: f["Close"] for s, f in frames.items() if s != NIFTY and len(f)}).reindex(idx)
    vol = pd.DataFrame({s: f["Volume"] for s, f in frames.items() if s != NIFTY and len(f)}).reindex(idx)
    return Panel(close.astype(float), (close * vol).astype(float), nifty)


@lru_cache(maxsize=1)
def research_panel() -> Panel:
    with open(research_cache(), "rb") as f:
        return panel_from_frames(pickle.load(f))


def _window(daily: pd.Series, trades: pd.DataFrame, start: date, end: date):
    a, b = pd.Timestamp(start), pd.Timestamp(end)
    daily = daily.loc[a:b]
    if len(trades):
        trades = trades[(trades["entry_date"] >= a) & (trades["exit_date"] <= b)].reset_index(drop=True)
    return daily, trades


# ---------------------------------------------------------------- D-001 turn of the month

def turn_of_month(p: Panel, start: date, end: date, cost: float, enter_days: int = 1, exit_days: int = 3):
    c = p.nifty
    idx = c.index
    month = idx.to_period("M")
    last = np.flatnonzero(month[:-1] != month[1:])          # index of each month's last session
    ret = c.pct_change().fillna(0).to_numpy()
    daily = np.zeros(len(idx))
    rows = []
    for li in last:
        e, x = li - enter_days, li + exit_days
        if e < 0 or x >= len(idx):
            continue
        daily[e + 1: x + 1] += ret[e + 1: x + 1]
        daily[e + 1] -= cost
        daily[x] -= cost
        rows.append({"symbol": "NIFTYBEES", "entry_date": idx[e], "exit_date": idx[x],
                     "ret": c.iloc[x] / c.iloc[e] - 1 - 2 * cost})
    return _window(pd.Series(daily, idx), pd.DataFrame(rows), start, end)


# ---------------------------------------------------------------- D-002 / D-003 monthly portfolios

def _universe(p: Panel, i: int) -> np.ndarray:
    """Columns of the UNIVERSE most liquid stocks at session i (price >= MIN_PRICE, MIN_HISTORY sessions)."""
    c = p.c
    if i + 1 < MIN_HISTORY:
        return np.array([], dtype=int)
    hist = np.isfinite(c[i + 1 - MIN_HISTORY: i + 1]).sum(axis=0) >= MIN_HISTORY * 0.95
    ok = hist & (c[i] >= MIN_PRICE)
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        liq = np.nanmedian(p.v[i + 1 - LIQ_DAYS: i + 1], axis=0)
    liq = np.where(ok & np.isfinite(liq), liq, -1)
    top = np.argsort(-liq)[:UNIVERSE]
    return top[liq[top] > 0]


def _no_jumps(c: np.ndarray, cols: np.ndarray, a: int, b: int) -> np.ndarray:
    block = c[a: b + 1, cols]
    r = block[1:] / block[:-1] - 1
    bad = (np.abs(np.nan_to_num(r)) > JUMP).any(axis=0)
    return cols[~bad]


def _month_ends(idx: pd.DatetimeIndex) -> np.ndarray:
    m = idx.to_period("M")
    return np.flatnonzero(m[:-1] != m[1:])


def residual_momentum_pick(p: Panel, i: int, formation: int = 12, hold: int = 20) -> list[str]:
    c = p.c
    ends = _month_ends(p.close.index)
    ends = ends[ends <= i]
    if len(ends) < 25:
        return []
    me = ends[-25:]                                          # 25 month-end closes -> 24 monthly returns
    cols = _universe(p, i)
    cols = _no_jumps(c, cols, me[-formation - 1], i) if len(cols) else cols
    if not len(cols):
        return []
    px = c[me][:, cols]
    r = px[1:] / px[:-1] - 1
    n = p.n[me]
    m = n[1:] / n[:-1] - 1
    good = np.isfinite(r).all(axis=0)
    r, cols = r[:, good], cols[good]
    mx = m - m.mean()
    beta = (mx[:, None] * (r - r.mean(axis=0))).sum(axis=0) / (mx ** 2).sum()
    alpha = r.mean(axis=0) - beta * m.mean()
    e = r - alpha - beta * m[:, None]
    w = e[-formation:-1]
    sd = w.std(axis=0, ddof=1)
    score = np.where(sd > 0, w.sum(axis=0) / np.where(sd > 0, sd, 1), -np.inf)
    order = np.argsort(-score)[:hold]
    return [p.close.columns[cols[k]] for k in order]


def low_vol_pick(p: Panel, i: int, lookback: int = 250, hold: int = 20) -> list[str]:
    c = p.c
    if i < lookback:
        return []
    cols = _universe(p, i)
    cols = _no_jumps(c, cols, i - lookback, i) if len(cols) else cols
    if not len(cols):
        return []
    block = c[i - lookback: i + 1, cols]
    r = block[1:] / block[:-1] - 1
    enough = np.isfinite(r).sum(axis=0) >= lookback * 0.9
    vol = np.where(enough, np.nanstd(r, axis=0, ddof=1), np.inf)
    order = np.argsort(vol)[:hold]
    return [p.close.columns[cols[k]] for k in order if np.isfinite(vol[k])]


def monthly_portfolio(p: Panel, start: date, end: date, cost: float, pick,
                      enter_now: bool = False) -> tuple[pd.Series, pd.DataFrame]:
    """Pick at each month-end close, trade at the next session's close; continuing names untouched, exits'
    proceeds split equally among entrants. ``enter_now`` (paper trading): also buy the latest month-end list at
    the first session on/after ``start``, mid-month."""
    idx = p.close.index
    c = p.close.ffill(limit=5).to_numpy()
    a = idx.searchsorted(pd.Timestamp(start))
    ends = [e for e in _month_ends(idx) if e + 1 >= a and e + 1 < len(idx)]
    if enter_now and 0 < a < len(idx) and (not ends or ends[0] + 1 > a):
        ends = [a - 1, *ends]             # entry at session a; the pick still reads month-end data only
        _now_pick = pick
        prior = [e for e in _month_ends(idx) if e < a]

        def pick(q, i, _p=_now_pick, _first=a - 1, _me=(prior[-1] if prior else a - 1)):
            return _p(q, _me if i == _first else i)
    if not ends:
        return pd.Series(dtype=float), pd.DataFrame()
    first = ends[0] + 1
    value = np.zeros(len(idx))
    held: dict[int, float] = {}            # column -> current value (portfolio starts at 1.0)
    spell: dict[int, int] = {}              # column -> entry session
    rows = []
    cash = 1.0
    col_of = {s: k for k, s in enumerate(p.close.columns)}
    for n, e in enumerate(ends):
        t = e + 1
        # mark to market up to t
        nxt_names = [col_of[s] for s in pick(p, e)]   # reads sessions <= e only
        exits = [k for k in held if k not in nxt_names]
        entrants = [k for k in nxt_names if k not in held]
        for k in exits:
            v = held.pop(k) * (1 - cost)
            cash += v
            rows.append({"symbol": p.close.columns[k], "entry_date": idx[spell[k]], "exit_date": idx[t],
                         "ret": c[t, k] / c[spell[k], k] - 1 - 2 * cost})
            spell.pop(k)
        if entrants:
            each = cash / len(entrants)
            for k in entrants:
                held[k] = each * (1 - cost)
                spell[k] = t
            cash = 0.0
        value[t] = cash + sum(held.values())
        stop = ends[n + 1] + 1 if n + 1 < len(ends) else len(idx) - 1
        if stop <= t:
            break
        for k in held:
            path = c[t: stop + 1, k] / c[t, k]
            path = np.where(np.isfinite(path), path, np.nan)
            path = pd.Series(path).ffill().fillna(1.0).to_numpy()
            value[t + 1: stop + 1] += held[k] * path[1:]
            held[k] *= path[-1]
        value[t + 1: stop + 1] += cash
    last = len(idx) - 1
    for k in held:                         # close what is still open at the window's end
        rows.append({"symbol": p.close.columns[k], "entry_date": idx[spell[k]], "exit_date": idx[last],
                     "ret": c[last, k] / c[spell[k], k] - 1 - 2 * cost})
    v = pd.Series(value, idx).iloc[first - 1 if first > 0 else 0:]
    v.iloc[0] = 1.0
    v = v.replace(0, np.nan).ffill()
    daily = v.pct_change().fillna(0)
    daily.iloc[-1] -= cost * (1 if held else 0)
    trades = pd.DataFrame(rows)
    if len(trades):                        # the account starts on the first buy, not in the flat months before it
        daily = daily.loc[trades["entry_date"].min():]
    return _window(daily, trades, start, end)


def residual_momentum(p, start, end, cost, formation: int = 12, hold: int = 20):
    return monthly_portfolio(p, start, end, cost, lambda q, i: residual_momentum_pick(q, i, formation, hold))


def low_volatility(p, start, end, cost, lookback: int = 250, hold: int = 20):
    return monthly_portfolio(p, start, end, cost, lambda q, i: low_vol_pick(q, i, lookback, hold))


# ---------------------------------------------------------------- live: what a passed card says to do now

PICKERS = {"D-002": residual_momentum_pick, "D-003": low_vol_pick}


def live_plan(card_id: str, p: Panel, params: dict) -> dict:
    """The card's instruction on the panel's last session. Portfolio cards: the list formed at the latest
    month-end close (bought at the next session's close). Turn of month: the next window's dates."""
    idx = p.close.index
    if card_id in PICKERS:
        ends = _month_ends(idx)
        e = ends[-1] if len(ends) else len(idx) - 1
        return {"kind": "portfolio", "formed_on": str(idx[e].date()), "hold": PICKERS[card_id](p, e, **params)}
    if card_id == "D-001":
        return {"kind": "calendar", "rule": f"hold Nifty (NIFTYBEES) for the last {params['enter_days']} sessions "
                f"of each month and the first {params['exit_days']} of the next"}
    return {"kind": "none"}


def fresh_frames() -> dict[str, pd.DataFrame]:
    """The latest settled session for the scanner's stock universe plus the Nifty (Upstox -> Yahoo -> NSE)."""
    from tradingagents.dataflows import india
    from tradingagents.scanner import data

    settled = india.last_settled_session() if hasattr(india, "last_settled_session") else None
    if settled is None:
        from datetime import date as _d
        settled = _d.today()
        while not india.is_trading_day(settled):
            settled = india.previous_trading_day(settled)
    frames, _ = data.fetch_prices(data.stock_universe(), settled, nifty=True)
    return frames


def fresh_panel() -> Panel:
    return panel_from_frames(fresh_frames())
