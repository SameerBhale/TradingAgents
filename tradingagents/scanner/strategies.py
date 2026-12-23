"""Eight swing setups for NSE stocks, drawn from the best-documented swing traders.

All are long-only, daily-bar, delivery trades with a buy-stop entry (it fills only if
the move starts) and a stop of 5-10%. The exit has no time limit (Qullamaggie and
Minervini scale out and trail; they do not sell on a calendar):

- sell half at the 2R target (10-20%) and move the stop on the rest to the buy price;
- sell the rest at the next open after a close below the 20-day EMA (or at the stop).

Tested 2017-2026 on all large/mid/small caps: +0.23R a trade against +0.09R for the
old "2R target or sell after 20 sessions" (docs/STRATEGY.md).

Follow the money: delivery % (the share of volume taken into demat, which is what
funds do) from NSE's daily MTO file. ``dp_trend`` is the 20-day average delivery % over
the 100-day average. Money IN (>= 1.05) was better in every period, money OUT (< 1.00)
worst; episodic pivots are exempt (news days are full of intraday churn).

The eight setups:

- ``breakout``: a close at a new 52-week high on volume out of a tight base. The
  original tested rule (``engine``): the one setup that held up in 2022-26.
- ``vcp``: Mark Minervini's SEPA. The stock passes his 8-point Trend Template (stage 2
  uptrend, RS rank >= 70, within 25% of the 52-week high, 30%+ above the low) and its
  base tightens in steps (each pullback shallower than the last) with volume drying up.
  Buy-stop above the pivot (the high of the tightest part); stop under its low.
- ``flag``: Kristjan Kullamagi's (Qullamaggie) high-tight breakout. A 30%+ run in the
  last 1-3 months, then a quiet, tightening flag riding the rising 10- and 20-day
  averages, in a volatile name (ADR >= 3%). Buy-stop above the flag high.
- ``crossback``: Oliver Kell's EMA crossback (2020 US Investing Champion, +941%): a
  stage-2 leader dips to its 10/20-day EMAs and closes back above the 10 EMA and the
  prior day's high. Buy-stop above that day; stop under the 5-day low / 20 EMA.
- ``ep``: Qullamaggie's episodic pivot. A gap-up day of 6%+ on 3x average volume after
  news (results, orders), closing strong, in a stock above its 200-DMA. Buy-stop above
  the day's high; stop under the day's low.
- ``retest``: breakout and retest of a horizontal level (traded: all-time high and flag and
  pole only; see HORIZONTAL_KINDS) (the supply-zone flip taught by
  Indian price-action analysts, e.g. Apoorv Dubey's posts on TradingView). The level is
  the first that fits: an all-time high (multi-year base), the 52-week high, an
  ascending-triangle top (2+ touches, rising lows) or a cup-and-handle / base rim (a
  12-50% deep base of up to 150 sessions) or a flag and pole (a 15%+ pole in 15 sessions or
  less, then a 5-20 session flag no deeper than 12%). A fresh close above it (20+ sessions under it)
  on 1.5x volume, a move of 4%+ away, a lighter-volume pullback that tests the level
  (low within 3%) and holds it (no close more than 3% under), then a bounce bar that
  closes above the prior day's high. Buy-stop above the bounce; stop under the retest low.
- ``bbb``: "Buy Before Breakout" (@VCPSwing on X): a stage-2 leader in a base of 4+ weeks,
  0-8% under its pivot, prints a pocket pivot (Morales & Kacher: an up day on volume above
  every down day's volume of the prior 10 sessions, closing above the 10-day EMA), not 30%+
  above its 50-EMA nor more than 6% under its 50-DMA. Buy-stop above the day; stop under
  its low. His "Alpha new high before price" trigger was tested and dropped (10-year test:
  85 trades, mixed); the pocket pivot in a base made money in all four periods.
- ``demand``: a fresh demand zone (supply and demand, Sam Seiden / Online Trading Academy):
  a rally, a base of 1-5 small-bodied candles, then a big up candle on 1.5x+ volume that
  leaves the base (rally-base-rally). Zone = the base (top of its candle bodies down to its
  low). Once price has run 6%+ away, a LIMIT buy waits at the top of the zone for the first
  pullback into it; stop just under the zone; only when the run-up high (the supply above)
  is 3R+ away, in a stage-2 uptrend. 10-year test: 1,265 trades, +0.27R, positive in all four
  periods. Its stop is the zone (usually 2-4%), not the 5-10% band, and its 2R target is
  under 10% (a forced 5-10% stop or a 10% target both lost in 2025-26).
- ``ct``: the same retest after a CT (counter-trendline) break: a falling line through
  the highest swing high of the year and the lower swing highs after it, broken on 1.5x
  volume. A reversal, so it needs the 50-DMA, not a full stage-2 trend.

Shared filters: price >= Rs 100, 20-day turnover >= Rs 10 crore, the Nifty above its
50-DMA (except ``ep``: a big news gap can lead in a soft market), 0.30% round-trip costs.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from tradingagents.scanner import engine as E

MIN_PRICE = 100.0
MIN_TURNOVER_CR = 10.0
COST_PCT = 0.30


@dataclass(frozen=True)
class Setup:
    """A trade plan from a signal bar."""
    strategy: str
    entry_type: str          # "stop": buy-stop at ``entry`` next session; "open": buy the next open;
                             # "limit": buy limit at ``entry`` (fills only if price comes down to it)
    entry: float             # trigger (stop entries) or reference price (the signal close)
    stop: float
    target: float | None     # fixed target, or None when the exit is a signal
    exit_rule: str           # plain words, for the report
    max_hold: int | None     # None: no time limit (the trailing exit decides)
    exit_sma5: bool = False  # exit at the first close above the 5-DMA

    @property
    def risk_pct(self) -> float:
        return (self.entry - self.stop) / self.entry * 100


STRATEGIES = ("breakout", "vcp", "flag", "ep", "crossback", "retest", "bbb", "demand")
# Not scanned any more, rule kept for research: CT lost 1.1% a trade to the Nifty over 2017-2026 (542 trades).
RETIRED = ("ct",)
LABELS = {
    "breakout": "52-week high breakout",
    "vcp": "Minervini VCP (tight base, stage-2 uptrend)",
    "flag": "Qullamaggie flag (30%+ run, then tight flag)",
    "ep": "Episodic pivot (news gap-up on 3x volume)",
    "crossback": "Kell EMA crossback (leader dips to 10/20 EMA, reclaims)",
    "retest": "Breakout + retest (old resistance holds as support)",
    "ct": "CT trendline breakout + retest",
    "bbb": "Buy before breakout (pocket pivot in a base)",
    "demand": "Demand zone (limit buy on the first pullback into a rally-base-rally zone)",
}
SOURCES = {
    "breakout": "52-week-high breakouts (Darvas, O'Neil); tested on NSE 2017-2026",
    "vcp": "Mark Minervini, Trade Like a Stock Market Wizard (SEPA, Trend Template, VCP)",
    "flag": "Kristjan Kullamagi (Qullamaggie), breakout setup",
    "ep": "Kristjan Kullamagi (Qullamaggie), episodic pivot",
    "crossback": "Oliver Kell, 2020 US Investing Champion (+941%): EMA crossback",
    "retest": "Breakout and retest / supply-zone flip (Indian price-action practice, e.g. Apoorv Dubey); "
              "cup and handle (O'Neil), ascending triangle (Bulkowski)",
    "ct": "Counter-trendline breakout and retest (Indian price-action practice)",
    "bbb": "Buy Before Breakout (@VCPSwing on X); pocket pivots (Gil Morales & Chris Kacher)",
    "demand": "Supply and demand zones (Sam Seiden, Online Trading Academy); tested on NSE 2017-2026",
}
# The level a retest setup broke, in plain words (``rt_kind``).
RETEST_KINDS = {1: "all-time high (multi-year base)", 2: "52-week high", 3: "ascending triangle",
                4: "cup and handle / base rim", 5: "CT (falling trendline)", 6: "flag and pole"}
# The retest trades only the levels that held up out of sample (10-year test, 2026-11-06):
# all-time high and flag and pole made money in all four periods (2017-20, 2021-22,
# 2023-24, 2025-26); the 52-week high, ascending triangle and cup/base retests lost in
# three of four, so they are still detected (and named) but not traded.
HORIZONTAL_KINDS = (1, 6)

BREAKOUT_RULES = E.Rules(
    lookback=250, vol_mult=1.5, base_days=20, max_base_pct=12.0, max_extension_pct=4.0,
    min_price=MIN_PRICE, min_turnover_cr=MIN_TURNOVER_CR, strong_close=0.6, regime="nifty50",
    min_rs=0.0, stop_atr=2.0, max_risk_pct=6.0, target_r=2.0, max_hold=20, cost_pct=COST_PCT,
)


def _rsi(close: pd.Series, n: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0)


def _range_pct(high: pd.Series, low: pd.Series, n: int, skip: int = 0) -> pd.Series:
    """(highest high - lowest low) / highest high over ``n`` sessions ending ``skip`` sessions ago, %."""
    hi = high.shift(skip).rolling(n).max()
    lo = low.shift(skip).rolling(n).min()
    return (hi - lo) / hi * 100


# One scan computes each stock's indicators once: the swing list, the value screen and the
# multibagger screen all ask for them. Keyed by the frame object, checked against its size
# and last bar so a frame changed in place is recomputed.
_MEMO: dict[int, tuple[pd.DataFrame, tuple, pd.DataFrame]] = {}
_MEMO_MAX = 4000


def indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Every column the setups need (cached per frame for the life of the process)."""
    sig = _signature(df)
    hit = _MEMO.get(id(df))
    if hit is not None and hit[0] is df and hit[1] == sig:
        return hit[2]
    ind = _indicators(df)
    if len(_MEMO) >= _MEMO_MAX:
        _MEMO.clear()
    _MEMO[id(df)] = (df, sig, ind)
    return ind


