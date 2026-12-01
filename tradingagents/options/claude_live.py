"""Claude live option calls (/optiontrade-live): a market snapshot for Claude to read in market hours,
and a journal of the calls Claude makes from it.

These calls are JUDGMENT, NOT A BACKTESTED RULE: an LLM reading a chart does not answer the same way
twice, so it cannot be backtested. They are kept apart from the tested put rule (live.py), every call
is saved with its premiums, stops and targets are checked minute by minute on the real 1-minute index
bars, and `options claude-review` scores them, so the record decides whether they are worth following.

    ~/.tradingagents/options/claude_calls.json

Snapshot (no network beyond what the watcher already uses, one NSE option-chain request when the
watcher's own minute file is stale): Nifty and Sensex 1- and 5-minute candles, 9/21 EMA, session
average, opening range, previous day's levels, candle patterns, intraday supply/demand zones, India VIX,
the Nifty option chain (OI walls, PCR, change in OI, IV, bid / ask near the money; Sensex premiums are
model estimates: BSE's chain is not available), the contract the noon rule allows, the tested put rule's
state today, and Claude's own open calls.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from tradingagents.options import calendar as cal
from tradingagents.options import live
from tradingagents.options.backtest import choose_expiry, option_price
from tradingagents.options.data import INDICES, VIX_KEY

logger = logging.getLogger(__name__)

SYMBOLS = ("NIFTY", "SENSEX")
NAME = "CLAUDE LIVE CALL"
DISCLAIMER = "Claude's judgment, not a backtested rule. Scored in `options claude-review`."
OPEN, CLOSE = time(9, 15), time(15, 30)
FIRST_ENTRY, LAST_ENTRY, SQUARE_OFF = time(10, 0), time(13, 0), time(15, 15)   # tested: entries before 10:00
# and after 13:00 lost for option buyers (docs/OPTIONS.md)
MAX_CALLS_DAY = 3
ARM_FROM = time(9, 30)       # a setup can be armed from 09:30; its BUY still fires only from 10:00
MAX_CHASE_PCT = 0.25         # cancel instead of buying when the index is this far past the trigger
STOP_PTS = {"NIFTY": 20.0, "SENSEX": 60.0}   # the tested put rule's premium risk (docs/OPTIONS.md)


# ---------------------------------------------------------------- journal
def _path() -> str:
    d = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "claude_calls.json")


def load(path: str | None = None) -> list[dict]:
    p = path or _path()
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def save(calls: list[dict], path: str | None = None) -> None:
    p = path or _path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(calls, fh, indent=1, default=str)
    os.replace(tmp, p)


def contract_name(c: dict) -> str:
    exp = date.fromisoformat(c["expiry"])
    return f"{c['symbol']} {c['strike']:.0f} {c['side']} {exp:%d %b}"


def card(c: dict, action: str = "BUY") -> str:
    if action == "BUY":
        lo, hi = c["entry"], round(c["entry"] * 1.03 + 0.5, 1)
        return (f"{NAME}: BUY {contract_name(c)}\n"
                f"Price {lo:,.1f}-{hi:,.1f} (do not pay more)\n"
                f"Stoploss {c['stop']:,.1f}\n"
                f"Target {c['target']:,.1f} (sell half there, trail the rest; all out by 15:15)\n"
                f"Why: {c['why']}\n"
                f"{DISCLAIMER}")
    pnl = c["exit"] - c["entry"]
    return (f"{NAME}: SELL {contract_name(c)} ({c['reason']})\n"
            f"Exit ~{c['exit']:,.1f} vs entry {c['entry']:,.1f}: {pnl:+,.1f} pts ({pnl / c['entry'] * 100:+.0f}%)\n"
            + (f"Why: {c['exit_why']}\n" if c.get("exit_why") else "") + DISCLAIMER)


def _send(subject: str, body: str, send: bool) -> None:
    if not send:
        return
    try:
        from tradingagents.options import notify
        notify.send(subject, body)
    except Exception as exc:   # an alert channel failing must not lose the journal entry
        logger.warning("claude live alert not sent: %s", exc)


def check_call(calls: list[dict], symbol: str, side: str, strike: float, expiry: date, entry: float,
               stop: float, target: float, now: datetime) -> list[str]:
    """The fixed rules a Claude call must pass. Returns the problems (empty = OK)."""
    bad = []
    if symbol not in SYMBOLS:
        bad.append(f"symbol must be one of {SYMBOLS}")
    if side not in ("CE", "PE"):
        bad.append("side must be CE or PE (buying only)")
    if not (FIRST_ENTRY <= now.time() < LAST_ENTRY) or now.weekday() >= 5:
        bad.append(f"new calls only {FIRST_ENTRY:%H:%M}-{LAST_ENTRY:%H:%M} on trading days")
    if not (0 < stop < entry < target):
        bad.append("needs stop < entry < target (premium points)")
    if symbol in SYMBOLS:
        allowed = choose_expiry(symbol, now, "noon")
        if allowed is not None and expiry != allowed:
            bad.append(f"the noon rule allows the {allowed} expiry now, not {expiry}")
        if cal.is_expiry_day(symbol, now.date()) and expiry == now.date() and side == "CE":
            step = INDICES[symbol]["step"]
            spot = _spot(symbol, now)
            if spot and strike > round(spot / step) * step:
                bad.append("no out-of-the-money calls on expiry day (user rule)")
    today = [c for c in calls if c["date"] == now.date().isoformat()]
    if sum(c["status"] in ("open", "closed") for c in today) >= MAX_CALLS_DAY:
        bad.append(f"already {MAX_CALLS_DAY} Claude calls today")
    if any(c["symbol"] == symbol and c["status"] == "open" for c in today):
        bad.append(f"a Claude call on {symbol} is still open: manage it first")
    return bad


def _spot(symbol: str, now: datetime) -> float | None:
    try:
        one = _bars(INDICES[symbol]["key"], now.date(), None)
        return float(one["close"].iloc[-1]) if len(one) else None
    except Exception:
        return None


def new_call(symbol: str, side: str, strike: float, expiry: date, entry: float, stop: float, target: float,
             why: str, now: datetime | None = None, send: bool = True, path: str | None = None) -> dict:
    """Record a Claude call and alert it. Raises ValueError when it breaks a fixed rule."""
    now = now or datetime.now()
    calls = load(path)
    bad = check_call(calls, symbol, side, strike, expiry, entry, stop, target, now)
    if bad:
        raise ValueError("; ".join(bad))
    c = {"id": f"CL-{now:%Y%m%d-%H%M}-{symbol}", "name": NAME, "date": now.date().isoformat(),
         "ts": now.isoformat(timespec="seconds"), "symbol": symbol, "side": side, "strike": float(strike),
         "expiry": expiry.isoformat(), "entry": float(entry), "stop": float(stop), "target": float(target),
         "why": why, "spot": _spot(symbol, now), "status": "open"}
    calls.append(c)
    save(calls, path)
    _send(f"{NAME}: BUY {contract_name(c)}", card(c), send)
    return c


def close_call(call_id: str, price: float, reason: str = "exit", why: str = "", now: datetime | None = None,
               send: bool = True, path: str | None = None) -> dict:
    now = now or datetime.now()
    calls = load(path)
    for c in calls:
        if c["id"] == call_id and c["status"] == "open":
            c.update(status="closed", exit=float(price), exit_ts=now.isoformat(timespec="seconds"),
                     reason=reason, exit_why=why)
            save(calls, path)
            _send(f"{NAME}: SELL {contract_name(c)}", card(c, "SELL"), send)
            return c
    raise ValueError(f"no open Claude call {call_id}")


# ---------------------------------------------------------------- armed setups: alert the same minute
# Claude reads the chart every 5 minutes, but a setup confirms whenever the index breaks its level. So
# Claude ARMS a setup (the trigger level, the contract, the risk in premium points) and `claude-watch`
# checks the live index print every 15 seconds: the BUY alert goes out the moment the level trades.
def arm(symbol: str, side: str, strike: float, expiry: date, trigger: float, valid_until: time,
        stop_pts: float, target_pts: float, why: str, now: datetime | None = None, send: bool = True,
        path: str | None = None, spot: float | None = None) -> dict:
    now = now or datetime.now()
    calls = load(path)
    early = ARM_FROM <= now.time() < FIRST_ENTRY
    at = datetime.combine(now.date(), FIRST_ENTRY) if early else now   # judge the window at 10:00
    bad = check_call(calls, symbol, side, strike, expiry, 100.0, 100.0 - stop_pts, 100.0 + target_pts, at)
    if not (0 < stop_pts < target_pts):
        bad.append("needs 0 < stop points < target points")
    spot = spot if spot is not None else _spot(symbol, now)
    if spot is not None and ((side == "CE" and spot >= trigger) or (side == "PE" and spot <= trigger)):
        bad.append(f"{symbol} is already through {trigger:,.1f} (now {spot:,.1f}): use claude-call for an entry now")
    if bad:
        raise ValueError("; ".join(bad))
    until = min(valid_until, LAST_ENTRY)
    for c in calls:   # a newer setup on the same index replaces the older one
        if c["symbol"] == symbol and c["status"] == "armed":
            c.update(status="replaced", exit_ts=now.isoformat(timespec="seconds"))
    c = {"id": f"CL-{now:%Y%m%d-%H%M}-{symbol}", "name": NAME, "date": now.date().isoformat(),
         "armed_ts": now.isoformat(timespec="seconds"), "symbol": symbol, "side": side, "strike": float(strike),
         "expiry": expiry.isoformat(), "trigger": float(trigger), "valid_until": until.strftime("%H:%M"),
         "stop_pts": float(stop_pts), "target_pts": float(target_pts), "why": why, "status": "armed"}
    calls.append(c)
    save(calls, path)
    word = "breaks above" if side == "CE" else "breaks below"
    _send(f"{NAME}: GET READY {contract_name(c)}",
          f"{NAME}: GET READY {contract_name(c)}\nBuy only if {symbol} {word} {trigger:,.1f} before {c['valid_until']}.\n"
          f"Risk {stop_pts:,.0f} premium points, target +{target_pts:,.0f} for half.\nWhy: {why}\n"
          "The BUY alert comes the same minute the level breaks.\n" + DISCLAIMER, send)
    return c


def _entry_premium(c: dict, spot: float, now: datetime, vix: float | None) -> tuple[float, str]:
    """The premium to pay at the trigger: NSE's live ask (Nifty), else the model price (Sensex)."""
    exp = date.fromisoformat(c["expiry"])
    if INDICES[c["symbol"]]["exchange"] == "NSE":
        q = live.nse_quote(c["symbol"], exp, c["strike"], c["side"])
        px = (q or {}).get("ask") or (q or {}).get("ltp")
        if px:
            return float(px), "NSE ask"
    v = vix if vix else 15.0
    return round(option_price(c["symbol"], spot, c["strike"], c["side"], now, exp, v), 1), "model (check the broker's price)"


