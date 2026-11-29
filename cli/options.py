"""`tradingagents options ...`: intraday index option BUYING (Nifty, Sensex) with live Gmail alerts."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time

import typer

app = typer.Typer(help="Intraday index option buying: the backtested put setup, live alerts, replay, backtest.",
                  no_args_is_help=True)


@app.command("now")
def now():
    """Today's armed or open option trade. Prints nothing when there is none."""
    from tradingagents.options import live

    text = live.now_text()
    if text:
        print(text)


@app.command("watch")
def watch(
    every: int = typer.Option(15, "--every", help="Seconds between checks"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print alerts instead of mailing"),
    once: bool = typer.Option(False, "--once", help="One check, then exit"),
):
    """09:15-15:30: mail ARMED / BUY / BOOK HALF / TRAIL EXIT / STOP HIT / SQUARE OFF as they happen."""
    from tradingagents.options import live

    if once:
        for m in live.cycle(send=not dry_run):
            print(m, "\n")
        return
    if dry_run:
        import time as _t
        while live.is_market_time() or datetime.now().time() < live.OPEN:
            for m in live.cycle(send=False):
                print(m, "\n", flush=True)
            _t.sleep(every)
        return
    live.watch(every_sec=every, send=True)


@app.command("replay")
def replay(day: str = typer.Argument(..., help="YYYY-MM-DD")):
    """Run a past day minute by minute through the live engine (what the alerts would have said)."""
    from tradingagents.options import live

    ev = live.replay(date.fromisoformat(day))
    print("\n".join(ev) if ev else "No trade that day.")


@app.command("backtest")
def backtest(all_setups: bool = typer.Option(False, "--all", help="Every setup tested, not just the live rule")):
    """The live rule's backtest (2022-24 develop, 2025-26 unseen): one trade at a time, max 3 a day, all costs."""
    import numpy as np
    import pandas as pd

    from tradingagents.options import backtest as bt
    from tradingagents.options import live

    pd.set_option("display.width", 200)
    if all_setups:
        tr = bt.run(v=bt.Variant(expiry="noon"))
        tr["period"] = np.where(tr["date"] < date(2025, 1, 1), "2022-24", "2025-26")
        print(bt.summary(tr, ("setup", "period")).to_string())
        return
    parts = [bt.run(symbols=[s], setups=[live.SETUP], v=live.rule_for(s)) for s in live.SYMBOLS]
    tr = pd.concat([p for p in parts if len(p)], ignore_index=True)
    tr = tr[tr["side"].isin(live.SIDES)].copy()
    tr["symord"] = tr["symbol"].map({s: i for i, s in enumerate(live.SYMBOLS)})
    keep, busy, cnt = [], None, {}
    for i, r in tr.sort_values(["fill_ts", "dte", "symord"]).iterrows():   # one at a time, max 3 a day
        if cnt.get(r["date"], 0) >= live.MAX_TRADES_DAY or (busy is not None and r["fill_ts"] < busy):
            continue
        keep.append(i)
        cnt[r["date"]] = cnt.get(r["date"], 0) + 1
        busy = r["exit_ts"]
    one = tr.loc[keep].copy()
    one["period"] = np.where(one["date"] < date(2025, 1, 1), "2022-24", "2025-26")
    one["year"] = pd.to_datetime(one["date"]).dt.year
    print(bt.summary(one, ("period",)).to_string())
    print()
    print(bt.summary(one, ("year",))[["trades", "win%", "avg ret%", "PF"]].to_string())
    print()
    print(bt.summary(one, ("symbol",))[["trades", "win%", "avg ret%", "PF"]].to_string())


@app.command("log")
def log(n: int = typer.Option(20, "--last", help="How many entries")):
    """The live alert log with the NSE premium seen at each alert (checks the backtest in real life)."""
    path = os.path.join(os.path.expanduser("~"), ".tradingagents", "options", "calls.jsonl")
    if not os.path.exists(path):
        print("No live option alerts yet.")
        return
    rows = [json.loads(x) for x in open(path, encoding="utf-8") if x.strip()][-n:]
    for r in rows:
        print(f"{r['at'][:16]}  {r['event']:9s} {r['contract']:20s} entry {r.get('entry')}  SL {r.get('sl')}  "
              f"T {r.get('target')}  premium now {r.get('premium_now', '-')}")
