"""Backtest of index option BUYING on the setups in strategies.py.

For every order: fill on the index (stop-entry at the trigger, or next bar's open for market
orders), buy the option (ATM or one strike ITM, expiry per the user rule: never the expiring contract after 12:00 on expiry day),
price it every 5 minutes with Black-Scholes using India VIX x the fitted IV ratio and the real time
left to the 15:30 expiry bell (theta), and sell on the index stop, the index target, or the time exit.

Conservative choices: a bar that touches both stop and target counts as the stop; gaps through a
level fill at the open; slippage on both sides; full charges (brokerage, STT, exchange, GST, stamp,
SEBI). Results are per trade as a % of the premium paid (no capital or quantity).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from tradingagents.options import calendar as cal
from tradingagents.options import pricing
from tradingagents.options.data import INDICES, index_bars, vix_bars
from tradingagents.options.strategies import MAX_PER_DAY, Order, orders

LOT = {"NIFTY": 65, "BANKNIFTY": 30, "SENSEX": 20}
SLIP = 0.0075          # 0.75% of premium on each side (spread + market-order impact)
MIN_SLIP_PTS = 0.5
BROKERAGE = 20.0       # per order


def charges(symbol: str, buy_val: float, sell_val: float, on: date) -> float:
    stt = (0.001 if on >= date(2024, 10, 1) else 0.000625) * sell_val
    exch_rate = 0.000325 if INDICES[symbol]["exchange"] == "BSE" else (
        0.0003503 if on >= date(2024, 10, 1) else 0.000495)
    exch = exch_rate * (buy_val + sell_val)
    sebi = 1e-6 * (buy_val + sell_val)
    stamp = 0.00003 * buy_val
    gst = 0.18 * (2 * BROKERAGE + exch + sebi)
    return 2 * BROKERAGE + stt + exch + sebi + stamp + gst


@dataclass
class Variant:
    strike: str = "ATM"      # "ATM" or "ITM1"
    expiry: str = "noon"     # "noon": on expiry day, that day's contract before 12:00, the next one after
                             # "next": never the expiring contract; "same": always the nearest
    vix_min: float = 0.0     # skip signals when India VIX is below this
    vix_rising: bool = False # only when VIX is above its 5-day average
    vix_up_today: bool = False  # only when VIX at entry is above the day's VIX open (IV expanding)
    trail_all: bool = False  # the trail also closes the first half if it fires before the 1:2 target
    half_r: float = 0.0      # >0: book half at this many R, trail the rest (trailing setups only)
    window: tuple = ()       # (time_from, time_to) for entries
    max_dte: float = 99.0    # skip contracts further than this many days from expiry
    prem_stop: float = 0.0   # >0: stop when the PREMIUM falls this many points (checked every bar, theta included)
    prem_target: float = 0.0 # premium points for the first half's target (0 = 2 x prem_stop)
    scalp: bool = False      # True: the whole position exits at the premium target (no trailing half)
    max_trades: int = 0      # >0: overrides MAX_PER_DAY (per setup per index)
    chop_max: int = 0        # >0: skip a signal when this many signals of the setup already fired today
                             # (from 09:30, inside or outside the window): a flip-flopping, choppy day


def pick_strike(symbol: str, spot: float, side: str, how: str) -> float:
    step = INDICES[symbol]["step"]
    atm = round(spot / step) * step
    if how == "ITM1":
        return atm - step if side == "CE" else atm + step
    if how == "OTM1":
        return atm + step if side == "CE" else atm - step
    return atm


def option_price(symbol: str, spot: float, strike: float, side: str, when: datetime, expiry: date,
                 vix: float) -> float:
    exp_dt = cal.expiry_dt(expiry)
    t = pricing.years_to_expiry(when, exp_dt)
    dte = t * 365.0
    iv = pricing.model_iv(symbol, vix, dte)
    return pricing.bs(spot, strike, t, iv, side)


def _fill(o: Order, bars: pd.DataFrame):
    """(fill_ts, fill_spot) or None. bars: index bars from the order's signal time on."""
    window = bars[(bars.index >= o.signal_ts) & (bars.index < o.expires)]
    if o.extra.get("market"):
        if len(window) == 0:
            return None
        ts = window.index[0]
        return ts, float(window.iloc[0]["open"])
    for ts, b in window.iterrows():
        if o.side == "CE" and b["high"] >= o.trigger:
            return ts, max(o.trigger, float(b["open"]))
        if o.side == "PE" and b["low"] <= o.trigger:
            return ts, min(o.trigger, float(b["open"]))
    return None


