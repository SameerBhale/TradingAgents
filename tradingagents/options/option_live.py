"""/option-live: Claude's live intraday option calls on Nifty / Sensex, ATM (or 1 ITM) only, with real premiums.

Separate from the put rule (live.py) and its watcher: nothing here changes them. Claude reads `snapshot`,
decides, and records a trade with `open`; `check` settles open trades from the option's own 1-minute candles
(stoploss / half target / target / 15:00 exit) and sends every change to Telegram; `stats` counts outcomes.

    python -m tradingagents.options.option_live snapshot
    python -m tradingagents.options.option_live open NIFTY 25600 PE --stop 135 --why "..."
    python -m tradingagents.options.option_live check
    python -m tradingagents.options.option_live exit <id> --reason "..."
    python -m tradingagents.options.option_live alert "GET READY: ..." "body"
    python -m tradingagents.options.option_live stats [--today] [--send]

Journal: ~/.tradingagents/options/option_live_trades.json
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
from datetime import date, datetime, time as dtime
from urllib.parse import quote

import pandas as pd
import requests

import tradingagents  # noqa: F401  (loads .env for the Telegram keys)
from tradingagents.options import data, notify

INDEX = {"NIFTY": {"key": "NSE_INDEX|Nifty 50", "step": 50, "file": "NSE", "segment": "NSE_FO"},
         "SENSEX": {"key": "BSE_INDEX|SENSEX", "step": 100, "file": "BSE", "segment": "BSE_FO"}}
VIX_KEY = "NSE_INDEX|India VIX"
_MASTER = "https://assets.upstox.com/market-quote/instruments/exchange/{f}.json.gz"

FIRST_ENTRY, LAST_ENTRY, EXIT_ALL, NOON = dtime(10, 0), dtime(14, 30), dtime(15, 0), dtime(12, 0)
MAX_PER_DAY = 3

_BASE = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
JOURNAL = os.path.join(_BASE, "option_live_trades.json")


# ---------------------------------------------------------------- contracts

def _instruments(today: date) -> list[dict]:
    """Nifty and Sensex option contracts (Upstox instrument list), cached for the day."""
    folder = os.path.join(_BASE, "option_live")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"instruments-{today}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    rows = []
    for sym, cfg in INDEX.items():
        r = requests.get(_MASTER.format(f=cfg["file"]), timeout=60)
        r.raise_for_status()
        for x in json.loads(gzip.decompress(r.content)):
            if (x.get("name") == sym and x.get("segment") == cfg["segment"]
                    and x.get("instrument_type") in ("CE", "PE")):
                exp = datetime.fromtimestamp(x["expiry"] / 1000).date()
                if exp >= today:
                    rows.append({"sym": sym, "kind": x["instrument_type"], "strike": float(x["strike_price"]),
                                 "expiry": exp.isoformat(), "key": x["instrument_key"], "lot": x.get("lot_size")})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f)
    for old in os.listdir(folder):
        if old.startswith("instruments-") and old != os.path.basename(path):
            os.remove(os.path.join(folder, old))
    return rows


def trade_expiry(sym: str, now: datetime) -> str:
    """Nearest expiry; on expiry day the expiring contract is off limits from 12:00 (fixed noon rule)."""
    exps = sorted({r["expiry"] for r in _instruments(now.date()) if r["sym"] == sym})
    if exps and exps[0] == now.date().isoformat() and now.time() >= NOON:
        exps = exps[1:]
    return exps[0]


def contract(sym: str, strike: float, kind: str, now: datetime) -> dict:
    exp = trade_expiry(sym, now)
    for r in _instruments(now.date()):
        if r["sym"] == sym and r["kind"] == kind and r["strike"] == float(strike) and r["expiry"] == exp:
            return r
    raise SystemExit(f"No contract {sym} {strike:g} {kind} {exp}")


def option_bars(key: str, on: date) -> pd.DataFrame:
    if on == date.today():
        return data.intraday(key, 1)
    d = on.isoformat()
    return data._frame(data._get(data._HIST.format(key=quote(key, safe=""), n=1, to=d, frm=d)))


def atm(sym: str, spot: float) -> float:
    step = INDEX[sym]["step"]
    return round(spot / step) * step


# ---------------------------------------------------------------- snapshot

def _f(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _index_block(sym: str, now: datetime) -> list[str]:
    df = data.intraday(INDEX[sym]["key"], 1)
    if df.empty:
        return [f"{sym}: no candles yet"]
    df = df[["open", "high", "low", "close"]].copy()
    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean()
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    df["avg"] = ((df["high"] + df["low"] + df["close"]) / 3).expanding().mean()
    last = df.iloc[-1]
    orng = df.between_time("09:15", "09:29")
    out = [f"== {sym} {_f(last.close)} at {df.index[-1]:%H:%M}   "
           f"day O {_f(df.open.iloc[0])}  H {_f(df.high.max())} ({df.high.idxmax():%H:%M})  "
           f"L {_f(df.low.min())} ({df.low.idxmin():%H:%M})",
           f"opening range 09:15-09:30: H {_f(orng.high.max())}  L {_f(orng.low.min())}",
           f"1-min EMA9 {_f(last.ema9)}  EMA21 {_f(last.ema21)}  session avg {_f(last.avg)}"]
    five = data.resample(df, 5).tail(12)
    out.append("5-min (last 12): " + "  ".join(
        f"{t:%H:%M} {_f(r.open)}/{_f(r.high)}/{_f(r.low)}/{_f(r.close)}" for t, r in five.iterrows()))
    out.append("1-min (last 15)  time  open  high  low  close  ema9  ema21")
    for t, r in df.tail(15).iterrows():
        out.append(f"  {t:%H:%M}  {_f(r.open)}  {_f(r.high)}  {_f(r.low)}  {_f(r.close)}  "
                   f"{_f(r.ema9)}  {_f(r.ema21)}")
    out += _options_block(sym, float(last.close), now)
    return out


def _options_block(sym: str, spot: float, now: datetime) -> list[str]:
    step, a = INDEX[sym]["step"], atm(sym, spot)
    exp = trade_expiry(sym, now)
    note = "  (today's expiry: entries only before 12:00)" if exp == now.date().isoformat() else ""
    out = [f"options, expiry {exp}{note}  (ATM {a:g}; allowed: ATM or 1 ITM, never OTM)"]
    for strike, kind, tag in ((a, "CE", "ATM"), (a - step, "CE", "1 ITM"), (a, "PE", "ATM"), (a + step, "PE", "1 ITM")):
        try:
            c = contract(sym, strike, kind, now)
        except SystemExit:
            continue
        b = data.intraday(c["key"], 1)
        if b.empty:
            out.append(f"  {sym} {strike:g} {kind} ({tag}): no candles")
            continue
        closes = " ".join(_f(x) for x in b["close"].tail(10))
        out.append(f"  {sym} {strike:g} {kind} ({tag}, lot {c['lot']}): LTP {_f(b.close.iloc[-1])}  "
                   f"day O {_f(b.open.iloc[0])} H {_f(b.high.max())} L {_f(b.low.min())} | last 10 closes: {closes}")
    return out


def snapshot() -> None:
    now = datetime.now()
    print(f"time {now:%Y-%m-%d %H:%M:%S}   entries {FIRST_ENTRY:%H:%M}-{LAST_ENTRY:%H:%M}, all out by {EXIT_ALL:%H:%M}")
    for sym in INDEX:
        print("\n".join(_index_block(sym, now)))
    vix = data.intraday(VIX_KEY, 1)
    if not vix.empty:
        print(f"== INDIA VIX {_f(vix.close.iloc[-1])}  day O {_f(vix.open.iloc[0])}  "
              f"L {_f(vix.low.min())} ({vix.low.idxmin():%H:%M})  H {_f(vix.high.max())} ({vix.high.idxmax():%H:%M})")
        print("  last 15 closes: " + " ".join(_f(x) for x in vix["close"].tail(15)))
    trades = _load()
    today = [t for t in trades if t["date"] == now.date().isoformat()]
    print(f"== trades today: {len(today)} of max {MAX_PER_DAY}")
    for t in trades:
        if t["state"] != "CLOSED":
            print("  OPEN " + _line(t))


# ---------------------------------------------------------------- journal

def _load() -> list[dict]:
    if not os.path.exists(JOURNAL):
        return []
    with open(JOURNAL, encoding="utf-8") as f:
        return json.load(f)


def _save(trades: list[dict]) -> None:
    os.makedirs(_BASE, exist_ok=True)
    tmp = JOURNAL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(trades, f, indent=1)
    os.replace(tmp, JOURNAL)


def _name(t: dict) -> str:
    exp = datetime.fromisoformat(t["expiry"]).strftime("%d %b")
    return f"{t['index']} {t['strike']:g} {t['kind']} ({exp})"


def _line(t: dict) -> str:
    s = (f"{t['id']} {_name(t)} entry {_f(t['entry'])} at {t['entry_time']}  stop {_f(t['stop'])}  "
         f"half {_f(t['half'])}  target {_f(t['target'])}  state {t['state']}")
    if t.get("outcome"):
        s += f"  -> {t['outcome']} at {_f(t['exit_price'])} ({t['exit_time']}), {_f(t['points'])} pts"
    return s


def _points(t: dict) -> float:
    if t.get("half_time"):
        return round((t["half"] - t["entry"]) / 2 + (t["exit_price"] - t["entry"]) / 2, 2)
    return round(t["exit_price"] - t["entry"], 2)


def _close(t: dict, price: float, when: str, outcome: str) -> None:
    t.update(state="CLOSED", exit_price=round(price, 2), exit_time=when, outcome=outcome)
    t["points"] = _points(t)


def settle(t: dict, bars: pd.DataFrame) -> list[str]:
    """Walk the option's 1-minute candles after entry. Same-candle stop and target: stop first."""
    events = []
    entry_ts = pd.Timestamp(f"{t['date']} {t['entry_time']}")
    done = pd.Timestamp(f"{t['date']} {t.get('checked_to') or t['entry_time']}")
    for ts, r in bars[bars.index > max(entry_ts, done)].iterrows():
        hhmm = f"{ts:%H:%M}"
        if t["state"] == "OPEN":
            if r.low <= t["stop"]:
                _close(t, t["stop"], hhmm, "STOPLOSS")
            elif r.high >= t["half"]:
                t.update(state="HALF", half_time=hhmm, stop=t["entry"])
                events.append(f"HALF TARGET HIT {_name(t)} at {_f(t['half'])} ({hhmm}): book half, "
                              f"stoploss for the rest moved to cost {_f(t['entry'])}")
                if r.high >= t["target"]:
                    _close(t, t["target"], hhmm, "TARGET")
        elif t["state"] == "HALF":
            if r.low <= t["stop"]:
                _close(t, t["stop"], hhmm, "HALF_THEN_COST")
            elif r.high >= t["target"]:
                _close(t, t["target"], hhmm, "TARGET")
        if t["state"] != "CLOSED" and ts.time() >= EXIT_ALL:
            _close(t, float(r.close), hhmm, "HALF_THEN_TIME" if t.get("half_time") else "TIME")
        t["checked_to"] = hhmm
        if t["state"] == "CLOSED":
            events.append(_closed_text(t))
            break
    return events


