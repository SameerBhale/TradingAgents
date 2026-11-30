"""Silent PAPER test of the best CALL candidate (no alerts, never shown as a trade).

Candidate (docs/OPTIONS.md, Nov 2026 re-test): 9 EMA crosses above the 20 EMA on a green 5-min candle,
the next candle breaks its high -> CALL one strike OTM; fill 10:00-13:00; India VIX above its 09:15 open;
the index's first crossover of the day only; stop 20 premium points Nifty / 60 Sensex or the index back
under the 20 EMA; half at +2x the stop, rest trailed on the 20 EMA; out by 15:15. Same expiry rule as
the puts (no expiring contract after 12:00).
Backtest profit factor 1.98 (2022-24) / 1.44 (2025-26), but 0.91 on 2025-26 with premiums 5% worse,
so it is NOT alerted. This module records what it would have done, day by day from 2026-12-01:

  * during market hours (`capture`, called by the watcher): the live NSE ask of the call at the moment
    the index breaks the trigger, next to the model price, to measure the real cost of entry;
  * after the close (`settle`): the day's trades simulated exactly as in the backtest.

    ~/.tradingagents/options/paper_calls.json   {id: record}

It is judged after 20 closed trades: it may go live only if the paper profit factor is at least 1.3
AND live entry prices are not more than ~3% above the model on average.
"""

from __future__ import annotations

import copy
import json
import os
from datetime import date, datetime, time, timedelta

import pandas as pd

from tradingagents.options import backtest as bt
from tradingagents.options import calendar as cal
from tradingagents.options.data import INDICES, VIX_KEY, bars
from tradingagents.options.strategies import ema_cross

START = date(2026, 12, 1)
SYMBOLS = ("NIFTY", "SENSEX")
SIDE = "CE"
STOP_PTS = {"NIFTY": 20.0, "SENSEX": 60.0}
RULE = bt.Variant(strike="OTM1", expiry="noon", window=(time(10, 0), time(13, 0)), max_dte=7, chop_max=1,
                  max_trades=1, half_r=2, vix_up_today=True)
BACKTEST = {"PF": (1.98, 1.44), "PF_stress5": (1.25, 0.91), "win%": (38, 38)}
MIN_FOR_REVIEW = 20
PASS_PF = 1.3
PASS_ENTRY_GAP = 3.0      # % live ask above the model, on average
_last_capture: datetime | None = None


def rule_for(symbol: str) -> bt.Variant:
    v = copy.copy(RULE)
    v.prem_stop = STOP_PTS[symbol]
    v.prem_target = 2 * STOP_PTS[symbol]
    return v


def _path() -> str:
    p = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(p, exist_ok=True)
    return os.path.join(p, "paper_calls.json")


def load() -> dict:
    p = _path()
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def save(db: dict) -> None:
    tmp = _path() + ".tmp"
    json.dump(db, open(tmp, "w", encoding="utf-8"), indent=1, default=str)
    os.replace(tmp, _path())


def _signal(five: pd.DataFrame, sym: str, d: date):
    """The index's first crossover order of day d (chop rule), if it is a call."""
    ords = [o for o in ema_cross(five, sym) if o.signal_ts.date() == d]
    return ords[0] if ords and ords[0].side == SIDE else None


# ---------------------------------------------------------------- live: entry price check
def capture(d: date, now: datetime | None = None) -> None:
    """Called every watcher cycle. When the paper call's trigger is broken (and the filters pass), record
    the live NSE ask once. Never sends anything."""
    from tradingagents.options import live
    global _last_capture
    now = now or datetime.now()
    if d < START or not (time(10, 0) <= now.time() < time(13, 10)):
        return
    minute = now.replace(second=0, microsecond=0)
    if _last_capture == minute:            # once a minute is enough (the watcher runs every 15 s)
        return
    _last_capture = minute
    db = load()
    vix1 = live.today_1m(VIX_KEY, d)
    for sym in SYMBOLS:
        one = live.today_1m(INDICES[sym]["key"], d)
        if one.empty or vix1.empty:
            continue
        done = one[one.index + pd.Timedelta(minutes=1) <= pd.Timestamp(now)]
        five = pd.concat([live.history_5m(sym, d), live.to_5m(done)])
        five = five[~five.index.duplicated(keep="last")]
        o = _signal(five, sym, d)
        if o is None:
            continue
        k = f"{d}-{sym}-{o.signal_ts:%H%M}"
        if k in db and db[k].get("live_ask") is not None:
            continue
        hit = one[(one.index >= o.signal_ts) & (one.index < o.expires) & (one["high"] >= o.trigger)]
        if hit.empty:
            continue
        f_ts = hit.index[0]
        vnow, vopen = live._vix_at(vix1, f_ts)
        if not (RULE.window[0] <= f_ts.floor("5min").time() < RULE.window[1]) or not vnow > vopen:
            continue
        exp = bt.choose_expiry(sym, f_ts.to_pydatetime(), RULE.expiry)
        if exp is None or (cal.expiry_dt(exp) - f_ts).total_seconds() / 86400 > RULE.max_dte:
            continue
        f_spot = max(o.trigger, float(hit.iloc[0]["open"]))
        strike = bt.pick_strike(sym, f_spot, SIDE, RULE.strike)
        model = live._pricer(sym, SIDE, strike, exp, vix1)(f_spot, f_ts)
        q = live.nse_quote(sym, exp, strike, SIDE)
        ask = (q.get("ask") or q.get("ltp")) if q else None
        r = db.setdefault(k, {"id": k, "date": str(d), "symbol": sym})
        r.update({"contract": f"{sym} {strike:,.0f} {SIDE}", "expiry": str(exp), "fill_ts": str(f_ts),
                  "model_entry": round(model, 2), "live_ask": float(ask) if ask else None,
                  "live_seen": now.isoformat(timespec="seconds")})
        save(db)