EXPIRY_CUTOFF = time(12, 0)


def choose_expiry(symbol: str, when: datetime, rule: str = "noon", overnight: bool = False) -> date | None:
    """The contract to buy. The user's rule: never the expiring contract after 12:00 on expiry day."""
    d = when.date()
    if overnight or rule == "next":
        return cal.next_expiry(symbol, d, 1)
    if rule == "noon" and cal.is_expiry_day(symbol, d) and when.time() >= EXPIRY_CUTOFF:
        return cal.next_expiry(symbol, d, 1)
    return cal.next_expiry(symbol, d, 0)


def _exit(o: Order, bars: pd.DataFrame, fill_ts, ema21: pd.Series | None = None) -> tuple:
    """(exit_ts, exit_spot, reason)."""
    after = bars[(bars.index >= fill_ts)]
    trail_hit = False
    for ts, b in after.iterrows():
        if trail_hit:
            return ts, float(b["open"]), "trail"
        if ts >= o.exit_by:
            return ts, float(b["open"]), "time"
        if o.overnight and ts.date() == fill_ts.date():
            continue                      # btst: no exits on the entry day (bought at the close)
        lo, hi, op = float(b["low"]), float(b["high"]), float(b["open"])
        if o.side == "CE":
            if lo <= o.stop:
                return ts, min(o.stop, op), "stop"
            if hi >= o.target:
                return ts, max(o.target, op), "target"
        else:
            if hi >= o.stop:
                return ts, max(o.stop, op), "stop"
            if lo <= o.target:
                return ts, min(o.target, op), "target"
        if o.trail and ema21 is not None:
            e = float(ema21.get(ts, np.nan))
            cl = float(b["close"])
            trail_hit = (cl < e) if o.side == "CE" else (cl > e)
    last = after.index[-1]
    return last, float(after.iloc[-1]["close"]), "data end"


def _exit_premium(o: Order, bars: pd.DataFrame, fill_ts, trail: pd.Series | None, price, p_in: float,
                  stop_pts: float, tgt_pts: float, half: bool) -> tuple:
    """Exit managed on the OPTION premium (stop / target in premium points), priced every bar at the bar's
    worst and best index print (theta and IV included), plus the index stop and the 21-EMA trail.
    Returns (exit_ts, avg exit premium, reason)."""
    stop_p, tgt_p = p_in - stop_pts, p_in + tgt_pts
    legs = {"A": None} if half == "scalp" else {"A": None, "B": None} if half else {"B": None}
    pend_trail = False
    last_ts = fill_ts
    for ts, b in bars[bars.index >= fill_ts].iterrows():
        last_ts = ts
        mid = ts + pd.Timedelta(minutes=2.5)
        p_open = price(float(b["open"]), ts)
        open_legs = [k for k, v in legs.items() if v is None]
        if not open_legs:
            break
        if pend_trail and legs.get("B") is None:
            legs["B"] = (p_open, "trail")
            pend_trail = False
            if all(v is not None for v in legs.values()):
                break
        if ts >= o.exit_by:
            for k in legs:
                if legs[k] is None:
                    legs[k] = (p_open, "time")
            break
        adv = float(b["high"]) if o.side == "PE" else float(b["low"])
        fav = float(b["low"]) if o.side == "PE" else float(b["high"])
        p_adv, p_fav = price(adv, mid), price(fav, mid)
        idx_stop_hit = adv >= o.stop if o.side == "PE" else adv <= o.stop
        if p_adv <= stop_p or idx_stop_hit:
            px = min(stop_p, p_open) if p_adv <= stop_p else min(price(o.stop, mid), p_open)
            for k in legs:
                if legs[k] is None:
                    legs[k] = (px, "stop")
            break
        if "A" in legs and legs["A"] is None and p_fav >= tgt_p:
            legs["A"] = (max(tgt_p, p_open), "target")
        if trail is not None and legs.get("B") is None:
            e = float(trail.get(ts, np.nan))
            cl = float(b["close"])
            pend_trail = (cl > e) if o.side == "PE" else (cl < e)
    for k in legs:
        if legs[k] is None:
            legs[k] = (price(float(bars.iloc[-1]["close"]), last_ts), "data end")
    vals = list(legs.values())
    return last_ts, sum(v[0] for v in vals) / len(vals), "+".join(v[1] for v in vals)


