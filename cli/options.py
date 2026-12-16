"""`tradingagents options ...`: intraday index option BUYING (Nifty, Sensex): the backtested put rule, with live
Telegram / Gmail alerts."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time

import typer

def _headless_log(name: str) -> None:
    """Under pythonw (scheduled tasks, no window) stdout/stderr are None and the first write crashes the
    process: send them to ~/.tradingagents/options/<name>.log instead."""
    import logging
    import sys

    if sys.stdout is not None and sys.stderr is not None:
        return
    d = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(d, exist_ok=True)
    fh = open(os.path.join(d, f"{name}.log"), "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or fh
    sys.stderr = sys.stderr or fh
    logging.basicConfig(stream=fh, level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s",
                        force=True)


app = typer.Typer(help="Intraday index option buying: the backtested put rule, live alerts, replay, backtest.",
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
    silent: bool = typer.Option(False, "--silent", help="Paper mode: record every signal and outcome in the journal, "
                                "send nothing (no Telegram / email)"),
):
    """09:15-15:30: send GET READY / BUY / SELL HALF / SELL REST / STOPLOSS / SQUARE OFF as they happen."""
    from tradingagents.options import live

    _headless_log("watch")
    if once:
        for m in live.cycle(send=not (dry_run or silent)):
            print(m, "\n")
        return
    if dry_run:
        import time as _t
        while live.is_market_time() or datetime.now().time() < live.OPEN:
            for m in live.cycle(send=False):
                print(m, "\n", flush=True)
            _t.sleep(every)
        return
    if silent:   # paper mode records every rule, the pullback15 put included (user, 2026-12-16)
        os.environ.setdefault("TA_OPTIONS_PULLBACK15", "1")
    live.watch(every_sec=every, send=not silent)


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


@app.command("review")
def review():
    """Every option trade given to you, its outcome (settled after the close) and your feedback."""
    from tradingagents.options import journal

    print(journal.review())


@app.command("feedback")
def feedback(
    trade: str = typer.Argument(..., help="Trade id from `options review` (or a unique part of it)"),
    note: str = typer.Argument("", help="What happened, e.g. 'bought 98, sold 135'"),
    took: bool = typer.Option(None, "--took/--skipped", help="Did you take the trade?"),
):
    """Tell the journal whether you took a trade and how it went for you."""
    from tradingagents.options import journal

    try:
        r = journal.feedback(trade, took, note)
    except ValueError as exc:
        print(exc)
        raise typer.Exit(code=1) from None
    print(f"Noted on {r['id']} ({r['contract']}).")


@app.command("guard")
def guard_status():
    """The pause rules' state: live R, drawdown, last-20 PF, premium gap, paused or not."""
    from tradingagents.options import guard

    ev = guard.check(send=False)
    print(f"Paused: {'YES - ' + str(ev['reason']) if ev['paused'] else 'no'}")
    print(f"Live closed trades {ev['trades']}, total {ev['total_r']}R, now {ev['drawdown_r']}R below peak "
          f"(pause at {guard.MAX_DD_R:.0f}R); last-{guard.ROLLING} PF {ev['rolling_pf'] or '-'} (pause under "
          f"{guard.MIN_ROLLING_PF}); premium gap {ev['premium_gap'] if ev['premium_gap'] is not None else '-'}")
    if ev["review"]:
        print("REVIEW:", ev["review"])


@app.command("resume")
def resume():
    """Lift a pause (your decision, after looking at why it paused)."""
    from tradingagents.options import guard

    guard.resume()
    print("Put alerts resumed.")


@app.command("telegram-chatid")
def telegram_chatid():
    """Find your Telegram chat id: message your bot once, then run this."""
    from tradingagents.options import notify

    try:
        chats = notify.find_chat_id()
    except RuntimeError as exc:
        print(exc)
        raise typer.Exit(code=1) from None
    if not chats:
        print("No messages yet: open your bot in Telegram, press Start (or send 'hi'), then run this again.")
    for cid, name in chats:
        print(f"TA_TELEGRAM_CHAT_ID={cid}    ({name})")


@app.command("alert-test")
def alert_test():
    """Send a test option alert on the configured channel (Telegram and/or Gmail)."""
    from tradingagents.options import notify

    try:
        notify.send("[Option] TEST: alerts are working",
                    "**BUY: NIFTY 25,550 PE** (sample, not a trade)\nPrice: **62.00 - 64.00**\n"
                    "Stoploss: **42.00** (20 points)\nTarget: **102.00+**")
    except RuntimeError as exc:
        print(exc)
        raise typer.Exit(code=1) from None
    print(f"Test alert sent via: {', '.join(notify.channels())}")


@app.command("bot")
def bot(status: bool = typer.Option(False, "--status", help="Print the reply to 'hi' and exit")):
    """Always-on Telegram bot: message it anything and it replies with the system status."""
    from tradingagents.options import bot as tbot

    _headless_log("bot")
    if status:
        print(tbot.status_text("hi"))
        return
    tbot.run()
