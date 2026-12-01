"""Option-BUYING setups on the index's 5-minute chart. The same functions feed the backtest and the
live watcher, so a live alert is exactly what was tested.

Each setup returns Orders: buy a CE (bullish) or PE (bearish) when the index trades through
`trigger`, with the stop and target written on the INDEX (spot) chart, the way these traders work:
the option is only the vehicle, the chart decides.

Setups (fixed rules, not tuned to the data; sources in docs/OPTIONS.md):
  ema5     Power of Stocks (Subasish Pani) 5 EMA: PE on 5-min, CE on 15-min. Alert candle = a candle
           entirely on one side of the 5 EMA (not touching it); trade the break of its far end;
           stop = the alert candle's other end; target 1:3.
  orb      Opening-range breakout: the 09:15-09:30 range; first 5-min close outside it (before
           13:00); stop = the breakout candle's other end; target 1:2. One per day.
  pdhl     Previous-day high / low breakout with the 20-period average: 5-min close above the
           previous day's high and above the 20 SMA (CE), or below the low and the 20 SMA (PE);
           stop = breakout candle's other end; target 1:2.
  btst     "Closes at the day's high -> buy CE" (Power of Stocks): last bar closes in the top 10%
           of an up day's range (bottom 10% of a down day for PE); hold overnight, sell at 09:30.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, time

import numpy as np
import pandas as pd

ENTRY_FROM = time(9, 30)
LAST_ENTRY = time(14, 30)
SQUARE_OFF = time(15, 15)
MAX_PER_DAY = 2            # per setup per index
MIN_RISK_PCT = 0.0010      # stop at least 0.10% of the index away (else noise stops it out)
MAX_RISK_PCT = 0.0060      # and at most 0.60% (a wider stop costs too much premium)


@dataclass
class Order:
    setup: str
    symbol: str
    side: str            # "CE" or "PE"
    signal_ts: datetime  # bar close when the order was armed
    trigger: float       # index level that fills it (stop-entry)
    stop: float          # index level
    target: float        # index level
    expires: datetime    # cancel if not filled by then
    exit_by: datetime    # square off by then (or next morning for btst)
    overnight: bool = False
    trail: str | None = None   # "ema21": exit on a 5-min close back through the 21 EMA (momentum ride)
    note: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("signal_ts", "expires", "exit_by"):
            d[k] = d[k].isoformat()
        return d


def _ok_risk(entry: float, stop: float) -> bool:
    r = abs(entry - stop) / entry
    return MIN_RISK_PCT <= r <= MAX_RISK_PCT


def _at(d, t: time) -> datetime:
    return datetime.combine(d, t)


def _days(df: pd.DataFrame):
    return df.groupby(df.index.date, sort=True)


# ---- Power of Stocks 5 EMA ----------------------------------------------------------------------
def ema5(df5: pd.DataFrame, symbol: str) -> list[Order]:
    out: list[Order] = []
    e5 = df5["close"].ewm(span=5, adjust=False).mean()
    df15 = df5.resample("15min", origin="start_day", offset="15min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    e15 = df15["close"].ewm(span=5, adjust=False).mean()
    # PE: 5-min alert candle entirely ABOVE the 5 EMA; trade its low break; stop its high.
    for (ts, row), e in zip(df5.iterrows(), e5):
        bar_close = ts + pd.Timedelta(minutes=5)
        if row["low"] > e and ENTRY_FROM <= bar_close.time() <= LAST_ENTRY:
            entry, stop = row["low"], row["high"]
            if _ok_risk(entry, stop):
                out.append(Order("ema5", symbol, "PE", bar_close.to_pydatetime(), entry, stop,
                                 entry - 3 * (stop - entry), (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(),
                                 _at(ts.date(), SQUARE_OFF), note="5-min candle above the 5 EMA; break of its low"))
    # CE: 15-min alert candle entirely BELOW the 5 EMA; trade its high break; stop its low.
    for (ts, row), e in zip(df15.iterrows(), e15):
        bar_close = ts + pd.Timedelta(minutes=15)
        if row["high"] < e and ENTRY_FROM <= bar_close.time() <= LAST_ENTRY:
            entry, stop = row["high"], row["low"]
            if _ok_risk(entry, stop):
                out.append(Order("ema5", symbol, "CE", bar_close.to_pydatetime(), entry, stop,
                                 entry + 3 * (entry - stop), (bar_close + pd.Timedelta(minutes=15)).to_pydatetime(),
                                 _at(ts.date(), SQUARE_OFF), note="15-min candle below the 5 EMA; break of its high"))
    return out


# ---- Opening range breakout ---------------------------------------------------------------------
def orb(df5: pd.DataFrame, symbol: str) -> list[Order]:
    out: list[Order] = []
    for d, g in _days(df5):
        rng = g[g.index.time < time(9, 30)]
        if len(rng) < 3:
            continue
        hi, lo = rng["high"].max(), rng["low"].min()
        if (hi - lo) / lo > 0.012:          # a 1.2%+ opening range: the move already happened
            continue
        for ts, row in g[g.index.time >= time(9, 30)].iterrows():
            bar_close = ts + pd.Timedelta(minutes=5)
            if bar_close.time() > time(13, 0):
                break
            side = "CE" if row["close"] > hi else "PE" if row["close"] < lo else None
            if not side:
                continue
            entry = row["close"]
            stop = row["low"] if side == "CE" else row["high"]
            if not _ok_risk(entry, stop):
                break
            tgt = entry + 2 * (entry - stop)
            out.append(Order("orb", symbol, side, bar_close.to_pydatetime(), entry, stop, tgt,
                             (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(), _at(d, SQUARE_OFF),
                             note=f"5-min close {'above' if side == 'CE' else 'below'} the 09:15-09:30 range",
                             extra={"market": True}))
            break
    return out


# ---- Previous-day high / low breakout -----------------------------------------------------------
def pdhl(df5: pd.DataFrame, symbol: str) -> list[Order]:
    out: list[Order] = []
    sma = df5["close"].rolling(20).mean()
    prev = None
    for d, g in _days(df5):
        if prev is not None:
            pdh, pdl = prev["high"].max(), prev["low"].min()
            done = set()
            for ts, row in g[g.index.time >= time(9, 25)].iterrows():
                bar_close = ts + pd.Timedelta(minutes=5)
                if bar_close.time() > time(14, 0):
                    break
                s = sma.loc[ts]
                side = None
                if row["close"] > pdh and row["close"] > s and row["open"] <= pdh * 1.002:
                    side = "CE"
                elif row["close"] < pdl and row["close"] < s and row["open"] >= pdl * 0.998:
                    side = "PE"
                if not side or side in done:
                    continue
                done.add(side)
                entry = row["close"]
                stop = row["low"] if side == "CE" else row["high"]
                if not _ok_risk(entry, stop):
                    continue
                out.append(Order("pdhl", symbol, side, bar_close.to_pydatetime(), entry, stop,
                                 entry + 2 * (entry - stop), (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(),
                                 _at(d, SQUARE_OFF), note=f"5-min close through the previous day's "
                                 f"{'high' if side == 'CE' else 'low'} ({pdh if side == 'CE' else pdl:,.2f})",
                                 extra={"market": True}))
        prev = g
    return out


# ---- Close at the day's high / low -> overnight -------------------------------------------------
def btst(df5: pd.DataFrame, symbol: str) -> list[Order]:
    out: list[Order] = []
    days = list(_days(df5))
    for i, (d, g) in enumerate(days[:-1]):
        last = g.iloc[-1]
        if g.index[-1].time() < time(15, 25):
            continue
        hi, lo, op, cl = g["high"].max(), g["low"].min(), g["open"].iloc[0], last["close"]
        rng = hi - lo
        if rng <= 0 or abs(cl - op) / op < 0.004:
            continue
        nd = days[i + 1][0]
        side = "CE" if cl > op and cl >= hi - 0.1 * rng else "PE" if cl < op and cl <= lo + 0.1 * rng else None
        if not side:
            continue
        stop = lo if side == "CE" else hi
        sig = _at(d, time(15, 25))
        out.append(Order("btst", symbol, side, sig, cl, stop, cl + (cl - stop), _at(d, time(15, 30)),
                         _at(nd, time(9, 30)), overnight=True,
                         note=f"closed at the day's {'high' if side == 'CE' else 'low'}; sell at 09:30 tomorrow",
                         extra={"market": True}))
    return out


def session_avg(df5: pd.DataFrame) -> pd.Series:
    """VWAP without volume (an index has none): the running average of the bar's typical price
    (high + low + close) / 3 since 09:15, reset every session."""
    tp = (df5["high"] + df5["low"] + df5["close"]) / 3.0
    day = pd.Series(df5.index.date, index=df5.index)
    return tp.groupby(day).cumsum() / tp.groupby(day).cumcount().add(1)


# ---- EMA 9 / 21 crossover confirmed by the session-average (VWAP) cross --------------------------
def emavwap(df5: pd.DataFrame, symbol: str, trail: bool = False, confirm: bool = False) -> list[Order]:
    """CE when, on a 5-min close, the 9 EMA is above the 21 EMA AND price is above the session
    average, with at least one of the two newly true on this bar (the earliest moment both agree),
    on a green candle. PE mirrors it. Stop just beyond the 21 EMA. Target 1:2, or (trail=True) ride
    the move until a 5-min close back through the 21 EMA."""
    out: list[Order] = []
    e9 = df5["close"].ewm(span=9, adjust=False).mean()
    e21 = df5["close"].ewm(span=21, adjust=False).mean()
    avg = session_avg(df5)
    c, o = df5["close"], df5["open"]
    bull = (e9 > e21) & (c > avg)
    bear = (e9 < e21) & (c < avg)
    same_day = pd.Series(df5.index.date, index=df5.index)
    fresh_bull = bull & ~bull.shift(1, fill_value=False) & (same_day == same_day.shift(1))
    fresh_bear = bear & ~bear.shift(1, fill_value=False) & (same_day == same_day.shift(1))
    name = ("emavwap_trail" if trail else "emavwap") + ("_confirm" if confirm else "")
    for ts in df5.index[fresh_bull | fresh_bear]:
        bar_close = ts + pd.Timedelta(minutes=5)
        if not (ENTRY_FROM <= bar_close.time() <= LAST_ENTRY):
            continue
        entry = float(c[ts])
        if fresh_bull[ts] and c[ts] > o[ts]:
            side, stop = "CE", min(float(e21[ts]) * 0.9995, entry * (1 - MIN_RISK_PCT))
        elif fresh_bear[ts] and c[ts] < o[ts]:
            side, stop = "PE", max(float(e21[ts]) * 1.0005, entry * (1 + MIN_RISK_PCT))
        else:
            continue
        if confirm:   # wait for the next candle to break this candle's high (CE) / low (PE)
            entry = float(df5.loc[ts, "high"]) if side == "CE" else float(df5.loc[ts, "low"])
        if abs(entry - stop) / entry > MAX_RISK_PCT:
            continue
        tgt = entry + (2 * (entry - stop) if not trail else 50 * (entry - stop))
        out.append(Order(name, symbol, side, bar_close.to_pydatetime(), entry, stop, tgt,
                         (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(), _at(ts.date(), SQUARE_OFF),
                         trail="ema21" if trail else None,
                         note=f"9 EMA {'above' if side == 'CE' else 'below'} 21 EMA and price "
                              f"{'above' if side == 'CE' else 'below'} the session average (VWAP); stop at the 21 EMA",
                         extra={} if confirm else {"market": True}))
    return out


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder's ADX."""
    h, l, c = df["high"], df["low"], df["close"]
    up, dn = h.diff(), -l.diff()
    plus = np.where((up > dn) & (up > 0), up, 0.0)
    minus = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / n, adjust=False).mean()
    pdi = 100 * pd.Series(plus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / atr
    mdi = 100 * pd.Series(minus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


# ---- The user's trend setup: 9/20 EMA + RSI(14) vs its 9 SMA + ADX > 20 -------------------------
def rsi_trend(df5: pd.DataFrame, symbol: str, confirm: bool = False) -> list[Order]:
    """CE when on a 5-min close: 9 EMA > 20 EMA; RSI(14) > its 9 SMA, the SMA rising, RSI between
    50 and 75 (55-75 for Bank Nifty); ADX(14) > 20; with at least one condition newly true on this bar.
    PE mirrors it (RSI 25-50, 25-45 for Bank Nifty). confirm=True: wait for the next candle to break
    the signal candle's high (low for PE). Stop at the 20 EMA (or the signal candle's far end, the
    tighter of the two within bounds); half at 1:2, rest trailed on the 20 EMA."""
    out: list[Order] = []
    c = df5["close"]
    e9, e20 = c.ewm(span=9, adjust=False).mean(), c.ewm(span=20, adjust=False).mean()
    r = rsi(c)
    rs = r.rolling(9).mean()
    a = adx(df5)
    lo_bull = 55 if symbol == "BANKNIFTY" else 50
    hi_bear = 45 if symbol == "BANKNIFTY" else 50
    bull = (e9 > e20) & (r > rs) & (rs > rs.shift()) & (r > lo_bull) & (r < 75) & (a > 20)
    bear = (e9 < e20) & (r < rs) & (rs < rs.shift()) & (r < hi_bear) & (r > 25) & (a > 20)
    same_day = pd.Series(df5.index.date, index=df5.index)
    first = same_day == same_day.shift(1)
    fb = bull & ~bull.shift(1, fill_value=False) & first
    fr = bear & ~bear.shift(1, fill_value=False) & first
    name = "rsi_trend_confirm" if confirm else "rsi_trend"
    for ts in df5.index[fb | fr]:
        bar_close = ts + pd.Timedelta(minutes=5)
        if not (ENTRY_FROM <= bar_close.time() <= LAST_ENTRY):
            continue
        row = df5.loc[ts]
        side = "CE" if fb[ts] else "PE"
        if confirm:
            entry = float(row["high"]) if side == "CE" else float(row["low"])
        else:
            entry = float(row["close"])
        ema_stop = float(e20[ts]) * (0.9995 if side == "CE" else 1.0005)
        candle_stop = float(row["low"]) if side == "CE" else float(row["high"])
        stop = max(ema_stop, candle_stop) if side == "CE" else min(ema_stop, candle_stop)   # the tighter
        if side == "CE":
            stop = min(stop, entry * (1 - MIN_RISK_PCT))
        else:
            stop = max(stop, entry * (1 + MIN_RISK_PCT))
        if abs(entry - stop) / entry > MAX_RISK_PCT:
            continue
        out.append(Order(name, symbol, side, bar_close.to_pydatetime(), entry, stop,
                         entry + 50 * (entry - stop), (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(),
                         _at(ts.date(), SQUARE_OFF), trail="ema20",
                         note=f"9 EMA {'>' if side == 'CE' else '<'} 20 EMA, RSI {float(r[ts]):.0f} "
                              f"{'above' if side == 'CE' else 'below'} its 9 SMA, ADX {float(a[ts]):.0f}",
                         extra={} if confirm else {"market": True}))
    return out


# ---- The user's ORB retest: 15-min opening range, 5-min breakout, retest with an engulfing candle --
def orb_retest(df5: pd.DataFrame, symbol: str) -> list[Order]:
    """Mark the 09:15-09:30 high / low. After a 5-min close outside it, wait (until 13:00) for a
    5-min candle that comes back to the broken level (low within 0.05% of the high for CE) and
    closes back outside as an engulfing candle (body engulfs the previous candle's body, in the
    breakout direction). Enter on that close; stop at the engulfing candle's far end; half at 1:2,
    rest trailed on the 20 EMA. One trade per day."""
    out: list[Order] = []
    for d, g in _days(df5):
        rng = g[g.index.time < time(9, 30)]
        if len(rng) < 3:
            continue
        hi, lo = rng["high"].max(), rng["low"].min()
        broke = None
        prev = None
        for ts, row in g[g.index.time >= time(9, 30)].iterrows():
            bar_close = ts + pd.Timedelta(minutes=5)
            if bar_close.time() > time(13, 0):
                break
            if broke is None:
                broke = "CE" if row["close"] > hi else "PE" if row["close"] < lo else None
                prev = row
                continue
            o, c, h, l = row["open"], row["close"], row["high"], row["low"]
            po, pc = prev["open"], prev["close"]
            engulf_bull = c > o and c >= max(po, pc) and o <= min(po, pc)
            engulf_bear = c < o and c <= min(po, pc) and o >= max(po, pc)
            if broke == "CE" and l <= hi * 1.0005 and c > hi and engulf_bull:
                side, stop = "CE", float(l)
            elif broke == "PE" and h >= lo * 0.9995 and c < lo and engulf_bear:
                side, stop = "PE", float(h)
            else:
                prev = row
                continue
            entry = float(c)
            if side == "CE":
                stop = min(stop, entry * (1 - MIN_RISK_PCT))
            else:
                stop = max(stop, entry * (1 + MIN_RISK_PCT))
            if abs(entry - stop) / entry <= MAX_RISK_PCT:
                out.append(Order("orb_retest", symbol, side, bar_close.to_pydatetime(), entry, stop,
                                 entry + 50 * (entry - stop), (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(),
                                 _at(d, SQUARE_OFF), trail="ema20",
                                 note=f"broke the 09:15-09:30 {'high' if side == 'CE' else 'low'} "
                                      f"({hi if side == 'CE' else lo:,.2f}), retested it, engulfing candle",
                                 extra={"market": True}))
            break
    return out


# ---- Plain 9 / 20 EMA crossover with a confirmation candle (research only: tested, not live) ----------------
def ema_cross(df5: pd.DataFrame, symbol: str, slow: int = 20, confirm: bool = True) -> list[Order]:
    """CE when, on a 5-min close, the 9 EMA crosses above the `slow` EMA on a green candle; with
    confirm=True buy only on a break of that candle's high. Stop just under the slow EMA; no fixed target
    (the simulation books half at +2x the premium stop and trails the rest on the slow EMA). PE mirrors.
    Tested Nov 2026 for calls: 1.98 / 1.44 profit factor but 0.91 on 2025-26 with premiums 5% worse,
    so it is not alerted (its paper test was dropped on 2 Dec 2026)."""
    out: list[Order] = []
    c, o = df5["close"], df5["open"]
    e9 = c.ewm(span=9, adjust=False).mean()
    es = c.ewm(span=slow, adjust=False).mean()
    day = pd.Series(df5.index.date, index=df5.index)
    same = day == day.shift(1)
    up = (e9 > es) & (e9.shift(1) <= es.shift(1)) & same
    dn = (e9 < es) & (e9.shift(1) >= es.shift(1)) & same
    name = f"ema9_{slow}" + ("_confirm" if confirm else "")
    for ts in df5.index[up | dn]:
        bar_close = ts + pd.Timedelta(minutes=5)
        if not (ENTRY_FROM <= bar_close.time() <= LAST_ENTRY):
            continue
        if up[ts] and c[ts] > o[ts]:
            side, stop = "CE", min(float(es[ts]) * 0.9995, float(c[ts]) * (1 - MIN_RISK_PCT))
        elif dn[ts] and c[ts] < o[ts]:
            side, stop = "PE", max(float(es[ts]) * 1.0005, float(c[ts]) * (1 + MIN_RISK_PCT))
        else:
            continue
        entry = (float(df5.loc[ts, "high"]) if side == "CE" else float(df5.loc[ts, "low"])) if confirm \
            else float(c[ts])
        if abs(entry - stop) / entry > MAX_RISK_PCT:
            continue
        out.append(Order(name, symbol, side, bar_close.to_pydatetime(), entry, stop, entry + 50 * (entry - stop),
                         (bar_close + pd.Timedelta(minutes=5)).to_pydatetime(), _at(ts.date(), SQUARE_OFF),
                         trail=f"ema{slow}",
                         note=f"9 EMA crossed {'above' if side == 'CE' else 'below'} the {slow} EMA",
                         extra={} if confirm else {"market": True}))
    return out


def _trailing(fn, name):
    """Same entries as `fn`, but no fixed target: ride until a 5-min close through the 21 EMA."""
    def wrapped(df5, symbol):
        out = []
        for o in fn(df5, symbol):
            o.setup = name
            o.target = o.trigger + 50 * (o.trigger - o.stop)
            o.trail = "ema21"
            o.note += "; trail on the 21 EMA"
            out.append(o)
        return out
    return wrapped


SETUPS = {
    "ema5": ema5, "orb": orb, "pdhl": pdhl, "btst": btst,
    "emavwap": emavwap, "emavwap_trail": lambda df, s: emavwap(df, s, trail=True),
    "emavwap_trail_confirm": lambda df, s: emavwap(df, s, trail=True, confirm=True),
    "orb_trail": _trailing(orb, "orb_trail"), "pdhl_trail": _trailing(pdhl, "pdhl_trail"),
    "ema5_trail": _trailing(ema5, "ema5_trail"),
    "rsi_trend": rsi_trend, "rsi_trend_confirm": lambda df, s: rsi_trend(df, s, confirm=True),
    "orb_retest": orb_retest,
    "ema9_20_confirm": ema_cross,
}


def orders(df5: pd.DataFrame, symbol: str, setups=None) -> list[Order]:
    out = []
    for name in setups or SETUPS:
        out.extend(SETUPS[name](df5, symbol))
    return sorted(out, key=lambda o: o.signal_ts)