def simulate(symbol: str, df5: pd.DataFrame, vix: pd.DataFrame, ords: list[Order], v: Variant) -> pd.DataFrame:
    vix_open = vix["open"].reindex(df5.index).ffill()
    vix5d = vix["close"].groupby(vix.index.date).last().rolling(5).mean()
    trails = {"ema21": df5["close"].ewm(span=21, adjust=False).mean(),
              "ema20": df5["close"].ewm(span=20, adjust=False).mean()}
    vix_day_open = vix["open"].groupby(vix.index.date).first()
    rows = []
    busy_until: dict[str, datetime] = {}
    per_day: dict[tuple, int] = {}
    pending_latest: dict[tuple, datetime] = {}
    # a newer unfilled alert of the same setup/side replaces the older one (Power of Stocks rule)
    for o in ords:
        pending_latest[(o.setup, o.side, o.signal_ts.date())] = o.signal_ts
    by_day = {d: g for d, g in df5.groupby(df5.index.date)}
    days = sorted(by_day)
    day_pos = {d: i for i, d in enumerate(days)}
    seen_today: dict[tuple, int] = {}
    for o in ords:
        d = o.signal_ts.date()
        if d not in by_day:
            continue
        k_seen = (o.setup, d)
        earlier = seen_today.get(k_seen, 0)
        seen_today[k_seen] = earlier + 1
        if v.chop_max and earlier >= v.chop_max:
            continue
        key = (o.setup, d)
        if per_day.get(key, 0) >= (v.max_trades or MAX_PER_DAY):
            continue
        if busy_until.get(o.setup) and o.signal_ts < busy_until[o.setup]:
            continue
        span = by_day[d]
        if o.overnight:
            i = day_pos[d]
            if i + 1 >= len(days):
                continue
            span = pd.concat([span, by_day[days[i + 1]]])
        f = _fill(o, span)
        if not f:
            continue
        fill_ts, fill_spot = f
        vx = float(vix_open.get(fill_ts, np.nan))
        if np.isnan(vx):
            continue
        if v.vix_min and vx < v.vix_min:
            continue
        if v.window and not (v.window[0] <= fill_ts.time() < v.window[1]):
            continue
        if v.vix_up_today:
            day_open_vix = vix_day_open.get(d)
            if day_open_vix is None or vx <= day_open_vix:
                continue
        if v.vix_rising:
            prev = vix5d[vix5d.index < d]
            if len(prev) and vx <= prev.iloc[-1]:
                continue
        # stop already through at the fill price (gap): skip, as a trader would
        if (o.side == "CE" and fill_spot <= o.stop) or (o.side == "PE" and fill_spot >= o.stop):
            continue
        when_in = fill_ts.to_pydatetime() if hasattr(fill_ts, "to_pydatetime") else fill_ts
        exp = choose_expiry(symbol, when_in, v.expiry, o.overnight)
        if exp is None or (exp - d).days > 36:   # no listed contract that close (before the history starts)
            continue
        if (cal.expiry_dt(exp) - when_in).total_seconds() / 86400 > v.max_dte:
            continue
        strike = pick_strike(symbol, fill_spot, o.side, v.strike)
        x_ts, x_spot, reason = _exit(o, span, fill_ts, trails.get(o.trail))
        when_out = x_ts.to_pydatetime() if hasattr(x_ts, "to_pydatetime") else x_ts
        vx_out = float(vix_open.get(x_ts, vx))
        p_in = option_price(symbol, fill_spot, strike, o.side, when_in, exp, vx)
        p_out = option_price(symbol, x_spot, strike, o.side, when_out, exp, vx_out)
        if v.half_r and o.trail:          # half booked at half_r x risk on the index, half trailed
            import copy
            oa = copy.copy(o)
            oa.trail = None if not getattr(v, 'trail_all', False) else o.trail
            oa.target = fill_spot + v.half_r * (fill_spot - o.stop)
            a_ts, a_spot, a_reason = _exit(oa, span, fill_ts, trails.get(oa.trail))
            a_when = a_ts.to_pydatetime() if hasattr(a_ts, "to_pydatetime") else a_ts
            p_a = option_price(symbol, a_spot, strike, o.side, a_when, exp, float(vix_open.get(a_ts, vx)))
            p_out = 0.5 * (p_out + p_a)
            reason = f"{a_reason}+{reason}"
        if v.prem_stop:
            def _price(spot, when, _s=strike, _e=exp):
                w = when.to_pydatetime() if hasattr(when, "to_pydatetime") else when
                return option_price(symbol, spot, _s, o.side, w, _e, float(vix_open.get(pd.Timestamp(when).floor("5min"), vx)))
            tgt = v.prem_target or 2 * v.prem_stop
            x_ts, p_out, reason = _exit_premium(o, span, fill_ts, trails.get(o.trail) if o.trail else None, _price,
                                                p_in, v.prem_stop, tgt, "scalp" if v.scalp else bool(v.half_r))
            when_out = x_ts.to_pydatetime() if hasattr(x_ts, "to_pydatetime") else x_ts
        p_stop = option_price(symbol, o.stop, strike, o.side, when_in, exp, vx)
        buy = p_in + max(p_in * SLIP, MIN_SLIP_PTS)
        sell = max(p_out - max(p_out * SLIP, MIN_SLIP_PTS), 0.05)
        lot = LOT[symbol]
        ch = charges(symbol, buy * lot, sell * lot, d)
        pnl = (sell - buy) * lot - ch
        risk = max((buy - p_stop) * lot, 1.0)
        rows.append({
            "symbol": symbol, "setup": o.setup, "side": o.side, "date": d, "fill_ts": fill_ts, "exit_ts": x_ts,
            "reason": reason, "spot_in": fill_spot, "spot_out": x_spot, "stop": o.stop, "target": o.target,
            "strike": strike, "expiry": exp, "dte": (cal.expiry_dt(exp) - when_in).total_seconds() / 86400,
            "vix": vx, "prem_in": buy, "prem_out": sell, "charges": ch,
            "ret": pnl / (buy * lot), "r": pnl / risk, "win": pnl > 0,
        })
        per_day[key] = per_day.get(key, 0) + 1
        busy_until[o.setup] = when_out
    return pd.DataFrame(rows)


