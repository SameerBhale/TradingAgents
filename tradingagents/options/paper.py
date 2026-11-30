"""Silent PAPER test of the CALL candidates (no alerts, never shown as a trade to take).

Calls did not pass the backtest as live rules (docs/OPTIONS.md). The two closest candidates are tracked here,
day by day from 2026-12-01, each judged on its own:

  A  "9/20 cross": 9 EMA crosses above the 20 EMA on a green 5-min candle, the next candle breaks its high ->
     CALL 1 strike OTM; fill 10:00-13:00; India VIX above its 09:15 open; contract within 7 days (no
     expiring contract after 12:00). Backtest PF 1.98 / 1.44, but 0.91 on 2025-26 with premiums 5% worse.
  B  "Expiry-day 9/20 cross": the same signal, but only the contract EXPIRING TODAY, filled 09:30-12:00 (the
     user's noon rule), no VIX filter. On expiry day an option has almost no vega, so the falling IV that sinks
     calls in rallies barely matters. Backtest PF 1.40 / 1.26, with premiums 5% worse 1.24 / 1.10 (72 trades,
     ~25% winners: long losing runs). Found after ~300 call variants, so treated as a candidate, not a rule.

Both: the index's first crossover of the day only; stop 20 premium points Nifty / 60 Sensex or the index back
under the 20 EMA; half at +2x the stop, rest trailed on the 20 EMA; out by 15:15.

  * during market hours (`capture`, called by the watcher): the live NSE ask when the trigger breaks, next to
    the model price, to measure the real cost of entry (Nifty only: BSE blocks Sensex quotes);
  * after the close (`settle`): the day's trades simulated exactly as in the backtest; with send=True the
    day's result goes to Telegram / Gmail, and each candidate's verdict at 20 closed trades (then every 10).

    ~/.tradingagents/options/paper_calls.json   {id: record}

A candidate may go live only if, after 20 closed paper trades, its profit factor is at least 1.3 AND live
entry prices average no more than 3% above the model.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from datetime import date, datetime, time, timedelta

import pandas as pd

from tradingagents.options import backtest as bt
from tradingagents.options import calendar as cal
from tradingagents.options.data import INDICES, VIX_KEY, bars
from tradingagents.options.strategies import ema_cross

logger = logging.getLogger(__name__)

START = date(2026, 12, 1)
SYMBOLS = ("NIFTY", "SENSEX")
SIDE = "CE"
STOP_PTS = {"NIFTY": 20.0, "SENSEX": 60.0}
CANDIDATES = {
    "A": {"name": "9/20 cross (10:00-13:00, VIX up, up to 7 days to expiry)",
          "rule": bt.Variant(strike="OTM1", expiry="noon", window=(time(10, 0), time(13, 0)), max_dte=7,
                             chop_max=1, max_trades=1, half_r=2, vix_up_today=True),
          "backtest": (1.98, 1.44), "stress": (1.25, 0.91)},
    "B": {"name": "Expiry-day 9/20 cross (expiring contract, 09:30-12:00)",
          "rule": bt.Variant(strike="OTM1", expiry="noon", window=(time(9, 30), time(12, 0)), max_dte=1.0,
                             chop_max=1, max_trades=1, half_r=2, vix_up_today=False),
          "backtest": (1.40, 1.26), "stress": (1.24, 1.10)},
}
MIN_FOR_REVIEW = 20
PASS_PF = 1.3
PASS_ENTRY_GAP = 3.0      # % live ask above the model, on average
_last_capture: datetime | None = None


def rule_for(symbol: str, cand: str = "A") -> bt.Variant:
    v = copy.copy(CANDIDATES[cand]["rule"])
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


def _rows(db: dict, cand: str | None = None) -> list[dict]:
    rows = [r for k, r in db.items() if not k.startswith("_")]
    return [r for r in rows if cand is None or r.get("cand", "A") == cand]


def _signal(five: pd.DataFrame, sym: str, d: date):
    """The index's first crossover order of day d (chop rule), if it is a call."""
    ords = [o for o in ema_cross(five, sym) if o.signal_ts.date() == d]
    return ords[0] if ords and ords[0].side == SIDE else None