def fire_armed(ticks: dict[str, float], now: datetime | None = None, send: bool = True,
               path: str | None = None) -> list[dict]:
    """Turn armed setups whose trigger traded into open calls (BUY alert); expire the stale ones."""
    now = now or datetime.now()
    calls = load(path)
    out = []
    for c in [c for c in calls if c["status"] == "armed"]:
        if c["date"] != now.date().isoformat() or now.time() >= time.fromisoformat(c["valid_until"]):
            c.update(status="expired", exit_ts=now.isoformat(timespec="seconds"))
            save(calls, path)
            _send(f"{NAME}: CANCELLED {contract_name(c)}",
                  f"{NAME}: CANCELLED {contract_name(c)}\n{c['symbol']} did not break {c['trigger']:,.1f} by "
                  f"{c['valid_until']}: no trade.", send)
            continue
        px = ticks.get(c["symbol"])
        if now.time() < FIRST_ENTRY:
            continue   # armed early: fires only from 10:00
        if px is None or not ((c["side"] == "CE" and px >= c["trigger"]) or (c["side"] == "PE" and px <= c["trigger"])):
            continue
        if abs(px / c["trigger"] - 1) * 100 > MAX_CHASE_PCT:
            c.update(status="expired", exit_ts=now.isoformat(timespec="seconds"), reason="ran too far past the trigger")
            save(calls, path)
            _send(f"{NAME}: CANCELLED {contract_name(c)}",
                  f"{NAME}: CANCELLED {contract_name(c)}\n{c['symbol']} {px:,.1f} is already more than "
                  f"{MAX_CHASE_PCT}% past {c['trigger']:,.1f}: do not chase, no trade.", send)
            continue
        entry, src = _entry_premium(c, px, now, ticks.get("VIX"))
        others = [x for x in calls if x is not c]
        bad = check_call(others, c["symbol"], c["side"], c["strike"], date.fromisoformat(c["expiry"]),
                         entry, entry - c["stop_pts"], entry + c["target_pts"], now)
        if bad or entry - c["stop_pts"] <= 0:
            c.update(status="expired", exit_ts=now.isoformat(timespec="seconds"), reason="; ".join(bad) or "premium below the stop")
            save(calls, path)
            continue
        c.update(status="open", ts=now.isoformat(timespec="seconds"), spot=px, entry=entry,
                 stop=round(entry - c["stop_pts"], 1), target=round(entry + c["target_pts"], 1), entry_source=src)
        save(calls, path)
        _send(f"{NAME}: BUY {contract_name(c)}", card(c) + f"\nTriggered: {c['symbol']} {px:,.1f} through "
              f"{c['trigger']:,.1f} at {now:%H:%M:%S}; premium from {src}.", send)
        out.append(c)
    return out