_OUTCOME = {"STOPLOSS": "STOPLOSS HIT", "TARGET": "TARGET HIT", "HALF_THEN_COST": "REST EXITED AT COST",
            "TIME": "15:00 EXIT", "HALF_THEN_TIME": "15:00 EXIT (rest)", "EXIT": "EXITED",
            "HALF_THEN_EXIT": "REST EXITED"}


def _closed_text(t: dict) -> str:
    return (f"{_OUTCOME[t['outcome']]} {_name(t)} at {_f(t['exit_price'])} ({t['exit_time']}). "
            f"Trade result {_f(t['points'])} pts = Rs {_f(t['points'] * (t.get('lot') or 0))} per lot")


def _send(subject: str, body: str) -> None:
    try:
        notify.send_telegram(subject, body)
    except Exception as exc:  # keep going: the chat update still shows it
        print(f"(Telegram not sent: {exc})")


def check() -> None:
    trades = _load()
    changed = False
    for t in trades:
        if t["state"] == "CLOSED":
            continue
        b = option_bars(t["key"], date.fromisoformat(t["date"]))
        events = settle(t, b)
        changed = True
        for e in events:
            print(e)
            _send("OPTION LIVE: " + e.split(" at ")[0], e)
        if t["state"] != "CLOSED":
            ltp = float(b.close.iloc[-1]) if not b.empty else t["entry"]
            print(f"OPEN {_line(t)}  LTP {_f(ltp)} ({_f(ltp - t['entry'])} pts)")
    if changed:
        _save(trades)
    if not any(t["state"] != "CLOSED" for t in trades):
        print("no open trade")