PARALLEL_MIN = 64   # frames: below this, worker start-up costs more than it saves


def _signature(df: pd.DataFrame) -> tuple:
    return (len(df), df.index[-1] if len(df) else None, float(df["Close"].iloc[-1]) if len(df) else None)


def _compute_chunk(frames: list[pd.DataFrame]) -> list[pd.DataFrame]:
    return [_indicators(df) for df in frames]


def warm_indicators(frames, workers: int | None = None) -> None:
    """Compute the indicators of many frames on every CPU core and keep them in the memo,
    so the ``indicators(df)`` calls that follow return at once. Each frame's columns are
    the same pure function of its own bars either way; any failure falls back to the
    one-by-one path."""
    import os
    from concurrent.futures import ProcessPoolExecutor

    todo = []
    for df in frames:
        hit = _MEMO.get(id(df))
        if not (hit is not None and hit[0] is df and hit[1] == _signature(df)):
            todo.append(df)
    workers = workers or min(os.cpu_count() or 1, 8)   # more workers only add start-up and transfer time
    if len(todo) < PARALLEL_MIN or workers < 2:
        return
    chunks = [todo[k::workers] for k in range(workers)]
    try:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_compute_chunk, chunks))
    except Exception:  # no worker processes here (sandbox, frozen app): compute on demand
        return
    if len(_MEMO) + len(todo) >= _MEMO_MAX:
        _MEMO.clear()
    for chunk, out in zip(chunks, results, strict=True):
        for df, ind in zip(chunk, out, strict=True):
            _MEMO[id(df)] = (df, _signature(df), ind)