# ---------------------------------------------------------------- live: entry price check
def capture(d: date, now: datetime | None = None) -> None:
    """Called every watcher cycle. When a candidate's trigger is broken (and its filters pass), record the
    live NSE ask once. Never sends anything."""
    from tradingagents.options import live
    global _last_capture
    now = now or datetime.now()
    if d < START or not (time(9, 30) <= now.time() < time(13, 10)):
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
        hit = one[(one.index >= o.signal_ts) & (one.index < o.expires) & (one["high"] >= o.trigger)]
        if hit.empty:
            continue
        f_ts = hit.index[0]
        vnow, vopen = live._vix_at(vix1, f_ts)
        for c, spec in CANDIDATES.items():
            rule = spec["rule"]
            k = f"{c}:{d}-{sym}-{o.signal_ts:%H%M}"
            if k in db and db[k].get("live_ask") is not None:
                continue
            if not (rule.window[0] <= f_ts.floor("5min").time() < rule.window[1]):
                continue
            if rule.vix_up_today and not vnow > vopen:
                continue
            exp = bt.choose_expiry(sym, f_ts.to_pydatetime(), rule.expiry)
            if exp is None or (cal.expiry_dt(exp) - f_ts).total_seconds() / 86400 > rule.max_dte:
                continue
            f_spot = max(o.trigger, float(hit.iloc[0]["open"]))
            strike = bt.pick_strike(sym, f_spot, SIDE, rule.strike)
            model = live._pricer(sym, SIDE, strike, exp, vix1)(f_spot, f_ts)
            q = live.nse_quote(sym, exp, strike, SIDE)
            ask = (q.get("ask") or q.get("ltp")) if q else None
            r = db.setdefault(k, {"id": k, "cand": c, "date": str(d), "symbol": sym})
            r.update({"contract": f"{sym} {strike:,.0f} {SIDE}", "expiry": str(exp), "fill_ts": str(f_ts),
                      "model_entry": round(model, 2), "live_ask": float(ask) if ask else None,
                      "live_seen": now.isoformat(timespec="seconds")})
            save(db)