def run(symbols=None, setups=None, v: Variant | None = None, start: date | None = None,
        end: date | None = None) -> pd.DataFrame:
    v = v or Variant()
    vix = vix_bars(end=end)
    out = []
    for s in symbols or list(INDICES):
        df5 = index_bars(s, end=end)
        if start:
            df5 = df5[df5.index.date >= start - timedelta(days=10)]
        ords = orders(df5, s, setups)
        if start:
            ords = [o for o in ords if o.signal_ts.date() >= start]
        out.append(simulate(s, df5, vix, ords, v))
    out = [x for x in out if len(x)]
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def summary(tr: pd.DataFrame, by=("symbol", "setup")) -> pd.DataFrame:
    if tr.empty:
        return pd.DataFrame()

    def agg(g):
        wins, losses = g[g["ret"] > 0]["ret"], g[g["ret"] <= 0]["ret"]
        eq = g.sort_values("fill_ts")["r"].cumsum()
        dd = (eq - eq.cummax()).min()
        return pd.Series({
            "trades": len(g), "win%": 100 * g["win"].mean(), "avg ret%": 100 * g["ret"].mean(),
            "avg win%": 100 * wins.mean() if len(wins) else 0, "avg loss%": 100 * losses.mean() if len(losses) else 0,
            "exp R": g["r"].mean(), "PF": wins.sum() / -losses.sum() if losses.sum() < 0 else np.inf,
            "maxDD R": dd, "per yr": len(g) / max((g["date"].max() - g["date"].min()).days / 365.25, 0.25),
        })
    return tr.groupby(list(by)).apply(agg, include_groups=False).round(2)