def open_trade(sym: str, strike: float, kind: str, stop: float, why: str, entry: float | None) -> None:
    now = datetime.now()
    sym, kind = sym.upper(), kind.upper()
    trades = _load()
    if not (FIRST_ENTRY <= now.time() <= LAST_ENTRY):
        raise SystemExit(f"No entries now: window {FIRST_ENTRY:%H:%M}-{LAST_ENTRY:%H:%M}")
    if any(t["state"] != "CLOSED" for t in trades):
        raise SystemExit("A trade is already open: one at a time")
    today = [t for t in trades if t["date"] == now.date().isoformat()]
    if len(today) >= MAX_PER_DAY:
        raise SystemExit(f"Max {MAX_PER_DAY} trades a day reached")
    spot = float(data.intraday(INDEX[sym]["key"], 1).close.iloc[-1])
    a, step = atm(sym, spot), INDEX[sym]["step"]
    itm_side = strike <= a if kind == "CE" else strike >= a
    if not itm_side or abs(strike - a) > step:
        raise SystemExit(f"{strike:g} {kind} is not ATM or 1 ITM (ATM {a:g}): no OTM")
    c = contract(sym, strike, kind, now)
    if entry is None:
        b = data.intraday(c["key"], 1)
        entry = float(b.close.iloc[-1])
    if stop >= entry:
        raise SystemExit("stoploss must be below the entry premium")
    risk = entry - stop
    t = {"id": f"{now:%Y%m%d}-{len(today) + 1}", "date": now.date().isoformat(), "index": sym,
         "strike": float(strike), "kind": kind, "expiry": c["expiry"], "key": c["key"], "lot": c["lot"],
         "entry": round(entry, 2), "entry_time": f"{now:%H:%M}", "index_at_entry": spot,
         "stop": round(stop, 2), "first_stop": round(stop, 2), "half": round(entry + risk, 2),
         "target": round(entry + 2 * risk, 2), "why": why, "state": "OPEN"}
    trades.append(t)
    _save(trades)
    body = (f"BUY: {_name(t)}\nPrice: {_f(t['entry'])} (live, {now:%H:%M})\nStoploss: {_f(t['stop'])}\n"
            f"Half target: {_f(t['half'])} (book half, move stop to cost)\nTarget: {_f(t['target'])}\n"
            f"Exit everything by 15:00\nWhy: {why}")
    print(body)
    _send(f"OPTION LIVE: BUY {_name(t)}", body)


