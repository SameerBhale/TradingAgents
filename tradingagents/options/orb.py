"""Expiry-day opening-range breakout (ORB): the second live option rule (docs/OPTIONS.md).

THE RULE (only on the index's own weekly EXPIRY DAY; 1-minute index prints):
  1. Range  : the high and low of 09:15-09:45 (the first 30 minutes).
  2. Entry  : the first FRESH break of either side between 10:00 and 13:00 (the minute before was still inside
              the range): break above -> buy the CALL, break below -> buy the PUT. ATM strike (a call is never
              out of the money on the expiring contract). Noon rule: the expiring contract before 12:00, the
              next expiry after 12:00. A minute breaking both sides = no trade that day.
  3. Stop   : the other side of the range (index level).
  4. Target : 2x the risk in index points (entry +/- 2 x (entry - stop)); else everything out at 15:15.
  5. One trade per index per expiry day. Runs separately from the put rule (both can be open).

Backtest (1-min, Jan 2022 - Nov 2026, Nifty + Sensex, Black-Scholes premiums on India VIX, 0.75% slippage a
side, all charges): profit factor 1.92 / 1.91 / 1.87 / 1.51 / 1.75 by year 2022-26 (premiums 5% worse:
1.59 / 1.36 for 2022-24 / 2025-26), ~41% winners, ~85 trades a year. It was found by splitting a wider ORB
test by day type, so the live record must confirm it.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pandas as pd

from tradingagents.options import calendar as cal
from tradingagents.options.backtest import choose_expiry
from tradingagents.options.data import INDICES, VIX_KEY

RULE = "ORB"
OR_END = time(9, 45)
WINDOW = (time(10, 0), time(13, 0))
TARGET_R = 2.0
SQUARE_OFF = time(15, 15)
MIN_RISK_PCT = 0.0002
BACKTEST = {"PF by year": "1.92 / 1.91 / 1.87 / 1.51 / 1.75 (2022-26)", "win%": 41}


def strike_for(symbol: str, spot: float, side: str, expiry: date, d: date) -> float:
    step = INDICES[symbol]["step"]
    k = round(spot / step) * step
    if side == "CE" and expiry == d and cal.is_expiry_day(symbol, d) and k > spot:
        k -= step   # never an out-of-the-money call on the expiring contract (user rule)
    return k


def evaluate(d: date, now: datetime | None = None, live_quote: bool = True) -> list:
    """The ORB trade of day d on each index whose expiry day it is, from the bars up to `now` (None = live)."""
    from tradingagents.options import live

    is_live = now is None and d == date.today()
    clock = now or datetime.now()
    out = []
    vix1 = None
    for sym in live.SYMBOLS:
        if not cal.is_expiry_day(sym, d):
            continue
        one = live.today_1m(INDICES[sym]["key"], d, now)
        if is_live:
            one = live._with_tick(one, sym, clock)
        if one.empty:
            continue
        rng = one[one.index.time < OR_END]
        if len(rng) < 24 or one.index[-1].time() < OR_END:   # range not complete yet
            continue
        if vix1 is None:
            vix1 = live.today_1m(VIX_KEY, d, now)
            if is_live:
                vix1 = live._with_tick(vix1, "VIX", clock)
        H, L = float(rng["high"].max()), float(rng["low"].min())
        t = live.Trade(sym, "CE/PE", "ARMED", datetime.combine(d, OR_END), round(H, 2), round(L, 2), rule=RULE,
                       note=f"range {L:,.2f} - {H:,.2f}")
        t.events.append(("armed", datetime.combine(d, OR_END), "range set"))
        w = one[(one.index.time >= WINDOW[0]) & (one.index.time < WINDOW[1])]
        fill = None
        for ts, b in w.iterrows():
            i = one.index.get_loc(ts)
            if i == 0:
                continue
            prev = float(one["close"].iloc[i - 1])
            up = b["high"] >= H and prev < H
            dn = b["low"] <= L and prev > L
            if up and dn:
                break      # both sides in one minute: no trade
            if up or dn:
                fill = (ts, "CE" if up else "PE", max(float(b["open"]), H) if up else min(float(b["open"]), L))
                break
        latest = one.index[-1] + pd.Timedelta(minutes=1)
        if fill is None:
            if latest.time() >= WINDOW[1] or (len(w) and w.index[-1].time() >= time(12, 59)):
                t.state = "CANCELLED"
                t.events.append(("cancel", datetime.combine(d, WINDOW[1]),
                                 f"{sym} did not break its 09:15-09:45 range ({L:,.2f} - {H:,.2f}) by 13:00: no trade"))
            out.append(t)
            continue
        f_ts, side, px = fill
        stop = L if side == "CE" else H
        risk = px - stop if side == "CE" else stop - px
        if risk <= MIN_RISK_PCT * px:
            continue
        target = px + TARGET_R * risk if side == "CE" else px - TARGET_R * risk
        exp = choose_expiry(sym, f_ts.to_pydatetime(), "noon")
        if exp is None:
            continue
        t.side, t.state, t.fill_ts, t.fill_spot, t.expiry = side, "ACTIVE", f_ts.to_pydatetime(), round(px, 2), exp
        t.trigger, t.idx_stop, t.idx_target = round(H if side == "CE" else L, 2), round(stop, 2), round(target, 2)
        t.strike = strike_for(sym, px, side, exp, d)
        model = live._pricer(sym, side, t.strike, exp, vix1)
        m_in = model(px, f_ts)
        q = live.nse_quote(sym, exp, t.strike, side) if (live_quote and is_live) else None
        live_px = (q.get("ask") or q.get("ltp")) if q else None
        entry = float(live_px) if live_px else m_in
        t.quote, t.source = (q or {}), ("NSE option chain" if live_px else "model estimate")
        anchor = entry / m_in if m_in > 0 else 1.0
        price = live._pricer(sym, side, t.strike, exp, vix1, anchor)
        t.entry = live._round(entry)
        t.sl = live._round(max(price(stop, f_ts), 0.05))          # premium if the index reaches the stop now
        t.target = live._round(price(target, f_ts))               # premium if the index reaches the target now
        t.vix = live._vix_at(vix1, f_ts) if vix1 is not None and len(vix1) else ()
        t.events.append(("entry", f_ts, "entry"))
        _manage(t, one, price, stop, target)
        out.append(t)
    return out


def _manage(t, one: pd.DataFrame, price, stop: float, target: float) -> None:
    """Minute by minute after the fill, as backtested: index stop (checked from the fill minute), index target
    (from the next minute; a minute touching both counts as the stop), 15:15."""
    after = one[one.index >= pd.Timestamp(t.fill_ts)]
    for n, (ts, b) in enumerate(after.iterrows()):
        end = ts + pd.Timedelta(minutes=1)
        if ts.time() >= SQUARE_OFF:
            px = price(float(b["open"]), ts)
            t.exits.append({"leg": "A", "premium": round(px, 2), "reason": "15:15", "ts": ts})
            t.events.append(("squareoff", ts, f"15:15: sell everything (about {px:.1f})"))
            t.state = "CLOSED"
            return
        hit_stop = b["low"] <= stop if t.side == "CE" else b["high"] >= stop
        hit_tgt = n > 0 and (b["high"] >= target if t.side == "CE" else b["low"] <= target)
        if hit_stop:
            px = price(stop, end)
            t.exits.append({"leg": "A", "premium": round(max(px, 0.05), 2), "reason": "stop", "ts": ts})
            t.events.append(("stop", ts, f"STOP: {t.symbol} back to {stop:,.2f} (other side of the range): sell "
                                         f"everything (about {px:.1f})"))
            t.state = "CLOSED"
            return
        if hit_tgt:
            px = price(target, end)
            t.exits.append({"leg": "A", "premium": round(px, 2), "reason": "target", "ts": ts})
            t.events.append(("target", ts, f"TARGET: {t.symbol} reached {target:,.2f}: sell everything "
                                           f"(about {px:.1f})"))
            t.state = "CLOSED"
            return


def card(t) -> str:
    from tradingagents.options import live

    lo, hi = t.note.replace("range ", "").split(" - ") if t.note else ("?", "?")
    if t.state in ("ARMED", "CANCELLED"):
        lines = [f"**GET READY (expiry-day ORB): {t.symbol}**",
                 f"Today is {t.symbol}'s weekly expiry. 09:15-09:45 range: **{lo} - {hi}**.",
                 f"Between 10:00 and 13:00: a break ABOVE {hi} -> buy the ATM CALL; a break BELOW {lo} -> buy the "
                 "ATM PUT. You will get a BUY alert with the exact contract the minute it breaks.",
                 "Stoploss = the other side of the range; target = 2x the risk; everything out by 15:15."]
        for k, ts, txt in t.events:
            if k == "cancel":
                lines.append(f"- {pd.Timestamp(ts):%H:%M} {txt}")
        return "\n".join(lines)
    word = "above" if t.side == "CE" else "below"
    back = "falls back to" if t.side == "CE" else "rises back to"
    reach = "rises to" if t.side == "CE" else "falls to"
    exp_txt = f"{t.expiry:%d %b}" + (" (expires TODAY)" if t.expiry == t.fill_ts.date() else "")
    hi_px = live._round(t.entry + max(2.0, 0.03 * t.entry))
    lines = [f"**BUY: {live.contract(t)}**  (expiry {exp_txt}, ATM)  [expiry-day ORB]",
             f"Price: **{t.entry:.2f} - {hi_px:.2f}**  (do not pay more than {hi_px:.2f})",
             f"Stoploss: exit if {t.symbol} {back} **{t.idx_stop:,.2f}** (premium about {t.sl:.2f} now)",
             f"Target: exit if {t.symbol} {reach} **{t.idx_target:,.2f}** (premium about {t.target:.2f}+)",
             f"Why: expiry day; {t.symbol} broke {word} its 09:15-09:45 range ({lo} - {hi}) at "
             f"{t.fill_ts:%H:%M}.",
             "Tips: the stop and target are INDEX levels (set an alert on the index, or a premium stop near "
             f"{t.sl:.2f}). Expiry-day premiums move fast: take the target when it comes. Everything out by 15:15."
             + (" Sensex price is an estimate: use your broker's price." if t.symbol == "SENSEX" else "")]
    if t.source:
        lines.append(f"(Price source: {t.source}. Expiry-day ORB: backtest PF {BACKTEST['PF by year']}, ~41% winners;"
                     " losing runs are normal.)")
    for k, ts, txt in t.events:
        if k in ("stop", "target", "squareoff"):
            lines.append(f"- {pd.Timestamp(ts):%H:%M} {txt}")
    return "\n".join(lines)