def _heartbeat_path() -> str:
    return os.path.join(os.path.dirname(_path()), "claude_watch.heartbeat")


def watcher_alive(now: datetime | None = None) -> bool:
    p = _heartbeat_path()
    if not os.path.exists(p):
        return False
    return ((now or datetime.now()) - datetime.fromtimestamp(os.path.getmtime(p))) <= timedelta(seconds=90)


def watch(every_sec: int = 15, send: bool = True) -> None:
    """15-second loop in market hours: fire armed setups, check stops / targets / 15:15 on open calls.
    Separate from the put-rule watcher (`options watch`), which it never touches."""
    import time as _t
    if watcher_alive():
        print("claude-watch is already running.")
        return
    last_exit_check = datetime.min
    while True:
        now = datetime.now()
        with open(_heartbeat_path(), "w") as fh:
            fh.write(now.isoformat())
        if now.weekday() >= 5 or now.time() >= CLOSE:
            try:
                fire_armed({}, now, send)
                auto_exits(send=send)
            except Exception as exc:
                logger.warning("claude-watch close-out failed: %s", exc)
            return
        if now.time() >= OPEN:
            try:
                live.poll_ticks(now)
                ticks = {k: v["close"] for k, v in live._ticks.items()}
                for c in fire_armed(ticks, now, send):
                    print(f"{now:%H:%M:%S} BUY {contract_name(c)} at {c['entry']}", flush=True)
                if now - last_exit_check >= timedelta(seconds=30):
                    for c in auto_exits(send=send, with_ticks=True):
                        print(f"{now:%H:%M:%S} SELL {contract_name(c)} {c['reason']}", flush=True)
                    last_exit_check = now
            except Exception as exc:   # a data hiccup must not end the day's watcher
                logger.warning("claude-watch cycle failed: %s", exc)
        _t.sleep(every_sec)


