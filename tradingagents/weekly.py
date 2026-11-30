"""Saturday summary on Telegram / Gmail, in three short messages:

  1. Trade plan for next week: only what can still be entered. Swing = BEST / BETTER / GOOD from the latest
     list plus earlier calls still within 3% of their entry (above the stop, below the target); value =
     GOOD / OK in or near the buy zone; core = the next month-end review. Each line has entry, stop, target.
  2. Results: per swing / value / core, the top 3 winners and top 3 losers of the last ~2 months, and the record.
  3. Options: the week's put trades and live record, the call paper test, the data collected.

Numbers come from the same code as `setups`, `calls review`, `options review` and `options paper`.
`tradingagents weekly --dry-run` prints instead of sending.
"""

from __future__ import annotations

import glob
import json
import os
from datetime import date, timedelta

import pandas as pd

NEAR_PCT = 3.0          # within 3% of the called entry: still enterable at about the called price
SWING_GRADES = ("BEST", "BETTER", "GOOD")
VALUE_GRADES = ("BEST", "BETTER", "GOOD", "OK")
LOOKBACK_DAYS = 45      # results and still-open calls from the last ~2 months
MAX_SWING, MAX_VALUE = 5, 3


def _week(today: date) -> tuple[date, date]:
    start = today - timedelta(days=today.weekday())          # Monday (on Sat / Sun: the week just ended)
    return start, start + timedelta(days=4)


def grade_of(r: dict) -> str:
    """BEST / BETTER / GOOD / OK / AVOID for a logged call (older rows: the verdict's first word)."""
    if r.get("tier"):
        return r["tier"]
    head = (r.get("verdict") or "").split(":")[0].split(",")[0].split(" ")[0].strip().upper()
    if head in ("BEST", "BETTER", "GOOD", "OK", "AVOID"):
        return head
    return {"PAPER": "OK", "CAUTION": "OK", "VALUE": "GOOD", "BUY": "CORE"}.get(head, r.get("grade", ""))


def _fresh_list(today: date) -> dict | None:
    """The newest saved list; if it is older than the last trading session, build and save a fresh one first
    (the same scan as /trade-setups, logged the same way), so the plan uses Friday's close."""
    from tradingagents.dataflows import india

    lst = _latest_list()
    last = india.previous_trading_day(today) if not india.is_trading_day(today) else today
    if lst is not None and date.fromisoformat(lst["as_of"]) >= last:
        return lst
    try:
        import contextlib
        import io

        from cli.setups import setups_command
        with contextlib.redirect_stdout(io.StringIO()):           # the list goes to the saved files, not stdout
            setups_command(5, 3, False, False, True, False)      # top 5 swing, 3 value; saves the .json / .md
    except Exception as exc:                                   # fall back to the saved list
        import logging
        logging.getLogger(__name__).warning("weekly: fresh scan failed: %s", exc)
    return _latest_list()


def _latest_list() -> dict | None:
    """The newest saved /trade-setups list (scans/setups-<date>.json)."""
    from tradingagents.default_config import DEFAULT_CONFIG
    folder = os.path.join(os.path.dirname(DEFAULT_CONFIG["results_dir"]), "scans")
    files = sorted(glob.glob(os.path.join(folder, "setups-*.json")))
    if not files:
        return None
    with open(files[-1], encoding="utf-8") as fh:
        return json.load(fh)


def _sym(s: str) -> str:
    return s.removesuffix(".NS")


def _reviewed(today: date):
    from tradingagents import calls as calls_mod
    from tradingagents.dataflows.vendors.yahoo.bulk import download_daily

    rows = calls_mod._load()
    if not rows:
        return None, {}, []
    bars = download_daily(sorted({r["symbol"] for r in rows}), period="6mo")
    rep = calls_mod.review(bars)
    since = pd.Timestamp(today - timedelta(days=LOOKBACK_DAYS))
    recent = [r for r in rep["rows"] if pd.Timestamp(r["as_of"]) >= since]
    return rep, bars, recent


def _last(bars: dict, sym: str) -> float | None:
    b = bars.get(sym)
    return float(b["Close"].iloc[-1]) if b is not None and len(b) else None


def _still_enterable(r: dict, now: float | None) -> bool:
    """Open call whose price is still within NEAR_PCT of the entry, above the stop and below the target."""
    if now is None or r.get("status") != "open" or r.get("half_sold"):
        return False
    if now <= r["stop"] or (r.get("target") and now >= r["target"]):
        return False
    return abs(now / r["entry"] - 1) * 100 <= NEAR_PCT