def _indicators(df: pd.DataFrame) -> pd.DataFrame:
    base = E.indicator_columns(df, BREAKOUT_RULES)
    c, h, low, vol = df["Close"], df["High"], df["Low"], df["Volume"]
    new: dict[str, pd.Series] = {}
    new["sma5"] = c.rolling(5).mean()
    new["sma10"] = c.rolling(10).mean()
    new["sma150"] = c.rolling(150).mean()
    new["ema10"] = c.ewm(span=10, adjust=False).mean()
    new["ema20"] = c.ewm(span=20, adjust=False).mean()
    new["rsi14"] = _rsi(c, 14)
    new["low5"] = low.rolling(5).min()
    new["low10"] = low.rolling(10).min()
    new["high10"] = h.rolling(10).max()
    new["high52_incl"] = h.rolling(250, min_periods=120).max()
    new["low52"] = low.rolling(250, min_periods=120).min()
    new["vol10"] = vol.rolling(10).mean()
    new["adr_pct"] = (h / low - 1).rolling(20).mean() * 100
    # VCP contractions: three windows, oldest to newest.
    new["c1"] = _range_pct(h, low, 25, 25)   # sessions -50..-26
    new["c2"] = _range_pct(h, low, 15, 10)   # sessions -25..-11
    new["c3"] = _range_pct(h, low, 10, 0)    # the last 10 sessions
    # Qullamaggie: the run into the flag (low of sessions -70..-11 to the high of the last 40).
    new["run_pct"] = (h.rolling(40).max() / low.shift(10).rolling(60).min() - 1) * 100
    new["gap_pct"] = (df["Open"] / c.shift(1) - 1) * 100
    new["day_pct"] = (c / c.shift(1) - 1) * 100
    # IBD-style weighted 12-month return: the input to the cross-sectional RS rank.
    new["rs_raw"] = (0.4 * (c / c.shift(63) - 1) + 0.2 * (c / c.shift(126) - 1)
                     + 0.2 * (c / c.shift(189) - 1) + 0.2 * (c / c.shift(250) - 1))
    new["rs_rank"] = pd.Series(np.nan, index=df.index)  # filled by add_rs_rank over the whole universe
    # O'Neil's up/down volume ratio: volume on up days over volume on down days, 50 sessions.
    chg = c.diff()
    up_v = vol.where(chg > 0, 0.0).rolling(50).sum()
    dn_v = vol.where(chg < 0, 0.0).rolling(50).sum()
    new["ud_ratio"] = up_v / dn_v.replace(0, np.nan)
    # Buy Before Breakout: the base's pivot (the 60-session high, set 20+ sessions ago) and
    # the pocket-pivot volume test (the largest down-day volume of the prior 10 sessions).
    recent20 = h.shift(1).rolling(20).max()
    older = h.shift(21).rolling(40).max()
    new["bbb_pivot"] = older.where(older >= recent20)
    new["down_v10"] = vol.where(chg < 0, 0.0).shift(1).rolling(10).max()
    new["ema50"] = c.ewm(span=50, adjust=False).mean()
    cols = {**base, **new}
    cols.update(_retest_columns(df, cols))
    cols.update(_demand_columns(df, cols))
    return E.with_columns(df, cols)


# Breakout + retest parameters.
RETEST_MIN_AGE, RETEST_MAX_AGE = 3, 20   # sessions since the breakout
RETEST_BASE_DAYS = 20                     # closes under the level before a breakout counts as fresh
RETEST_RUN_PCT = 4.0                      # the breakout must first move this far above the level
RETEST_TOUCH_PCT = 3.0                    # the pullback low comes within this of the level
RETEST_HOLD_PCT = 3.0                     # and no close more than this under it


RETEST_BASE_WINDOW = 150                  # cup / triangle base: up to 30 weeks
SWING = 5                                 # a swing high/low: the extreme of 5 bars each side


def _swings(x: np.ndarray, high: bool) -> np.ndarray:
    """Indices of swing highs (or lows): the extreme of ``SWING`` bars on each side."""
    k = SWING
    if len(x) < 2 * k + 1:
        return np.asarray([], dtype=int)
    win = np.lib.stride_tricks.sliding_window_view(x, 2 * k + 1)
    ext = win.max(axis=1) if high else win.min(axis=1)
    idx = np.flatnonzero(x[k: len(x) - k] == ext) + k
    return idx.astype(int)


def _ct_line(h: np.ndarray, c: np.ndarray, sh: np.ndarray, t: int) -> float:
    """The falling resistance line at bar ``t``: from the highest swing high of the last
    250 sessions through the lower swing highs after it (the least steep line that keeps
    every later swing high under it). NaN when there is no valid falling line, or when a
    close already broke it before ``t``."""
    conf = sh[(sh <= t - SWING) & (sh >= t - 250)]
    if len(conf) < 2:
        return np.nan
    p1 = conf[np.argmax(h[conf])]
    later = conf[conf >= p1 + 15]
    if not len(later):
        return np.nan
    slope = float(((h[later] - h[p1]) / (later - p1)).max())
    if slope >= 0:
        return np.nan
    span = np.arange(p1 + 1, t)
    if len(span) and (c[span] > h[p1] + slope * (span - p1)).any():
        return np.nan  # already broken earlier: not a fresh break
    return h[p1] + slope * (t - p1)