# ---------------------------------------------------------------- automatic stop / target / time exits
def _bars(key: str, d: date, now: datetime | None) -> pd.DataFrame:
    """1-minute bars of day ``d``; with ``now``, only the minutes completed by then. Today's bars come
    from the intraday feed (the history endpoint has them only from tomorrow)."""
    if d == date.today():
        one = live.today_1m(key, d)
        if now is not None and len(one):
            one = one[one.index + pd.Timedelta(minutes=1) <= now]
        return one
    return live.today_1m(key, d, now)


def _vix1(d: date, now: datetime | None) -> pd.DataFrame:
    try:
        return _bars(VIX_KEY, d, now)
    except Exception:
        return pd.DataFrame()


def settle(c: dict, one: pd.DataFrame, vix1: pd.DataFrame) -> tuple[float, datetime, str] | None:
    """Walk the 1-minute index bars after the call: the premium (model, scaled so it equals the entry
    premium at the call) touching the stop or the target, or 15:15. None while neither has happened."""
    ts = pd.Timestamp(c["ts"])
    expiry = date.fromisoformat(c["expiry"])
    after = one[one.index >= ts.floor("min")]
    if after.empty:
        return None
    spot0 = c.get("spot") or float(after["open"].iloc[0])
    base = live._pricer(c["symbol"], c["side"], c["strike"], expiry, vix1)
    m0 = base(spot0, ts)
    anchor = c["entry"] / m0 if m0 and m0 > 0.5 else 1.0
    price = live._pricer(c["symbol"], c["side"], c["strike"], expiry, vix1, anchor)
    for t, b in after.iterrows():
        when = t + pd.Timedelta(minutes=1)
        if t.time() >= SQUARE_OFF:
            return round(price(float(b["open"]), t), 2), t.to_pydatetime(), "15:15 square-off"
        adverse = float(b["low"]) if c["side"] == "CE" else float(b["high"])
        favour = float(b["high"]) if c["side"] == "CE" else float(b["low"])
        if price(adverse, when) <= c["stop"]:
            return c["stop"], when.to_pydatetime(), "stoploss hit"
        if price(favour, when) >= c["target"]:
            return c["target"], when.to_pydatetime(), "target hit"
    return None