# ---------------------------------------------------------------- after the close: outcome
def simulate_day(d: date) -> pd.DataFrame:
    """The day's paper trades exactly as the backtest scores them (one at a time, max 3 a day)."""
    vix = bars(VIX_KEY, d - timedelta(days=30), d)
    parts = []
    for sym in SYMBOLS:
        df5 = bars(INDICES[sym]["key"], d - timedelta(days=30), d)[["open", "high", "low", "close"]]
        if df5.empty or df5.index[-1].date() != d:
            continue
        ords = [o for o in ema_cross(df5, sym) if o.signal_ts.date() == d]
        tr = bt.simulate(sym, df5, vix, ords, rule_for(sym))
        if len(tr):
            parts.append(tr[tr["side"] == SIDE])
    if not parts:
        return pd.DataFrame()
    tr = pd.concat(parts, ignore_index=True)
    tr["so"] = tr["symbol"].map({s: i for i, s in enumerate(SYMBOLS)})
    keep, busy = [], None
    for i, r in tr.sort_values(["fill_ts", "dte", "so"]).iterrows():
        if len(keep) >= 3 or (busy is not None and r["fill_ts"] < busy):
            continue
        keep.append(i)
        busy = r["exit_ts"]
    return tr.loc[keep]


def settle(today: date | None = None, send: bool = False) -> int:
    """Score every closed session from START that has not been scored yet. Returns trades added.
    send=True (the watcher after the close): Telegram the day's paper result and, at 20 / 30 / ... closed
    trades, the verdict."""
    today = today or date.today()
    now = datetime.now()
    db = load()
    done_days = set(db.get("_settled", []))
    n = 0
    new_days: dict[str, list] = {}
    d = START
    while d <= today:
        if d.weekday() < 5 and str(d) not in done_days and not (d == today and now.time() < time(15, 31)):
            tr = simulate_day(d)
            for _, r in tr.iterrows():
                sig = pd.Timestamp(r["fill_ts"])
                k = next((x for x in db if x.startswith(f"{d}-{r['symbol']}-")
                          and db[x].get("fill_ts") and pd.Timestamp(db[x]["fill_ts"]).floor("5min") ==
                          sig.floor("5min")), f"{d}-{r['symbol']}-{sig:%H%M}")
                rec = db.setdefault(k, {"id": k, "date": str(d), "symbol": r["symbol"]})
                rec.update({"contract": f"{r['symbol']} {r['strike']:,.0f} {SIDE}", "expiry": str(r["expiry"]),
                            "entry": round(float(r["prem_in"]), 2), "exit": round(float(r["prem_out"]), 2),
                            "sl": round(max(float(r["prem_in"]) - STOP_PTS[r["symbol"]], 0.05), 2),
                            "target": round(float(r["prem_in"]) + 2 * STOP_PTS[r["symbol"]], 2),
                            "time": f"{sig:%H:%M}",
                            "how": r["reason"], "ret%": round(100 * float(r["ret"]), 1), "win": bool(r["win"]),
                            "closed": True})
                n += 1
                new_days.setdefault(str(d), []).append(k)
            if len(bars(INDICES["NIFTY"]["key"], d, d)):     # a trading day with data: never score it twice
                done_days.add(str(d))
                new_days.setdefault(str(d), [])
        d += timedelta(days=1)
    db["_settled"] = sorted(done_days)
    save(db)
    if send:
        for ds in sorted(new_days):
            if (today - date.fromisoformat(ds)).days <= 3:      # no flood of old days after a long PC-off spell
                try:
                    _daily_update(db, ds, new_days[ds])
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).warning("paper daily update failed: %s", exc)
        _milestone(db)
    return n


