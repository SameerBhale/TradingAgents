"""Saturday summary on Telegram / Gmail: every system in two short messages.

  1. Swing and value: calls closed this week (stop / target, % and days), positions still open (now %,
     half sold or not), and the running record by kind.
  2. Options: the week's put trades and the live record, the call paper test, and the order-flow data
     collected.

Numbers come from the same code as `calls review`, `options review`, `options paper` and `options flow`;
nothing is recomputed differently here. `tradingagents weekly --dry-run` prints instead of sending.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd


def _week(today: date) -> tuple[date, date]:
    start = today - timedelta(days=today.weekday())          # Monday (on Sat / Sun: the week just ended)
    return start, start + timedelta(days=4)


def _exit_date(row: dict, bars: pd.DataFrame | None) -> date | None:
    if bars is None or not row.get("days"):
        return None
    after = bars[bars.index > pd.Timestamp(row["as_of"])]
    k = int(row["days"]) - 1
    return after.index[k].date() if 0 <= k < len(after) else None


def swing_text(today: date | None = None) -> str:
    from tradingagents import calls as calls_mod
    from tradingagents.dataflows.vendors.yahoo.bulk import download_daily

    today = today or date.today()
    mon, fri = _week(today)
    rows = calls_mod._load()
    if not rows:
        return "No swing or value calls logged yet."
    bars = download_daily(sorted({r["symbol"] for r in rows}), period="6mo")
    rep = calls_mod.review(bars)
    out = rep["rows"]
    closed_week, open_pos = [], []
    for r in out:
        st = r.get("status")
        if st in ("stop", "target", "time"):
            d = _exit_date(r, bars.get(r["symbol"]))
            if d and mon <= d <= fri:
                closed_week.append((r, d))
        elif st == "open":
            open_pos.append(r)
    lines = [f"Week {mon:%d %b} - {fri:%d %b}"]
    lines.append("")
    lines.append(f"**Closed this week ({len(closed_week)})**")
    if not closed_week:
        lines.append("None.")
    for r, d in sorted(closed_week, key=lambda x: x[1]):
        what = "TARGET" if r["status"] == "target" else "STOP" if r["status"] == "stop" else "TIME"
        lines.append(f"{r['symbol']} ({r['kind']}, called {pd.Timestamp(r['as_of']):%d %b}): {what} {d:%a}, "
                     f"{r['ret_pct']:+.1f}% "
                     f"in {r['days']} days")
    lines.append("")
    open_pos.sort(key=lambda r: r.get("ret_pct", 0), reverse=True)
    lines.append(f"**Open positions ({len(open_pos)})** (if bought as called)")
    for r in open_pos[:20]:
        half = ", half sold" if r.get("half_sold") else ""
        lines.append(f"{r['symbol']} ({r['kind']}, {pd.Timestamp(r['as_of']):%d %b}): {r.get('ret_pct', 0):+.1f}% "
                     f"after {r.get('days', 0)} days, "
                     f"stop {r['stop']}{half}")
    if len(open_pos) > 20:
        lines.append(f"... and {len(open_pos) - 20} more (`tradingagents calls review`).")
    lines.append("")
    if rep.get("closed"):
        kinds = ", ".join(f"{k} {v['n']} closed, {v['win_rate']:.0f}% won, avg {v['avg_ret_pct']:+.1f}%"
                          for k, v in rep["by_kind"].items())
        lines.append(f"**Record so far:** {rep['closed']} closed, {rep['win_rate']:.0f}% won, "
                     f"avg {rep['avg_ret_pct']:+.1f}% per call ({kinds}).")
        if rep["closed"] < 30:
            lines.append("Still too few closed calls to judge a strategy (aim: 15-20 per strategy).")
    return "\n".join(lines)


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
    for title, fn in (("Swing & value", swing_text), ("Options", options_text)):
        try:
            body = fn(today)
        except Exception as exc:                    # one part failing must not block the other
            body = f"Could not build this part: {type(exc).__name__}: {exc}"
        msgs.append((f"[Weekly] {title}, week of {mon:%d %b}", body))
    if not dry_run:
        from tradingagents.options.notify import send as notify
        for subject, body in msgs:
            notify(subject, body)
    return msgs