def auto_exits(now: datetime | None = None, send: bool = True, path: str | None = None,
               with_ticks: bool = False) -> list[dict]:
    """Close every open call whose stop, target or 15:15 has been reached (alerting each)."""
    calls = load(path)
    done = []
    for c in [c for c in calls if c["status"] == "open"]:
        d = date.fromisoformat(c["date"])
        try:
            one = _bars(INDICES[c["symbol"]]["key"], d, now if d == (now or datetime.now()).date() else None)
            if with_ticks and d == date.today():
                one = live._with_tick(one, c["symbol"], datetime.now())   # the forming minute, from 15-s prints
        except Exception as exc:
            logger.warning("no bars for %s: %s", c["id"], exc)
            continue
        hit = settle(c, one, _vix1(d, now))
        if hit is None and d < (now or datetime.now()).date() and len(one):
            hit = (c["entry"], one.index[-1].to_pydatetime(), "no data to 15:15")
        if hit:
            px, when, reason = hit
            done.append(close_call(c["id"], px, reason, now=when, send=send, path=path))
    return done


def review(path: str | None = None) -> str:
    calls = load(path)
    closed = [c for c in calls if c["status"] == "closed"]
    out = [f"# {NAME}s - {len(closed)} closed, {sum(c['status'] == 'open' for c in calls)} open", "",
           "| Date | Time | Contract | Entry | Exit | Points | % | Exit reason |", "|---|---|---|---|---|---|---|---|"]
    for c in closed:
        pts = c["exit"] - c["entry"]
        out.append(f"| {c['date']} | {c['ts'][11:16]} | {contract_name(c)} | {c['entry']:,.1f} | {c['exit']:,.1f} | "
                   f"{pts:+,.1f} | {pts / c['entry'] * 100:+.0f}% | {c['reason']} |")
    if closed:
        r = np.array([(c["exit"] - c["entry"]) / c["entry"] for c in closed])
        wins, losses = r[r > 0].sum(), -r[r <= 0].sum()
        pf = wins / losses if losses > 0 else float("inf")
        out += ["", f"Won {int((r > 0).sum())} of {len(r)} ({(r > 0).mean() * 100:.0f}%), average {r.mean() * 100:+.1f}% "
                    f"of premium, profit factor {pf:.2f} (before charges and slippage). Compare: the tested put rule "
                    "2.60 / 4.81 in its backtest."
                + (" Under 20 closed calls: too early to judge." if len(r) < 20 else "")]
    return "\n".join(out)


# ---------------------------------------------------------------- snapshot
def _patterns(f: pd.DataFrame) -> list[str]:
    """Plain names for the last completed candle (and the one before)."""
    if len(f) < 3:
        return []
    o, h, l, c = (f[k].to_numpy() for k in ("open", "high", "low", "close"))
    rng = h - l
    avg = np.nanmean(rng[-21:-1]) if len(rng) > 21 else np.nanmean(rng)
    i, p = len(f) - 1, len(f) - 2
    body, r = abs(c[i] - o[i]), rng[i] or 1e-9
    tags = []
    if c[i] > o[i] and c[p] < o[p] and c[i] >= o[p] and o[i] <= c[p]:
        tags.append("bullish engulfing")
    if c[i] < o[i] and c[p] > o[p] and c[i] <= o[p] and o[i] >= c[p]:
        tags.append("bearish engulfing")
    if h[i] <= h[p] and l[i] >= l[p]:
        tags.append("inside bar")
    lower, upper = min(o[i], c[i]) - l[i], h[i] - max(o[i], c[i])
    if lower >= 2 * body and upper <= body:
        tags.append("hammer (buyers rejected the low)")
    if upper >= 2 * body and lower <= body:
        tags.append("shooting star (sellers rejected the high)")
    if body <= 0.1 * r:
        tags.append("doji")
    if r >= 1.8 * avg:
        tags.append(f"wide-range {'green' if c[i] > o[i] else 'red'} candle ({r / avg:.1f}x the average range)")
    return tags