def daily_text(db: dict, ds: str, keys: list) -> str:
    """The day's paper call result in plain words, with the running total."""
    d = date.fromisoformat(ds)
    lines = [f"CALL PAPER TEST, {d:%a %d %b} (practice only: this setup has not passed yet, do not trade it)"]
    if not keys:
        lines.append("No call setup today.")
    for k in keys:
        r = db[k]
        lines.append(f"{r['contract']} (expiry {date.fromisoformat(r['expiry']):%d %b}), bought at {r.get('time', '')}: "
                     f"entry {r['entry']:.2f} | stoploss {r['sl']:.2f} | target {r['target']:.2f}+ (half), rest trailed")
        lines.append(f"Result: exit avg {r['exit']:.2f} ({r['how']}) = {r['ret%']:+.1f}% after costs")
        if r.get("live_ask"):
            lines.append(f"Real NSE price at the trigger: {r['live_ask']:.2f} (model {r['model_entry']:.2f})")
    closed = [r for x, r in db.items() if not x.startswith("_") and r.get("closed")]
    if closed:
        wins = [r["ret%"] for r in closed if r["win"]]
        losses = [r["ret%"] for r in closed if not r["win"]]
        pf = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else float("inf")
        lines.append(f"So far: {len(closed)} paper trades, {len(wins)} won, profit factor "
                     f"{'n/a (no loss yet)' if pf == float('inf') else f'{pf:.2f}'}. Verdict at {MIN_FOR_REVIEW} trades.")
    return "\n".join(lines)


def _daily_update(db: dict, ds: str, keys: list) -> None:
    sent = set(db.get("_daily_sent", []))
    if ds in sent:
        return
    from tradingagents.options.notify import send as notify
    title = "trade" if keys else "no setup"
    notify(f"[Option] Call paper test {date.fromisoformat(ds):%d %b}: {title}", daily_text(db, ds, keys))
    sent.add(ds)
    db["_daily_sent"] = sorted(sent)[-60:]
    save(db)


def _milestone(db: dict, send: bool = True) -> str | None:
    """Telegram / Gmail the verdict once 20 paper trades have closed, then every 10 more."""
    closed = sum(1 for k, r in db.items() if not k.startswith("_") and r.get("closed"))
    if closed < MIN_FOR_REVIEW:
        return None
    mark = MIN_FOR_REVIEW + 10 * ((closed - MIN_FOR_REVIEW) // 10)
    if db.get("_notified", 0) >= mark:
        return None
    text = review_text(db)
    if send:
        from tradingagents.options.notify import send as notify
        notify(f"[Option] Call paper test: {closed} trades closed", text)
    db["_notified"] = mark
    save(db)
    return text


def review() -> str:
    settle()
    return review_text(load())


def review_text(db: dict) -> str:
    rows = sorted((r for k, r in db.items() if not k.startswith("_")), key=lambda r: r["id"])
    head = (f"PAPER test of the CALL candidate (9/20 EMA cross + confirm, OTM, VIX up, 10-13). Not alerted. "
            f"Started {START:%d %b %Y}.")
    if not rows:
        return head + "\nNo paper trades yet."
    lines = [head, "", "| Id | Contract | Entry (model) | Live ask | Exit | How | Result |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        res = f"{r['ret%']:+.1f}%" if r.get("closed") else "open / not scored"
        lines.append(f"| {r['id']} | {r.get('contract', '')} | {r.get('entry', r.get('model_entry', '-'))} | "
                     f"{r.get('live_ask') or '-'} | {r.get('exit', '-')} | {r.get('how', '-')} | {res} |")
    closed = [r for r in rows if r.get("closed")]
    if closed:
        wins = [r["ret%"] for r in closed if r["win"]]
        losses = [r["ret%"] for r in closed if not r["win"]]
        pf = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else float("inf")
        gaps = [100 * (r["live_ask"] / r["model_entry"] - 1) for r in rows
                if r.get("live_ask") and r.get("model_entry")]
        gap_txt = f"{sum(gaps) / len(gaps):+.1f}% ({len(gaps)} quotes)" if gaps else "no live quotes yet"
        lines += ["", f"Closed: {len(closed)} | win {100 * len(wins) / len(closed):.0f}% | profit factor {pf:.2f} "
                      f"(backtest {BACKTEST['PF'][0]} / {BACKTEST['PF'][1]}) | live ask vs model: {gap_txt}"]
        if len(closed) < MIN_FOR_REVIEW:
            lines.append(f"Too early to judge ({len(closed)} of {MIN_FOR_REVIEW}). Calls stay off.")
        else:
            ok = pf >= PASS_PF and (not gaps or sum(gaps) / len(gaps) <= PASS_ENTRY_GAP)
            lines.append("PASSES the paper test: can be considered for live alerts." if ok else
                         f"FAILS the paper test (needs PF >= {PASS_PF} and live ask <= +{PASS_ENTRY_GAP:.0f}% "
                         f"vs model): calls stay off.")
    return "\n".join(lines)