def _retest_columns(df: pd.DataFrame, cols) -> dict[str, np.ndarray]:
    """The latest fresh breakout of a level and what price did after it, per bar:
    ``rt_kind`` (see RETEST_KINDS), ``rt_level``, ``rt_age``, ``rt_low`` / ``rt_minclose`` /
    ``rt_peak`` since the breakout and ``rt_pullvol`` (average volume after it / breakout volume)."""
    c = df["Close"].to_numpy(dtype=float)
    h = df["High"].to_numpy(dtype=float)
    low = df["Low"].to_numpy(dtype=float)
    v = df["Volume"].to_numpy(dtype=float)
    pivot = cols["pivot"].to_numpy(dtype=float)
    vol50 = cols["vol50"].to_numpy(dtype=float)
    cpos = cols["close_pos"].to_numpy(dtype=float)
    sma50 = cols["sma50"].to_numpy(dtype=float)
    hi_s = df["High"]
    # A fresh breakout clears a level set 20+ sessions ago (a base under it), not
    # yesterday's high in a stock already running.
    gap = RETEST_BASE_DAYS + 1
    recent = hi_s.shift(1).rolling(RETEST_BASE_DAYS).max().to_numpy(dtype=float)
    older52 = hi_s.shift(gap).rolling(250 - RETEST_BASE_DAYS, min_periods=100).max().to_numpy(dtype=float)
    ath = hi_s.shift(gap).expanding(min_periods=500).max().to_numpy(dtype=float)
    base_hi = hi_s.shift(gap).rolling(RETEST_BASE_WINDOW - RETEST_BASE_DAYS, min_periods=60).max().to_numpy(dtype=float)
    base_lo = df["Low"].shift(1).rolling(RETEST_BASE_WINDOW, min_periods=60).min().to_numpy(dtype=float)
    sh, sl = _swings(h, True), _swings(low, False)
    n = len(c)

    def flag(t: int):
        """(6, flag high) when bar ``t`` breaks a flag: a pole of 15%+ in 15 sessions or less,
        then a flag of 5-20 sessions no deeper than 12%, starting at the pole's top."""
        for f in (5, 8, 12, 16, 20):
            a = t - f
            if a - 15 < 0:
                return None
            top = h[max(a - 3, 0):a + 3].max()          # the pole's top
            fhi = max(h[a:t].max(), top)                # the flag's resistance includes it
            flo = low[a:t].min()
            if (fhi - flo) / fhi > 0.12 or c[t] <= fhi:
                continue
            pole_lo = low[a - 15:a].min()
            if fhi / pole_lo - 1 >= 0.15 and h[a:t].max() <= top * 1.01:   # the flag drifts, it does not climb
                return 6, fhi
        return None
    keys = ("rt_kind", "rt_level", "rt_age", "rt_low", "rt_minclose", "rt_peak", "rt_pullvol")
    out = {k: np.full(n, np.nan) for k in keys}

    def horizontal(t: int):
        """(kind, level) of a fresh horizontal breakout at ``t``, or None."""
        if recent[t] != recent[t]:
            return None
        if ath[t] == ath[t] and pivot[t] == pivot[t] and c[t] > ath[t] >= recent[t] and ath[t] >= pivot[t] * 0.999:
            return 1, ath[t]
        if pivot[t] == pivot[t] and c[t] > pivot[t] and older52[t] >= recent[t]:
            return 2, pivot[t]
        lvl = base_hi[t]
        if not (lvl == lvl and base_lo[t] == base_lo[t] and c[t] > lvl >= recent[t]):
            return None
        depth = (lvl - base_lo[t]) / lvl * 100
        if not 12.0 <= depth <= 50.0:
            return None
        tops = sh[(sh >= t - RETEST_BASE_WINDOW) & (sh <= t - SWING) & (h[sh] >= lvl * 0.97)]
        if len(tops) >= 2:
            lows = sl[(sl > tops[0]) & (sl <= t - SWING)]
            if len(lows) >= 2 and low[lows[-1]] > low[lows[-2]]:
                return 3, lvl
        return 4, lvl

    b = -1
    kind = level = bvol = lo = mc = pk = vsum = 0.0
    for t in range(n):
        volume_ok = vol50[t] == vol50[t] and v[t] >= 1.5 * vol50[t] and cpos[t] >= 0.5
        hit = horizontal(t) if volume_ok else None
        if hit is not None and hit[0] in (3, 4) or hit is None and volume_ok:
            fl = flag(t)  # a flag beats a broad base: its level is the nearer resistance
            hit = fl or hit
        if hit is None and volume_ok and sma50[t] == sma50[t] and c[t] > sma50[t]:
            line = _ct_line(h, c, sh, t)
            past = sh[(sh <= t - SWING) & (sh >= t - 250)]
            if line == line and c[t] > line and len(past) and h[past].max() >= c[t] * 1.10:
                hit = (5, line)  # a real fall first: the year's high is 10%+ above the break
        if hit is not None:
            b, (kind, level), bvol, pk = t, hit, v[t], h[t]
            lo, mc, vsum = np.inf, np.inf, 0.0
            continue
        if b < 0:
            continue
        age = t - b
        if age > RETEST_MAX_AGE:
            b = -1
            continue
        lo, mc, pk = min(lo, low[t]), min(mc, c[t]), max(pk, h[t])
        vsum += v[t - 1] if age > 1 else 0.0
        out["rt_kind"][t], out["rt_level"][t], out["rt_age"][t] = kind, level, age
        out["rt_low"][t], out["rt_minclose"][t], out["rt_peak"][t] = lo, mc, pk
        out["rt_pullvol"][t] = (vsum / (age - 1)) / bvol if age > 1 and bvol > 0 else np.nan
    return out


# Demand zones (supply and demand). Tested 2017-2026 on the 10-year cache, 2026-12-01.
DZ_MAX_BASE = 5          # base candles (body <= half the range)
DZ_LEG_BODY = 0.6        # leg-out candle: body >= 60% of its range,
DZ_LEG_ATR = 1.5         # range >= 1.5 ATR,
DZ_LEG_VOL = 1.5         # volume >= 1.5x the 50-day average
DZ_MAX_ZONE_PCT = 8.0    # zone height at most 8% of price (it is the stop)
DZ_DEPART_PCT = 6.0      # price must run 6%+ (and 2 zone heights) above it within 15 sessions
DZ_MAX_AGE = 250         # a zone untouched for a year is forgotten
DZ_MIN_RR = 3.0          # the supply above (the run-up high) at least 3R from the entry
DZ_NEAR_PCT = 12.0       # only while the close is within 12% of the zone (tested: +0.25R; a 5% limit dropped the
                         # best trades, the fast falls into a zone, to +0.19R)