def _zones(f: pd.DataFrame, upto_sessions: int = 3) -> tuple[list, list]:
    """Fresh intraday supply / demand zones on 5-min candles (base of 1-3 small candles + a range-expansion
    leg-out, left by 2x its height and 0.3%+, not revisited). Returns (demand, supply) as (low, high, formed)."""
    days = sorted(set(f.index.date))[-upto_sessions:]
    f = f[np.isin(f.index.date, days)]
    if len(f) < 25:
        return [], []
    o, h, l, c = (f[k].to_numpy() for k in ("open", "high", "low", "close"))
    pc = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    rng, body = h - l, abs(c - o)
    boring = (rng > 0) & (body <= 0.5 * rng)
    demand, supply = [], []
    n = len(f)
    for t in range(15, n):
        if not (rng[t] > 0 and body[t] >= 0.6 * rng[t] and rng[t] >= 1.5 * atr[t - 1]):
            continue
        k = 0
        while k < 3 and boring[t - 1 - k]:
            k += 1
        if not k or f.index[t - k].date() != f.index[t].date():
            continue
        b0 = t - k
        up = c[t] > o[t] and c[t] > h[b0:t].max()
        dn = c[t] < o[t] and c[t] < l[b0:t].min()
        if not (up or dn):
            continue
        if up:
            prox, dist = max(o[b0:t].max(), c[b0:t].max()), min(l[b0:t + 1].min(), l[t])
            later_hi, later_lo = h[t + 1:], l[t + 1:]
            if not len(later_hi) or later_hi.max() - prox < max(2 * (prox - dist), 0.003 * prox):
                continue
            if (later_lo <= prox).any():
                continue  # revisited: used up
            demand.append((round(dist, 1), round(prox, 1), f.index[t]))
        else:
            prox, dist = min(o[b0:t].min(), c[b0:t].min()), max(h[b0:t + 1].max(), h[t])
            later_hi, later_lo = h[t + 1:], l[t + 1:]
            if not len(later_lo) or prox - later_lo.min() < max(2 * (dist - prox), 0.003 * prox):
                continue
            if (later_hi >= prox).any():
                continue
            supply.append((round(prox, 1), round(dist, 1), f.index[t]))
    return demand, supply


def _chain(now: datetime, live_mode: bool = True) -> pd.DataFrame:
    """Latest Nifty option chain rows (the watcher's minute file when fresh, else one NSE request;
    a replay uses the file's last snapshot at or before ``now``)."""
    from tradingagents.options import flow
    path = flow._csv(now.date())
    if os.path.exists(path):
        try:
            df = pd.read_csv(path)
            ts = pd.to_datetime(df["ts"])
            df = df[ts <= pd.Timestamp(now)]
            if len(df):
                last = pd.Timestamp(df["ts"].iloc[-1])
                if now - last.to_pydatetime() <= timedelta(minutes=3):
                    return df[df["ts"] == df["ts"].iloc[-1]].copy()
        except Exception:
            pass
    if not live_mode:
        return pd.DataFrame()
    try:
        s = flow._session()
        exps = flow._expiries(s, now.date())
        rows = flow.snapshot(s, now, exps)
        return pd.DataFrame(rows, columns=flow.FIELDS)
    except Exception as exc:
        logger.warning("option chain failed: %s", exc)
        return pd.DataFrame()


def _chain_text(ch: pd.DataFrame, expiry: date | None) -> list[str]:
    if ch.empty:
        return ["Option chain: not available right now (NSE did not answer)."]
    ch = ch.copy()
    ch["expiry"] = ch["expiry"].astype(str)
    use = expiry.isoformat() if expiry is not None and expiry.isoformat() in set(ch["expiry"]) else ch["expiry"].iloc[0]
    x = ch[ch["expiry"] == use]
    spot = float(x["underlying"].iloc[0])
    step = INDICES["NIFTY"]["step"]
    atm = round(spot / step) * step
    ce, pe = x[x.side == "CE"].set_index("strike"), x[x.side == "PE"].set_index("strike")
    pcr = pe["oi"].sum() / max(ce["oi"].sum(), 1)
    out = [f"Option chain NIFTY {use} (NSE, {str(x['ts'].iloc[0])[11:16]}), spot {spot:,.1f}, ATM {atm:,.0f}:",
           f"- PCR (put OI / call OI, +-15 strikes) {pcr:.2f}",
           f"- Biggest call OI (resistance) {ce['oi'].idxmax():,.0f}; biggest put OI (support) {pe['oi'].idxmax():,.0f}",
           "- Most call OI added today: " + ", ".join(f"{k:,.0f} ({v:+,.0f})" for k, v in ce["chg_oi"].nlargest(3).items()),
           "- Most put OI added today: " + ", ".join(f"{k:,.0f} ({v:+,.0f})" for k, v in pe["chg_oi"].nlargest(3).items()),
           "", "| Strike | CE ltp | CE bid/ask | CE IV | PE ltp | PE bid/ask | PE IV |", "|---|---|---|---|---|---|---|"]
    for k in [atm + i * step for i in range(-2, 3)]:
        if k in ce.index and k in pe.index:
            a, b = ce.loc[k], pe.loc[k]
            out.append(f"| {k:,.0f}{' (ATM)' if k == atm else ''} | {a.ltp} | {a.bid}/{a.ask} | {a.iv} | "
                       f"{b.ltp} | {b.bid}/{b.ask} | {b.iv} |")
    return out