def exit_trade(tid: str, price: float | None, reason: str) -> None:
    trades = _load()
    t = next((x for x in trades if x["id"] == tid and x["state"] != "CLOSED"), None)
    if t is None:
        raise SystemExit(f"No open trade {tid}")
    settle(t, option_bars(t["key"], date.fromisoformat(t["date"])))   # catch any hit first
    if t["state"] != "CLOSED":
        if price is None:
            price = float(data.intraday(t["key"], 1).close.iloc[-1])
        _close(t, price, f"{datetime.now():%H:%M}", "HALF_THEN_EXIT" if t.get("half_time") else "EXIT")
    _save(trades)
    text = _closed_text(t) + (f"\nReason: {reason}" if reason and t["outcome"] in ("EXIT", "HALF_THEN_EXIT") else "")
    print(text)
    _send(f"OPTION LIVE: {_OUTCOME[t['outcome']]} {_name(t)}", text)


def stats(today_only: bool, send: bool) -> None:
    trades = _load()
    if today_only:
        trades = [t for t in trades if t["date"] == date.today().isoformat()]
    closed = [t for t in trades if t["state"] == "CLOSED"]
    for t in trades:
        print(_line(t))
    n = len(closed)
    count = lambda *o: sum(t["outcome"] in o for t in closed)  # noqa: E731
    half = sum(bool(t.get("half_time")) for t in closed)
    pts = sum(t["points"] for t in closed)
    rs = sum(t["points"] * (t.get("lot") or 0) for t in closed)
    wins = sum(t["points"] > 0 for t in closed)
    summary = (f"Closed trades: {n}  (open: {len(trades) - n})\n"
               f"Full target hit: {count('TARGET')}\n"
               f"Half target hit: {half}  (of which rest exited at cost {count('HALF_THEN_COST')}, "
               f"exited by hand/15:00 {count('HALF_THEN_EXIT', 'HALF_THEN_TIME')})\n"
               f"Straight to stoploss: {count('STOPLOSS')}\n"
               f"Exited before half target (by hand / 15:00): {count('EXIT', 'TIME')}\n"
               f"Winners: {wins} of {n}\n"
               f"Total: {_f(pts)} pts = Rs {_f(rs)} (1 lot each)")
    print(summary)
    if send:
        _send("OPTION LIVE: " + ("today's summary" if today_only else "all trades"), summary)