def _demand_columns(df: pd.DataFrame, cols) -> dict[str, np.ndarray]:
    """The nearest fresh rally-base-rally demand zone under price at each close:
    ``dz_prox`` (top of the zone, the limit buy), ``dz_dist`` (its bottom), ``dz_peak`` (the
    high of the run away from it: the supply above) and ``dz_age``. A zone is consumed by the
    first bar that trades into it (fresh zones only), whether or not a trade was taken."""
    o, h = df["Open"].to_numpy(dtype=float), df["High"].to_numpy(dtype=float)
    low, c = df["Low"].to_numpy(dtype=float), df["Close"].to_numpy(dtype=float)
    v = df["Volume"].to_numpy(dtype=float)
    atr = cols["atr"].to_numpy(dtype=float)
    vol50 = cols["vol50"].to_numpy(dtype=float)
    n = len(c)
    rng, body = h - low, np.abs(c - o)
    boring = (rng > 0) & (body <= 0.5 * rng)
    keys = ("dz_prox", "dz_dist", "dz_peak", "dz_age")
    out = {k: np.full(n, np.nan) for k in keys}
    zones: list[list] = []   # [t, prox, dist, peak, active]
    for t in range(n):
        keep = []
        for z in zones:
            zt, prox, dist, peak, active = z
            if t - zt > DZ_MAX_AGE:
                continue
            if not active:
                if low[t] < dist:
                    continue
                z[3] = peak = max(peak, h[t])
                if peak >= prox * (1 + DZ_DEPART_PCT / 100) and peak >= prox + 2 * (prox - dist):
                    z[4] = True
                elif t - zt > 15:
                    continue
            elif low[t] <= prox:
                continue           # first touch: the zone is used up
            else:
                z[3] = max(peak, h[t])
            keep.append(z)
        zones = keep
        # A new zone: bar t is a big up candle on volume out of 1-5 small-bodied candles
        # that followed a rally (rally-base-rally).
        if (t >= 12 and c[t] > o[t] and rng[t] > 0 and body[t] >= DZ_LEG_BODY * rng[t]
                and atr[t - 1] > 0 and rng[t] >= DZ_LEG_ATR * atr[t - 1]
                and vol50[t] > 0 and v[t] >= DZ_LEG_VOL * vol50[t]):
            k = 0
            while k < DZ_MAX_BASE and boring[t - 1 - k]:
                k += 1
            if k:
                b0 = t - k
                prox = max(o[b0:t].max(), c[b0:t].max())
                dist = min(low[b0:t].min(), low[t])
                if (c[t] > h[b0:t].max() and prox > dist and (prox - dist) / prox * 100 <= DZ_MAX_ZONE_PCT
                        and b0 - 6 >= 0 and c[b0 - 1] > c[b0 - 6]):
                    zones.append([t, prox, dist, h[t], False])
        live = [z for z in zones if z[4]]
        if live:
            z = max(live, key=lambda z: z[1])   # the nearest zone under price is touched first
            out["dz_prox"][t], out["dz_dist"][t], out["dz_peak"][t], out["dz_age"][t] = z[1], z[2], z[3], t - z[0]
    return out


def add_rs_rank(inds: dict[str, pd.DataFrame], extra: dict[str, pd.DataFrame] | None = None) -> None:
    """Minervini's relative-strength rank: each stock's weighted 12-month return as a
    percentile (0-99) of the whole universe on each date, written into ``ind["rs_rank"]``.
    ``extra`` stocks (micro caps) are ranked against ``inds`` without changing its ranks."""
    if not inds:
        return
    panel = pd.DataFrame({s: d["rs_raw"] for s, d in inds.items()})
    ranks = panel.rank(axis=1, pct=True) * 99
    for s, d in inds.items():
        d["rs_rank"] = ranks[s].reindex(d.index)
    counted = panel.notna().sum(axis=1).replace(0, np.nan)
    for s, d in (extra or {}).items():
        x = d["rs_raw"].reindex(panel.index)
        below = panel.lt(x, axis=0).sum(axis=1)
        d["rs_rank"] = ((below + 1) / (counted + 1) * 99).where(x.notna()).reindex(d.index)


# Follow the money (delivery % trend). Episodic pivots are exempt.
MONEY_IN = 1.05
MONEY_OUT = 1.00
MONEY_EXEMPT = ("ep", "demand")   # demand: tested without the delivery filter
EXIT_RULE = ("sell half at the target and move the stop to your buy price; "
             "sell the rest on a close below the 20-day EMA (next open)")


def add_delivery(ind: pd.DataFrame, deliv_pct: pd.Series | None) -> None:
    """Write NSE delivery % and its trend (20-day mean / 100-day mean) into ``ind``."""
    if deliv_pct is None or deliv_pct.dropna().empty:
        ind["deliv_pct"] = np.nan
        ind["dp_trend"] = np.nan
        return
    dp = deliv_pct.reindex(ind.index)
    ind["deliv_pct"] = dp
    ind["dp_trend"] = dp.rolling(20, min_periods=12).mean() / dp.rolling(100, min_periods=60).mean()


def money_flow(name: str, row: pd.Series) -> str:
    """'in', 'flat', 'out', 'exempt' or 'unknown' (no delivery data), from the delivery % trend."""
    if name in MONEY_EXEMPT:
        return "exempt"
    v = row.get("dp_trend", np.nan)
    if v is None or v != v:
        return "unknown"
    return "in" if v >= MONEY_IN else ("flat" if v >= MONEY_OUT else "out")