def plan_text(today: date | None = None) -> str:
    today = today or date.today()
    nxt = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    lst = _fresh_list(today)
    rep, bars, recent = _reviewed(today)
    last_bar = max((b.index[-1].date() for b in bars.values() if b is not None and len(b)), default=None)
    # a swing buy-stop is only valid the session after its list: use new swing levels only from the last close
    fresh_swing = lst is not None and last_bar is not None and date.fromisoformat(lst["as_of"]) >= last_bar
    fresh_value = lst is not None and (today - date.fromisoformat(lst["as_of"])).days <= 7
    out = [f"Trade plan for the week of {nxt:%d %b}. Only what can still be entered; you place every order."]

    # ---- swing
    swing, seen = [], set()
    if fresh_swing:
        for i in lst["swing"]["ideas"]:
            g = i.get("tier") or i["grade"]
            if g in SWING_GRADES and i["symbol"] not in seen:
                seen.add(i["symbol"])
                swing.append(f"{_sym(i['symbol'])} [{g}] buy above {i['entry']:,.2f} (max {i['max_entry']:,.2f}) | "
                             f"stop {i['stop']:,.2f} | target {i['target']:,.2f} for half  (new, {lst['as_of']})")
    for r in sorted(recent, key=lambda r: r["as_of"], reverse=True):
        if r["kind"] != "swing" or r["symbol"] in seen or grade_of(r) not in SWING_GRADES:
            continue
        now = _last(bars, r["symbol"])
        if _still_enterable(r, now):
            seen.add(r["symbol"])
            swing.append(f"{_sym(r['symbol'])} [{grade_of(r)}] now {now:,.2f}, near its entry {r['entry']:,.2f} | "
                         f"stop {r['stop']:,.2f} | target {r['target']:,.2f} for half  (called {r['as_of']})")
    out += ["", "**SWING** (BEST / BETTER / GOOD)"]
    out += [f"{n}. {x}" for n, x in enumerate(swing[:MAX_SWING], 1)] or ["None qualifies: no swing trade."]

    # ---- value
    value, seen = [], set()
    if fresh_value:
        for v in (lst.get("value") or {}).get("picks", []):
            g = v["verdict"].split(":")[0].split(" [")[0].strip()
            now = _last(bars, v["symbol"])
            in_zone = now is None or (v["stop"] < now <= v["max_entry"] * (1 + NEAR_PCT / 100))
            if g in VALUE_GRADES and v["symbol"] not in seen and in_zone:
                seen.add(v["symbol"])
                value.append(f"{_sym(v['symbol'])} [{g}] buy at or below {v['max_entry']:,.2f} | stop {v['stop']:,.2f} | "
                             f"target {v['target']:,.2f}  (new, {lst['as_of']})")
    for r in sorted(recent, key=lambda r: r["as_of"], reverse=True):
        if r["kind"] != "value" or r["symbol"] in seen or grade_of(r) not in VALUE_GRADES:
            continue
        now = _last(bars, r["symbol"])
        if _still_enterable(r, now):
            seen.add(r["symbol"])
            value.append(f"{_sym(r['symbol'])} [{grade_of(r)}] now {now:,.2f}, buy at or below {r['entry']:,.2f} | "
                         f"stop {r['stop']:,.2f} | target {r['target']:,.2f}  (called {r['as_of']})")
    out += ["", "**VALUE** (GOOD / OK, 3-12 months)"]
    out += [f"{n}. {x}" for n, x in enumerate(value[:MAX_VALUE], 1)] or ["None in the buy zone."]

    # ---- core
    core = (lst or {}).get("core") or {}
    out += ["", "**CORE** (momentum, monthly)"]
    if core.get("review_on"):
        out.append(f"No mid-month buys. Next review {core['review_on']}: run `/trade-setup with core` after 16:30 "
                   f"and buy / sell from that list.")
    else:
        out.append("No mid-month buys. On the last trading day of the month run `/trade-setup with core` after 16:30.")
    out += ["", "How: swing = stop-limit buy before 09:15, then a GTT OCO (stop + target for half); "
                "value = limit buy at or below the price, stop and target as a GTT OCO. Check the chart first. "
                "Not investment advice."]
    return "\n".join(out)


