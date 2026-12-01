"""`tradingagents options ...`: intraday index option BUYING (Nifty, Sensex) with live Gmail alerts."""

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
    """09:15-15:30: send GET READY / BUY / SELL HALF / SELL REST / STOPLOSS / SQUARE OFF as they happen."""
    from tradingagents.options import live

    _headless_log("watch")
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


@app.command("review")
def review():
    """Every option trade given to you, its outcome (settled after the close) and your feedback."""
    from tradingagents.options import journal

    print(journal.review())


@app.command("paper")
def paper():
    """Silent paper test of the CALL candidate (9/20 EMA cross): its trades, live entry prices, verdict."""
    from tradingagents.options import paper as pp

    print(pp.review())


@app.command("flow")
def flow():
    """Order-flow / OI data collection status (collected each minute by the watcher; no signals yet)."""
    from tradingagents.options import flow as fl

    print(fl.status())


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


# ---------------------------------------------------------------- /optiontrade-live (Claude's own calls)
@app.command("live-snapshot")
def live_snapshot(at: str = typer.Option("", "--at", help="Replay a past minute: 'YYYY-MM-DD HH:MM'")):
    """Market snapshot for /optiontrade-live: Nifty/Sensex candles, trend, zones, VIX, Nifty option chain,
    the noon-rule contract, the tested put rule's state and Claude's open calls (auto stop/target exits)."""
    from tradingagents.options import claude_live

    print(claude_live.snapshot(datetime.strptime(at, "%Y-%m-%d %H:%M") if at else None))


@app.command("claude-call")
def claude_call(
    symbol: str = typer.Argument(..., help="NIFTY or SENSEX"),
    side: str = typer.Argument(..., help="CE or PE"),
    strike: float = typer.Argument(...),
    expiry: str = typer.Option(..., "--expiry", help="YYYY-MM-DD (must be the one the noon rule allows)"),
    entry: float = typer.Option(..., "--entry", help="Premium to pay"),
    stop: float = typer.Option(..., "--stop", help="Premium stoploss"),
    target: float = typer.Option(..., "--target", help="Premium target (half)"),
    why: str = typer.Option(..., "--why", help="One line: why this trade, now"),
    no_send: bool = typer.Option(False, "--no-send", help="Record only, no Telegram"),
):
    """Record and alert a CLAUDE LIVE CALL (judgment, not backtested). Refused if it breaks a fixed rule."""
    from tradingagents.options import claude_live

    try:
        c = claude_live.new_call(symbol.upper(), side.upper(), strike, date.fromisoformat(expiry), entry, stop,
                                 target, why, send=not no_send)
    except ValueError as exc:
        print(f"REFUSED: {exc}")
        raise typer.Exit(1)
    print(claude_live.card(c))


@app.command("claude-exit")
def claude_exit(
    call_id: str = typer.Argument(..., help="The call id, e.g. CL-20261202-1035-NIFTY"),
    price: float = typer.Option(..., "--price", help="Premium now"),
    why: str = typer.Option("", "--why", help="Why exit early"),
    no_send: bool = typer.Option(False, "--no-send"),
):
    """Close a Claude live call early (stop / target / 15:15 exits happen automatically)."""
    from tradingagents.options import claude_live

    try:
        c = claude_live.close_call(call_id, price, "early exit", why, send=not no_send)
    except ValueError as exc:
        print(f"REFUSED: {exc}")
        raise typer.Exit(1)
    print(claude_live.card(c, "SELL"))


@app.command("claude-review")
def claude_review():
    """Every Claude live call and how it ended, with win rate and profit factor."""
    from tradingagents.options import claude_live

    claude_live.auto_exits()
    print(claude_live.review())


@app.command("claude-arm")
def claude_arm(
    symbol: str = typer.Argument(..., help="NIFTY or SENSEX"),
    side: str = typer.Argument(..., help="CE or PE"),
    strike: float = typer.Argument(...),
    expiry: str = typer.Option(..., "--expiry", help="YYYY-MM-DD (the one the noon rule allows)"),
    trigger: float = typer.Option(..., "--trigger", help="INDEX level: CE fires at or above it, PE at or below"),
    until: str = typer.Option("13:00", "--until", help="HH:MM: cancel if not triggered by then"),
    stop_pts: float = typer.Option(..., "--stop-pts", help="Premium stoploss, points below the fill"),
    target_pts: float = typer.Option(..., "--target-pts", help="Premium target for half, points above the fill"),
    why: str = typer.Option(..., "--why"),
    no_send: bool = typer.Option(False, "--no-send"),
):
    """Arm a Claude setup: GET READY now, BUY alert the same minute the index trades through the trigger
    (needs `options claude-watch` running)."""
    from tradingagents.options import claude_live

    try:
        c = claude_live.arm(symbol.upper(), side.upper(), strike, date.fromisoformat(expiry), trigger,
                            datetime.strptime(until, "%H:%M").time(), stop_pts, target_pts, why, send=not no_send)
    except ValueError as exc:
        print(f"REFUSED: {exc}")
        raise typer.Exit(1)
    print(f"ARMED {c['id']}: {claude_live.contract_name(c)} if {c['symbol']} "
          f"{'>=' if c['side'] == 'CE' else '<='} {c['trigger']:,.1f} until {c['valid_until']}"
          + ("" if claude_live.watcher_alive() else "  (claude-watch is NOT running: start it)"))


@app.command("claude-watch")
def claude_watch(every: int = typer.Option(15, "--every", help="Seconds between checks")):
    """Same-minute alerts for Claude's armed setups, and stop / target / 15:15 checks on its open calls.
    Runs until 15:30. Separate from `options watch` (the tested put rule)."""
    _headless_log("claude_watch")
    from tradingagents.options import claude_live

    claude_live.watch(every)