class _Cols:
    """A frame's columns as float numpy arrays, each converted once. The signal rules run on
    these: pandas builds a new Series for every comparison, and on 260-bar frames that
    overhead, not the arithmetic, was most of a scan's time. NaN compares False in both."""

    def __init__(self, ind: pd.DataFrame):
        self.ind, self.n, self._a = ind, len(ind), {}

    def __getitem__(self, key: str) -> np.ndarray:
        a = self._a.get(key)
        if a is None:
            a = self._a[key] = self.ind[key].to_numpy(dtype=float)
        return a


def _shift(a: np.ndarray, k: int) -> np.ndarray:
    """``pd.Series.shift(k)`` for a float array (k > 0)."""
    out = np.full(len(a), np.nan)
    if k < len(a):
        out[k:] = a[:-k]
    return out


def _liquid_np(x: _Cols) -> np.ndarray:
    return (x["Close"] >= MIN_PRICE) & (x["turnover_cr"] >= MIN_TURNOVER_CR) & ~np.isnan(x["atr"])


def _liquid(ind: pd.DataFrame) -> pd.Series:
    with np.errstate(invalid="ignore"):
        return pd.Series(_liquid_np(_Cols(ind)), index=ind.index)


def _trend_np(x: _Cols, min_rs: float = 70.0) -> np.ndarray:
    c, s50, s150, s200 = x["Close"], x["sma50"], x["sma150"], x["sma200"]
    rs = x["rs_rank"]
    rs_ok = (rs >= min_rs) if (~np.isnan(rs)).any() else np.ones(x.n, dtype=bool)
    return (
        (c > s150) & (c > s200)                       # 1. above the 150 and 200-day
        & (s150 > s200)                               # 2. 150 above 200
        & (s200 > _shift(s200, 22))                   # 3. 200-day rising a month
        & (s50 > s150) & (s50 > s200)                 # 4. 50 above both
        & (c > s50)                                   # 5. above the 50-day
        & (c >= x["low52"] * 1.30)                    # 6. 30%+ above the 52-week low
        & (c >= x["high52_incl"] * 0.75)              # 7. within 25% of the high
        & rs_ok                                       # 8. RS rank >= 70
    )


def trend_template(ind: pd.DataFrame, min_rs: float = 70.0) -> pd.Series:
    """Minervini's 8-point Trend Template (a stage-2 uptrend)."""
    with np.errstate(invalid="ignore"):
        return pd.Series(_trend_np(_Cols(ind), min_rs), index=ind.index)


def _market_ok(ind: pd.DataFrame, market: pd.DataFrame | None) -> pd.Series:
    if market is None:
        return pd.Series(True, index=ind.index)
    ok = market["nifty"] > market["nifty_sma50"]
    return ok.reindex(ind.index).fillna(False).astype(bool)


def signals(name: str, ind: pd.DataFrame, market: pd.DataFrame | None, shared: dict | None = None) -> pd.Series:
    """Bars where strategy ``name`` signals, using only data through each bar.

    ``shared``: pass the same empty dict for every strategy on one frame (and market) and
    the pieces they have in common (columns, liquidity, market filter, Trend Template) are
    computed once instead of once per strategy. Results are identical either way."""
    if name == "breakout":
        return E.signal_mask(ind, BREAKOUT_RULES, market)
    if name not in STRATEGIES + RETIRED:
        raise ValueError(f"unknown strategy {name!r}")
    memo = shared if shared is not None else {}

    def once(key, fn):
        if key not in memo:
            memo[key] = fn()
        return memo[key]

    with np.errstate(invalid="ignore"):
        m = _rule(name, ind, market, once)
    return pd.Series(m, index=ind.index)