def results_text(today: date | None = None) -> str:
    today = today or date.today()
    rep, bars, recent = _reviewed(today)
    if rep is None:
        return "No swing, value or core calls logged yet."
    out = ["Calls of the last ~2 months (latest call per stock; % from the entry, open or closed)."]
    for title, kind in (("SWING", "swing"), ("VALUE", "value"), ("CORE", "core")):
        mine = {}
        for r in recent:
            if r["kind"] == kind and r.get("ret_pct") is not None and r.get("status") in ("open", "target", "stop", "time"):
                if r["symbol"] not in mine or r["as_of"] > mine[r["symbol"]]["as_of"]:
                    mine[r["symbol"]] = r
        ranked = sorted(mine.values(), key=lambda r: r["ret_pct"], reverse=True)

        def tag(r):
            st = {"target": "target hit", "stop": "stopped", "time": "time exit"}.get(r["status"], "open")
            g = grade_of(r)
            return f"{_sym(r['symbol'])}{'' if kind == 'core' else f' [{g}]'} {r['ret_pct']:+.1f}% ({st})"

        win = [tag(r) for r in ranked if r["ret_pct"] > 0][:3]
        lose = [tag(r) for r in reversed(ranked) if r["ret_pct"] < 0][:3]
        out += ["", f"**{title}**", "Winners: " + (", ".join(win) or "none"), "Losers: " + (", ".join(lose) or "none")]
    if rep.get("closed"):
        kinds = ", ".join(f"{k} {v['n']} closed {v['win_rate']:.0f}% won avg {v['avg_ret_pct']:+.1f}%"
                          for k, v in rep["by_kind"].items())
        out += ["", f"Record: {rep['closed']} closed, {rep['win_rate']:.0f}% won, avg {rep['avg_ret_pct']:+.1f}% ({kinds})."]
        if rep["closed"] < 30:
            out.append("Still too few closed calls to judge a strategy.")
    return "\n".join(out)


def options_text(today: date | None = None) -> str:
    from tradingagents.options import flow, journal, paper

    today = today or date.today()
    mon, fri = _week(today)
    journal.settle()
    db = journal.load()
    week = [r for r in db.values() if mon <= date.fromisoformat(r["date"]) <= fri]
    lines = [f"Week {mon:%d %b} - {fri:%d %b}", "", f"**Put trades this week ({len(week)})**"]
    if not week:
        lines.append("None: no setup this week (no setup, no trade).")
    for r in sorted(week, key=lambda r: r["id"]):
        o = r.get("outcome") or {}
        res = f"{o['ret%']:+.1f}%" if o.get("status") == "closed" else o.get("status", "open")
        lines.append(f"{date.fromisoformat(r['date']):%a} {r['contract']}: entry {r.get('entry', '-')}, "
                     f"SL {r.get('sl', '-')}, target {r.get('target', '-')} -> {res}")
    closed = [r["outcome"] for r in db.values() if (r.get("outcome") or {}).get("status") == "closed"]
    if closed:
        wins = [o["ret%"] for o in closed if o["win"]]
        losses = [o["ret%"] for o in closed if not o["win"]]
        pf = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else float("inf")
        lines.append(f"Live record: {len(closed)} closed, {100 * len(wins) / len(closed):.0f}% won, profit factor "
                     f"{'n/a' if pf == float('inf') else f'{pf:.2f}'} (backtest 2.60 / 4.81; judged at "
                     f"{journal.MIN_FOR_REVIEW}).")
    lines.append("")
    pdb = paper.load()
    lines.append("**Call paper test** (practice only):")
    for c, spec in paper.CANDIDATES.items():
        prow = [r for r in paper._rows(pdb, c) if r.get("closed")]
        pweek = [r for r in prow if mon <= date.fromisoformat(r["date"]) <= fri]
        res = ", ".join(f"{r['ret%']:+.1f}%" for r in pweek) or "none"
        lines.append(f"{c}. {spec['name']}: {len(pweek)} this week ({res}); {len(prow)} of {paper.MIN_FOR_REVIEW} so far.")
    lines.append("")
    lines.append(f"**Data:** {flow.status()}")
    return "\n".join(lines)


def send(dry_run: bool = False, today: date | None = None) -> list[tuple[str, str]]:
    today = today or date.today()
    mon, _ = _week(today)
    msgs = []
    for title, fn in (("Trade plan for next week", plan_text), ("Results: swing, value & core", results_text),
                      ("Options", options_text)):
        try:
            body = fn(today)
        except Exception as exc:                    # one part failing must not block the others
            body = f"Could not build this part: {type(exc).__name__}: {exc}"
        msgs.append((f"[Weekly] {title} ({mon:%d %b} week)", body))
    if not dry_run:
        from tradingagents.options.notify import send as notify
        for subject, body in msgs:
            notify(subject, body)
    return msgs