def _index_block(symbol: str, now: datetime, live_mode: bool) -> tuple[list[str], float | None]:
    d = now.date()
    key = INDICES[symbol]["key"]
    one = _bars(key, d, None if live_mode else now)
    if one.empty:
        return [f"## {symbol}: no bars yet"], None
    hist = live.history_5m(symbol, d)
    five_today = live.to_5m(one, None if live_mode else now)
    five = pd.concat([hist, five_today]) if len(hist) else five_today
    c = five["close"]
    e9, e21 = c.ewm(span=9, adjust=False).mean(), c.ewm(span=21, adjust=False).mean()
    tp = (five_today["high"] + five_today["low"] + five_today["close"]) / 3
    savg = float(tp.expanding().mean().iloc[-1]) if len(tp) else float("nan")
    last = float(one["close"].iloc[-1])
    prev = hist[hist.index.date == hist.index[-1].date()] if len(hist) else hist
    orng = one[one.index.time < time(9, 30)]
    crosses = int((np.sign(e9 - e21)[five.index.date == d].diff().fillna(0) != 0).sum())
    out = [f"## {symbol} {last:,.2f} at {one.index[-1]:%H:%M} (1-min close)"]
    if len(prev):
        pc = float(prev["close"].iloc[-1])
        out.append(f"- Day: open {one['open'].iloc[0]:,.1f}, high {one['high'].max():,.1f}, low {one['low'].min():,.1f}; "
                   f"{(last / pc - 1) * 100:+.2f}% vs prev close {pc:,.1f} (prev high {prev['high'].max():,.1f}, "
                   f"low {prev['low'].min():,.1f})")
    if len(orng) and now.time() >= time(9, 30):
        out.append(f"- Opening range 09:15-09:30: {orng['low'].min():,.1f} - {orng['high'].max():,.1f}")
    if len(five_today):
        out.append(f"- 5-min trend: 9 EMA {e9.iloc[-1]:,.1f} {'above' if e9.iloc[-1] > e21.iloc[-1] else 'below'} "
                   f"21 EMA {e21.iloc[-1]:,.1f}; price {'above' if last > savg else 'below'} the session average "
                   f"{savg:,.1f}; 9/21 crossed {crosses}x today ({'choppy' if crosses >= 3 else 'clean'})")
        tail = five_today.tail(6)
        out.append("- Last 5-min candles (time O H L C): " + "; ".join(
            f"{t:%H:%M} {r.open:,.0f} {r.high:,.0f} {r.low:,.0f} {r.close:,.0f}" for t, r in tail.iterrows()))
        pats = _patterns(five_today)
        if pats:
            out.append("- Last 5-min candle: " + ", ".join(pats))
    t1 = one.tail(5)
    out.append("- Last 1-min closes: " + ", ".join(f"{t:%H:%M} {v:,.1f}" for t, v in t1["close"].items()))
    dem, sup = _zones(five)
    below = [z for z in dem if z[1] < last]
    above = [z for z in sup if z[0] > last]
    if below:
        z = max(below, key=lambda z: z[1])
        out.append(f"- Nearest fresh demand zone below: {z[0]:,.1f}-{z[1]:,.1f} (formed {z[2]:%d %b %H:%M})")
    if above:
        z = min(above, key=lambda z: z[0])
        out.append(f"- Nearest fresh supply zone above: {z[0]:,.1f}-{z[1]:,.1f} (formed {z[2]:%d %b %H:%M})")
    exp = choose_expiry(symbol, now, "noon")
    if exp is not None:
        step = INDICES[symbol]["step"]
        atm = round(last / step) * step
        out.append(f"- Contract the noon rule allows now: {exp:%d %b} expiry"
                   + (" (EXPIRY DAY)" if cal.is_expiry_day(symbol, d) and exp == d else "")
                   + f"; ATM {atm:,.0f}")
    return out, last