def _rule(name: str, ind: pd.DataFrame, market: pd.DataFrame | None, once) -> np.ndarray:
    x = once("cols", lambda: _Cols(ind))
    base = once("liquid", lambda: _liquid_np(x))
    c = x["Close"]

    def mkt_ok():
        return once("market_ok", lambda: _market_ok(ind, market).to_numpy(dtype=bool))

    def stage2():
        return once("trend", lambda: _trend_np(x))

    if name == "vcp":
        return (
            base & stage2() & mkt_ok()
            & (x["c1"] > x["c2"]) & (x["c2"] > x["c3"])           # each contraction shallower
            & (x["c1"] <= 35) & (x["c3"] <= 10)                    # a sane base, a tight finish
            & (x["vol10"] < x["vol50"])                            # volume drying up
            & (c >= x["high10"] * 0.95) & (c >= x["high52_incl"] * 0.85)
        )
    if name == "flag":
        return (
            base & mkt_ok()
            & (x["run_pct"] >= 30) & (x["adr_pct"] >= 3.0)
            & (x["sma10"] > x["sma20"]) & (x["sma20"] > x["sma50"])
            & (c > x["sma20"]) & (c > x["sma200"])
            & (x["c3"] <= 15) & (x["vol10"] < x["vol50"])          # a quiet, tight flag
            & (c >= x["high10"] * 0.95)
        )
    if name == "ep":
        return (
            base & (c > x["sma200"])
            & (x["gap_pct"] >= 3.0) & (x["day_pct"] >= 6.0)
            & (x["Volume"] >= 3.0 * x["vol50"]) & (x["close_pos"] >= 0.6)
        )
    if name == "crossback":
        # Touched the 20-EMA in the last 3 bars (pandas' rolling(3) left the first two True).
        hit = x["Low"] <= x["ema20"] * 1.005
        touched = hit.copy()
        touched[1:] |= hit[:-1]
        touched[2:] |= hit[:-2]
        touched[:2] = True
        return (
            base & mkt_ok() & stage2()
            & (x["ema10"] > x["ema20"]) & (x["ema20"] > x["sma50"])
            & touched & (c > x["ema10"])                           # dipped to the EMAs, reclaimed
            & (c > _shift(x["High"], 1)) & (x["close_pos"] >= 0.6)
        )
    if name in ("retest", "ct"):
        lvl, kind = x["rt_level"], x["rt_kind"]
        if name == "retest":   # horizontal levels: a stage-2 trend
            trend = np.isin(kind, HORIZONTAL_KINDS) & (c > x["sma50"]) & (x["sma50"] > x["sma200"])
        else:                  # a trendline break is a reversal: the 50-DMA is enough
            trend = (kind == 5) & (c > x["sma50"])
        return (
            base & mkt_ok() & trend
            & (x["rt_age"] >= RETEST_MIN_AGE)
            & (x["rt_peak"] >= lvl * (1 + RETEST_RUN_PCT / 100))          # it broke out for real
            & (x["rt_low"] <= lvl * (1 + RETEST_TOUCH_PCT / 100))         # came back to test the level
            & (x["rt_minclose"] >= lvl * (1 - RETEST_HOLD_PCT / 100))     # and the level held
            & (x["rt_pullvol"] < 0.75)                                     # on lighter volume
            & (c > _shift(x["High"], 1)) & (x["close_pos"] >= 0.5)         # the bounce
            & (c >= lvl) & (c <= lvl * 1.08)                               # near the level, not extended
        )
    if name == "demand":
        prox, dist = x["dz_prox"], x["dz_dist"]
        stop = dist * DZ_STOP_BUFFER
        return (
            base & mkt_ok()
            & (c > x["sma200"]) & (x["sma50"] > x["sma200"]) & (x["sma200"] > _shift(x["sma200"], 22))
            & (prox > stop) & ((x["dz_peak"] - prox) >= DZ_MIN_RR * (prox - stop))
            & (c <= prox * (1 + DZ_NEAR_PCT / 100))
        )
    if name == "bbb":
        piv = x["bbb_pivot"]
        return (
            base & mkt_ok() & stage2()
            & (c < piv) & (c >= piv * 0.92)                                # in the base, under the pivot
            & (c > _shift(c, 1)) & (x["Volume"] > x["down_v10"])           # a pocket pivot
            & (c > x["ema10"])
            & (c <= x["ema50"] * 1.30) & (c >= x["sma50"] * 0.94)          # not extended, not broken
        )
    raise ValueError(f"unknown strategy {name!r}")


# Swing stop band (percent below the entry). None leaves each strategy's own stop.
# 5-10% (targets 2R = 10-20%): tested 2017-2026 on a point-in-time universe, breakouts
# kept their edge (+0.53% / +0.71% / +0.04% per trade by period vs +0.53 / +0.48 / +0.11%).
DZ_STOP_BUFFER = 0.995   # demand stop: 0.5% under the zone
DZ_MIN_STOP_PCT = 2.0    # demand stop at least 2% under the entry (user: 2-8%; tested +0.27R vs +0.25R for
                         # the raw zone, whose sub-2% stops get shaken out by noise)
STOP_BAND_EXEMPT = ("demand",)   # its stop is the zone (tested), not the 5-10% band
STOP_MIN_PCT: float | None = 5.0
STOP_MAX_PCT: float | None = 10.0
TARGET_R = 2.0


def setup_for(name: str, row: pd.Series) -> Setup | None:
    """The trade plan for a signal bar of strategy ``name``, inside the stop band."""
    s = _raw_setup(name, row)
    if s is None or name in STOP_BAND_EXEMPT or (STOP_MIN_PCT is None and STOP_MAX_PCT is None):
        return s
    stop = s.stop
    if STOP_MIN_PCT is not None:
        stop = min(stop, s.entry * (1 - STOP_MIN_PCT / 100))
    if STOP_MAX_PCT is not None:
        stop = max(stop, s.entry * (1 - STOP_MAX_PCT / 100))
    stop = round(stop, 2)
    target = s.target
    if not s.exit_sma5:
        target = round(s.entry + TARGET_R * (s.entry - stop), 2)
    return Setup(s.strategy, s.entry_type, s.entry, stop, target, s.exit_rule, None, s.exit_sma5)


def _raw_setup(name: str, row: pd.Series) -> Setup | None:
    if name == "breakout":
        p = E.plan_for(row, BREAKOUT_RULES)
        if p is None:
            return None
        return Setup(name, "stop", p.trigger, p.stop, p.target, EXIT_RULE, None)
    if name == "vcp":
        trigger = round(float(row["high10"]) * 1.001, 2)
        return _fixed(name, trigger, float(row["low10"]) * 0.998, 2.0)
    if name == "flag":
        trigger = round(float(row["high10"]) * 1.001, 2)
        return _fixed(name, trigger, float(row["low5"]) * 0.998, 2.0)
    if name == "ep":
        trigger = round(float(row["High"]) * 1.001, 2)
        return _fixed(name, trigger, float(row["Low"]) * 0.998, 2.0)
    if name == "crossback":
        trigger = round(float(row["High"]) * 1.001, 2)
        stop = min(float(row["low5"]), float(row["ema20"])) * 0.995
        return _fixed(name, trigger, stop, 2.0)
    if name == "bbb":
        return _fixed(name, round(float(row["High"]) * 1.001, 2), float(row["Low"]) * 0.998, 2.0)
    if name in ("retest", "ct"):
        trigger = round(float(row["High"]) * 1.001, 2)
        stop = min(float(row["rt_low"]), float(row["rt_level"]) * 0.99) * 0.995
        return _fixed(name, trigger, stop, 2.0)
    if name == "demand":
        entry = float(row["dz_prox"])
        stop = min(float(row["dz_dist"]) * DZ_STOP_BUFFER, entry * (1 - DZ_MIN_STOP_PCT / 100))
        s = _fixed(name, entry, stop, 2.0)
        return None if s is None else Setup(name, "limit", s.entry, s.stop, s.target, s.exit_rule, None)
    raise ValueError(f"unknown strategy {name!r}")