# ---------------------------------------------------------------- after the close: outcome
def simulate_day(d: date, cand: str = "A") -> pd.DataFrame:
    """One candidate's trades on day d exactly as the backtest scores them (one at a time, max 3 a day)."""
    vix = bars(VIX_KEY, d - timedelta(days=30), d)
    parts = []
    for sym in SYMBOLS:
        df5 = bars(INDICES[sym]["key"], d - timedelta(days=30), d)[["open", "high", "low", "close"]]
        if df5.empty or df5.index[-1].date() != d:
            continue
        ords = [o for o in ema_cross(df5, sym) if o.signal_ts.date() == d]
        tr = bt.simulate(sym, df5, vix, ords, rule_for(sym, cand))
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
    trades of a candidate, its verdict."""
    today = today or date.today()
    now = datetime.now()
    db = load()
    done_days = set(db.get("_settled", []))
    n = 0
    new_days: dict[str, list] = {}
    d = START
    while d <= today:
        if d.weekday() < 5 and str(d) not in done_days and not (d == today and now.time() < time(15, 31)):
            for c in CANDIDATES:
                tr = simulate_day(d, c)
                for _, r in tr.iterrows():
                    sig = pd.Timestamp(r["fill_ts"])
                    k = next((x for x in db if x.startswith(f"{c}:{d}-{r['symbol']}-")
                              and db[x].get("fill_ts") and pd.Timestamp(db[x]["fill_ts"]).floor("5min") ==
                              sig.floor("5min")), f"{c}:{d}-{r['symbol']}-{sig:%H%M}")
                    rec = db.setdefault(k, {"id": k, "cand": c, "date": str(d), "symbol": r["symbol"]})
                    rec.update({"contract": f"{r['symbol']} {r['strike']:,.0f} {SIDE}", "expiry": str(r["expiry"]),
                                "entry": round(float(r["prem_in"]), 2), "exit": round(float(r["prem_out"]), 2),
                                "sl": round(max(float(r["prem_in"]) - STOP_PTS[r["symbol"]], 0.05), 2),
                                "target": round(float(r["prem_in"]) + 2 * STOP_PTS[r["symbol"]], 2),
                                "time": f"{sig:%H:%M}", "how": r["reason"], "ret%": round(100 * float(r["ret"]), 1),
                                "win": bool(r["win"]), "closed": True})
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
                    logger.warning("paper daily update failed: %s", exc)
        for c in CANDIDATES:
            try:
                _milestone(db, c)
            except Exception as exc:
                logger.warning("paper milestone failed: %s", exc)
    return n


def _stats(rows: list[dict]) -> tuple[int, int, float]:
    closed = [r for r in rows if r.get("closed")]
    wins = [r["ret%"] for r in closed if r["win"]]
    losses = [r["ret%"] for r in closed if not r["win"]]
    pf = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else float("inf")
    return len(closed), len(wins), pf


def _pf_txt(pf: float) -> str:
    return "n/a (no loss yet)" if pf == float("inf") else f"{pf:.2f}"


def daily_text(db: dict, ds: str, keys: list) -> str:
    """The day's paper call results in plain words, with each candidate's running total."""
    d = date.fromisoformat(ds)
    lines = [f"CALL PAPER TEST, {d:%a %d %b} (practice only: these setups have not passed yet, do not trade them)"]
    for c, spec in CANDIDATES.items():
        lines.append("")
        lines.append(f"**{c}. {spec['name']}**")
        mine = [k for k in keys if db[k].get("cand", "A") == c]
        if not mine:
            lines.append("No setup today.")
        for k in mine:
            r = db[k]
            lines.append(f"{r['contract']} (expiry {date.fromisoformat(r['expiry']):%d %b}), bought at {r.get('time', '')}: "
                         f"entry {r['entry']:.2f} | stoploss {r['sl']:.2f} | target {r['target']:.2f}+ (half), rest trailed")
            lines.append(f"Result: exit avg {r['exit']:.2f} ({r['how']}) = {r['ret%']:+.1f}% after costs")
            if r.get("live_ask"):
                lines.append(f"Real NSE price at the trigger: {r['live_ask']:.2f} (model {r['model_entry']:.2f})")
        n, w, pf = _stats(_rows(db, c))
        if n:
            lines.append(f"So far: {n} paper trades, {w} won, profit factor {_pf_txt(pf)}. Verdict at {MIN_FOR_REVIEW}.")
    return "\n".join(lines)


def _daily_update(db: dict, ds: str, keys: list) -> None:
    sent = set(db.get("_daily_sent", []))
    if ds in sent:
        return
    from tradingagents.options.notify import send as notify
    title = f"{len(keys)} trade(s)" if keys else "no setup"
    notify(f"[Option] Call paper test {date.fromisoformat(ds):%d %b}: {title}", daily_text(db, ds, keys))
    sent.add(ds)
    db["_daily_sent"] = sorted(sent)[-60:]
    save(db)


def _milestone(db: dict, cand: str, send: bool = True) -> str | None:
    """Telegram / Gmail a candidate's verdict once 20 of its paper trades have closed, then every 10 more."""
    closed = sum(1 for r in _rows(db, cand) if r.get("closed"))
    if closed < MIN_FOR_REVIEW:
        return None
    mark = MIN_FOR_REVIEW + 10 * ((closed - MIN_FOR_REVIEW) // 10)
    notified = db.get("_notified") if isinstance(db.get("_notified"), dict) else {}
    if notified.get(cand, 0) >= mark:
        return None
    text = review_text(db, cand)
    if send:
        from tradingagents.options.notify import send as notify
        notify(f"[Option] Call paper test {cand}: {closed} trades closed", text)
    notified[cand] = mark
    db["_notified"] = notified
    save(db)
    return text


def review() -> str:
    settle()
    return review_text(load())


def review_text(db: dict, only: str | None = None) -> str:
    out = [f"PAPER test of the CALL candidates (not alerted). Started {START:%d %b %Y}."]
    for c, spec in CANDIDATES.items():
        if only and c != only:
            continue
        rows = sorted(_rows(db, c), key=lambda r: r["id"])
        out += ["", f"**{c}. {spec['name']}**  (backtest PF {spec['backtest'][0]} / {spec['backtest'][1]}; "
                    f"premiums 5% worse {spec['stress'][0]} / {spec['stress'][1]})"]
        if not rows:
            out.append("No paper trades yet.")
            continue
        out += ["| Id | Contract | Entry (model) | Live ask | Exit | How | Result |", "|---|---|---|---|---|---|---|"]
        for r in rows:
            res = f"{r['ret%']:+.1f}%" if r.get("closed") else "open / not scored"
            out.append(f"| {r['id']} | {r.get('contract', '')} | {r.get('entry', r.get('model_entry', '-'))} | "
                       f"{r.get('live_ask') or '-'} | {r.get('exit', '-')} | {r.get('how', '-')} | {res} |")
        n, w, pf = _stats(rows)
        if n:
            gaps = [100 * (r["live_ask"] / r["model_entry"] - 1) for r in rows
                    if r.get("live_ask") and r.get("model_entry")]
            gap_txt = f"{sum(gaps) / len(gaps):+.1f}% ({len(gaps)} quotes)" if gaps else "no live quotes yet"
            out.append(f"Closed: {n} | win {100 * w / n:.0f}% | profit factor {_pf_txt(pf)} | live ask vs model: {gap_txt}")
            if n < MIN_FOR_REVIEW:
                out.append(f"Too early to judge ({n} of {MIN_FOR_REVIEW}). Stays off.")
            else:
                ok = pf >= PASS_PF and (not gaps or sum(gaps) / len(gaps) <= PASS_ENTRY_GAP)
                out.append("PASSES the paper test: can be considered for live alerts." if ok else
                           f"FAILS the paper test (needs PF >= {PASS_PF} and live ask <= +{PASS_ENTRY_GAP:.0f}% vs "
                           f"model): stays off.")
    return "\n".join(out)