def main() -> None:
    p = argparse.ArgumentParser(prog="option_live")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("snapshot")
    sub.add_parser("check")
    o = sub.add_parser("open")
    o.add_argument("index", choices=["NIFTY", "SENSEX", "nifty", "sensex"])
    o.add_argument("strike", type=float)
    o.add_argument("kind", choices=["CE", "PE", "ce", "pe"])
    o.add_argument("--stop", type=float, required=True)
    o.add_argument("--entry", type=float)
    o.add_argument("--why", default="")
    e = sub.add_parser("exit")
    e.add_argument("id")
    e.add_argument("--price", type=float)
    e.add_argument("--reason", default="")
    a = sub.add_parser("alert")
    a.add_argument("subject")
    a.add_argument("body", nargs="?", default="")
    s = sub.add_parser("stats")
    s.add_argument("--today", action="store_true")
    s.add_argument("--send", action="store_true")
    args = p.parse_args()
    if args.cmd == "snapshot":
        snapshot()
    elif args.cmd == "check":
        check()
    elif args.cmd == "open":
        open_trade(args.index, args.strike, args.kind, args.stop, args.why, args.entry)
    elif args.cmd == "exit":
        exit_trade(args.id, args.price, args.reason)
    elif args.cmd == "alert":
        print(args.subject + ("\n" + args.body if args.body else ""))
        _send("OPTION LIVE: " + args.subject, args.body or args.subject)
    elif args.cmd == "stats":
        stats(args.today, args.send)


if __name__ == "__main__":
    main()