def snapshot(now: datetime | None = None) -> str:
    live_mode = now is None
    now = now or datetime.now()
    if now.weekday() >= 5 or not (OPEN <= now.time() < CLOSE):
        auto_exits(None if live_mode else now)
        return f"MARKET CLOSED ({now:%a %d %b %H:%M} IST). Live window 09:15-15:30 on trading days."
    exits = auto_exits(None if live_mode else now)
    out = [f"# Live snapshot {now:%d %b %Y %H:%M} IST", ""]
    vix = _vix1(now.date(), None if live_mode else now)
    if len(vix):
        v, vo = float(vix["close"].iloc[-1]), float(vix["open"].iloc[0])
        out.append(f"India VIX {v:.2f} ({'up' if v > vo else 'down'} from its 09:15 open {vo:.2f}: "
                   f"{'IV expanding (good for buyers, puts above all)' if v > vo else 'IV falling (premiums lose value; calls especially)'})")
    spots = {}
    for s in SYMBOLS:
        try:
            block, spots[s] = _index_block(s, now, live_mode)
        except Exception as exc:
            block = [f"## {s}: data error ({type(exc).__name__}: {exc})"]
        out += [""] + block
    out += [""] + _chain_text(_chain(now, live_mode), choose_expiry("NIFTY", now, "noon"))
    out += ["", "Sensex premiums: BSE's option chain is not available here; use the broker's price "
                "(model estimate for the ATM strike: "
            + _sensex_model(spots.get("SENSEX"), now) + ")"]
    st = live._state(now.date())
    tested = st.get("sent") or []
    out += ["", "Tested put rule today (alerted separately by the watcher): "
            + (", ".join(tested[-4:]) if tested else "no alert yet (or the watcher is not running)")]
    calls = load()
    today = [c for c in calls if c["date"] == now.date().isoformat()]
    out += ["", f"{NAME}s today: {sum(c['status'] in ('open', 'closed') for c in today)} of {MAX_CALLS_DAY}"
            + ("" if FIRST_ENTRY <= now.time() < LAST_ENTRY else f" (no new calls now: entries {FIRST_ENTRY:%H:%M}-{LAST_ENTRY:%H:%M})")]
    alive = watcher_alive(now) if live_mode else True
    out.append(f"claude-watch (same-minute alerts): {'running' if alive else 'NOT RUNNING - start it'}")
    for c in today:
        if c["status"] == "armed":
            out.append(f"- ARMED {c['id']}: {contract_name(c)} if {c['symbol']} "
                       f"{'>=' if c['side'] == 'CE' else '<='} {c['trigger']:,.1f} until {c['valid_until']}")
        elif c["status"] in ("expired", "replaced"):
            continue
        elif c["status"] == "open":
            out.append(f"- OPEN {c['id']}: {contract_name(c)} bought {c['entry']:,.1f}, stop {c['stop']:,.1f}, "
                       f"target {c['target']:,.1f} (called {c['ts'][11:16]})")
        else:
            out.append(f"- closed {c['id']}: {contract_name(c)} {c['entry']:,.1f} -> {c['exit']:,.1f} ({c['reason']})")
    for c in exits:
        out.append(f"- JUST CLOSED automatically: {c['id']} {c['reason']} (Telegram sent)")
    return "\n".join(out)


def _sensex_model(spot: float | None, now: datetime) -> str:
    if not spot:
        return "n/a"
    exp = choose_expiry("SENSEX", now, "noon")
    vix = _vix1(now.date(), now)
    v = float(vix["close"].iloc[-1]) if len(vix) else 15.0
    atm = round(spot / 100) * 100
    try:
        ce = option_price("SENSEX", spot, atm, "CE", now, exp, v)
        pe = option_price("SENSEX", spot, atm, "PE", now, exp, v)
        return f"{atm:,.0f} CE ~{ce:,.0f}, PE ~{pe:,.0f}"
    except Exception:
        return "n/a"