def _fixed(name: str, trigger: float, stop: float, r: float) -> Setup | None:
    risk = trigger - stop
    if risk <= 0:
        return None
    return Setup(name, "stop", round(trigger, 2), round(stop, 2), round(trigger + r * risk, 2), EXIT_RULE, None)


def _leg(o, h, low, c, trail, e, n, stop, target):
    """One position from bar ``e``: (exit price, exit bar, outcome), or None while still open."""
    for j in range(e, n):
        if j > e and o[j] <= stop:
            return o[j], j, "stop"
        if low[j] <= stop:
            return stop, j, "stop"
        if target is not None:
            if j > e and o[j] >= target:
                return o[j], j, "target"
            if h[j] >= target:
                return target, j, "target"
        if trail is not None and j > e and c[j] < trail[j]:
            return (o[j + 1], j + 1, "trail") if j + 1 < n else None
    return None


def run_exit(o, h, low, c, ema20, e: int, entry: float, stop: float, target: float):
    """The swing exit from entry bar ``e``: half at ``target`` (then the stop moves to the
    buy price), the rest on a close below the 20-day EMA. Returns
    ``(gross return, exit bar, outcome)``, or None while the trade is still open."""
    n = len(o)
    a = _leg(o, h, low, c, None, e, n, stop, target)
    if a is None:
        return None
    if a[2] != "target":
        return a[0] / entry - 1, a[1], a[2]
    if a[1] + 1 >= n:
        return None
    b = _leg(o, h, low, c, ema20, a[1] + 1, n, entry, None)
    if b is None:
        return None
    gross = (a[0] / entry - 1 + b[0] / entry - 1) / 2
    return gross, b[1], "target/" + ("breakeven" if b[2] == "stop" else "trail")


# A one-day move this big is almost always a corporate action the data did not adjust for
# (a demerger, or an unadjusted split): NSE's circuit limits are 20% for most stocks.
JUMP_PCT = 40.0


def jumps(o: np.ndarray, c: np.ndarray) -> np.ndarray:
    """True on bars whose open or close is JUMP_PCT+ away from the previous close."""
    prev = np.roll(c, 1)
    prev[0] = np.nan
    with np.errstate(divide="ignore", invalid="ignore"):
        big = (np.abs(c / prev - 1) * 100 >= JUMP_PCT) | (np.abs(o / prev - 1) * 100 >= JUMP_PCT)
    return np.nan_to_num(big, nan=0).astype(bool)


def has_jump(df: pd.DataFrame, bars: int = 260) -> bool:
    """A corporate-action jump in the last ``bars`` sessions: its averages and highs are unreliable."""
    tail = df.iloc[-bars:]
    return bool(jumps(tail["Open"].to_numpy(dtype=float), tail["Close"].to_numpy(dtype=float)).any())


def simulate(ind: pd.DataFrame, i: int, s: Setup, arrays) -> dict | None:
    """Replay one setup from signal bar ``i``. None: no fill, skipped, still open, or the
    trade spans a corporate-action jump (its result would be an artifact)."""
    o, h, low, c, ema20 = arrays
    n = len(o)
    e = i + 1
    if e >= n:
        return None
    if s.entry_type == "limit":
        if low[e] > s.entry or o[e] <= s.stop:
            return None  # never came down to the order, or opened through the stop
        entry = min(s.entry, o[e])
    else:
        if h[e] < s.entry:
            return None
        entry = max(s.entry, o[e])
        if entry > s.entry * 1.03:
            return None  # gapped >3% over the trigger: no chasing
    risk = entry - s.stop
    if risk <= 0:
        return None
    target = entry + (s.target - s.entry)
    res = run_exit(o, h, low, c, ema20, e, entry, s.stop, target)
    if res is None:
        return None
    gross, j, outcome = res
    if jumps(o[max(i - 260, 0): j + 1], c[max(i - 260, 0): j + 1]).any():
        return None  # the signal or the trade sits on unadjusted data
    net = gross - COST_PCT / 100
    t_hit = None
    if outcome.startswith("target"):
        t_hit = next(k for k in range(e, j + 1) if h[k] >= target) - e + 1
    return {"entry_date": ind.index[e], "exit_date": ind.index[j], "entry": entry,
            "outcome": outcome, "days": j - e + 1, "ret_pct": net * 100, "r": net * entry / risk,
            "stop": s.stop, "days_to_target": t_hit}


def backtest(name: str, ind: pd.DataFrame, market: pd.DataFrame | None,
             start=None, end=None, money: bool = True) -> list[dict]:
    """Every closed trade of ``name`` on one stock. ``money``: only the trades the live scan
    can grade GOOD (money IN, or an exempt strategy, or a stock with no delivery data)."""
    mask = signals(name, ind, market).to_numpy()
    arrays = tuple(ind[k].to_numpy(dtype=float) for k in ("Open", "High", "Low", "Close", "ema20"))
    has_dp = "dp_trend" in ind and ind["dp_trend"].notna().any()
    trades, busy = [], -1
    for i in np.flatnonzero(mask):
        d = ind.index[i]
        if i <= busy or (start is not None and d < start) or (end is not None and d > end):
            continue
        row = ind.iloc[i]
        if money and has_dp and money_flow(name, row) not in ("in", "exempt"):
            continue
        s = setup_for(name, row)
        if s is None:
            continue
        t = simulate(ind, i, s, arrays)
        if t is None:
            continue
        t.update(signal_date=d, strategy=name)
        trades.append(t)
        busy = i + t["days"]
    return trades
