"""NIFTY 15-minute pullback PUT: a second live rule in the option watcher (the put rule in live.py is unchanged).

Backtest (3 Dec 2026; model premiums, 0.75%/side slippage, full charges; settings picked on 2022-24 only):
2022-24 60 trades, 58% win, PF 1.61 | unseen 2025-Nov 2026 48 trades, 60% win, PF 1.67, worst run -5.2R.
FAILS the 5%-worse-premium stress (PF 0.76): the edge is thin. Live record decides whether it stays.

Rule, on 15-minute Nifty bars of the day (09:15 start):
- Signal bar (starts 10:00-13:00): close below the 9 EMA, red candle, close below the session average
  (mean of (H+L+C)/3), 9 EMA below the 21 EMA, close below the opening-range low (the 09:15 bar), India VIX
  at or above its day open, and one of the 5 bars before it reached the 21 EMA (a pullback that failed).
- Entry: the next 15-minute bar trades below the signal bar's low (checked on 1-minute bars). ATM put,
  noon expiry rule. Index stop = highest high of the last 5 bars + 1; risk must be 0.04%-0.3% of the index.
- Half at 1R (stop moves to cost), target 3R; after the half, a 15-minute close above the 21 EMA exits the
  rest; everything out at 15:00. First filled trade of the day only.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, time, timedelta

import pandas as pd

from tradingagents.options import data

logger = logging.getLogger(__name__)

SYMBOL = "NIFTY"
KEY = data.INDICES[SYMBOL]["key"]
STEP = data.INDICES[SYMBOL]["step"]
TF = 15
WINDOW = (time(10, 0), time(13, 0))
EXIT_AT = time(15, 0)
HALF_R, TARGET_R = 1.0, 3.0
NAME = "NIFTY 15-MIN PULLBACK PUT"
SETUP_LABEL = "OK SETUP"   # Telegram tag: weaker than the main put rule ("BEST SETUP" in live.py)
_SETUP_LINE = "Setup: OK SETUP - second put rule, thinner edge than the main put rule. Smaller size or skip if unsure.\n"
_DIR = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")


def _one_min(key: str, d: date, now: datetime | None) -> pd.DataFrame:
    df = data.intraday(key, 1) if d == date.today() else data.bars(key, d, d, minutes=1)
    if df.empty:
        return df
    df = df[(df.index.date == d)].between_time("09:15", "15:29")
    if now is not None:
        df = df[df.index + timedelta(minutes=1) <= now]          # completed 1-minute bars only
    return df


def _frame(one: pd.DataFrame, vix1: pd.DataFrame, now: datetime | None) -> pd.DataFrame:
    f = data.resample(one[["open", "high", "low", "close"]], TF)
    if now is not None:
        f = f[f.index + timedelta(minutes=TF) <= now]            # completed 15-minute bars only
    else:
        last = one.index[-1]
        f = f[f.index + timedelta(minutes=TF - 1) <= last]
    if f.empty:
        return f
    f["e9"] = f.close.ewm(span=9, adjust=False).mean()
    f["e21"] = f.close.ewm(span=21, adjust=False).mean()
    f["avg"] = ((f.high + f.low + f.close) / 3).expanding().mean()
    f["orl"] = f.low.iloc[0]
    f["hh5"] = f.high.rolling(5, min_periods=1).max()
    f["t21h"] = (f.high >= f.e21).astype(int).shift(1).rolling(5, min_periods=1).max()
    v = vix1["close"].reindex(f.index).ffill() if not vix1.empty else pd.Series(index=f.index, dtype=float)
    f["vix"], f["vixo"] = v, (v.iloc[0] if len(v) else float("nan"))
    return f


def _is_signal(r) -> bool:
    return bool(r.close < r.e9 and r.close < r.open and r.close < r.avg and r.e9 < r.e21 and r.close < r.orl
                and r.vix >= r.vixo and r.t21h == 1)


def evaluate(d: date, now: datetime | None = None) -> dict | None:
    """The day's trade (or GET READY) with its events, rebuilt from the bars up to `now` (None = all)."""
    one = _one_min(KEY, d, now)
    if one.empty:
        return None
    vix1 = _one_min(data.VIX_KEY, d, now)
    f = _frame(one, vix1, now)
    armed = None
    for p in range(len(f)):
        sig_t = f.index[p]
        if not (WINDOW[0] <= sig_t.time() <= WINDOW[1]) or not _is_signal(f.iloc[p]):
            continue
        trig, stop = float(f.low.iloc[p]), float(f.hh5.iloc[p]) + 1
        start, end = sig_t + timedelta(minutes=TF), sig_t + timedelta(minutes=2 * TF)
        win = one[(one.index >= start) & (one.index < end)]
        hit = win[win.low <= trig]
        if hit.empty:
            if (now or one.index[-1] + timedelta(minutes=1)) < end:   # entry bar still running
                armed = {"signal": sig_t, "trigger": trig, "stop": stop, "until": end}
            continue
        fill_ts = hit.index[0]
        fill = min(trig, float(hit.open.iloc[0]))
        risk = stop - fill
        if not (0.0004 * fill <= risk <= 0.003 * fill):
            continue
        return _manage(d, one, f, sig_t, fill_ts, fill, stop, risk)
    if armed:
        return {"date": d.isoformat(), "state": "ARMED", **{k: (str(v) if isinstance(v, pd.Timestamp) else v)
                                                           for k, v in armed.items()},
                "events": [("armed", str(armed["signal"]))]}
    return None


def _manage(d, one, f, sig_t, fill_ts, fill, stop, risk) -> dict:
    half_lvl, tgt_lvl = fill - HALF_R * risk, fill - TARGET_R * risk
    t = {"date": d.isoformat(), "signal": str(sig_t), "fill_ts": str(fill_ts), "entry": round(fill, 2),
         "stop": round(stop, 2), "half": round(half_lvl, 2), "target": round(tgt_lvl, 2),
         "strike": round(fill / STEP) * STEP, "state": "OPEN", "events": [("entry", str(fill_ts))]}
    cur_stop, half_ts = stop, None
    closes15 = {ts + timedelta(minutes=TF - 1): (float(r.close), float(r.e21)) for ts, r in f.iterrows()}
    for ts, r in one[one.index >= fill_ts].iterrows():
        if r.high >= cur_stop:
            return _close(t, cur_stop, ts, "COST" if half_ts else "STOPLOSS")
        if half_ts is None and r.low <= half_lvl:
            half_ts, cur_stop = ts, fill
            t.update(state="HALF", half_ts=str(ts))
            t["events"].append(("half", str(ts)))
        if r.low <= tgt_lvl:
            return _close(t, tgt_lvl, ts, "TARGET")
        c = closes15.get(ts)
        if half_ts is not None and c and ts > half_ts and c[0] > c[1]:
            return _close(t, c[0], ts, "TRAIL")
        if ts.time() >= EXIT_AT:
            return _close(t, float(r.close), ts, "TIME")
    return t


def _close(t: dict, spot: float, ts, outcome: str) -> dict:
    t.update(state="CLOSED", exit=round(spot, 2), exit_ts=str(ts), outcome=outcome)
    t["events"].append(("exit", str(ts)))
    return t


# ------------------------------------------------------------------ live alerts

def _premium(strike: float, at: datetime) -> tuple[str, float | None]:
    """Contract name and its real premium (Upstox 1-minute close) at `at`, ATM, noon expiry rule."""
    try:
        from tradingagents.options import option_live
        c = option_live.contract(SYMBOL, strike, "PE", at)
        b = data.intraday(c["key"], 1)
        b = b[b.index <= pd.Timestamp(at)]
        exp = datetime.fromisoformat(c["expiry"]).strftime("%d %b")
        return f"NIFTY {strike:g} PE ({exp} expiry)", (float(b.close.iloc[-1]) if not b.empty else None)
    except Exception as exc:
        logger.warning("premium lookup failed: %s", exc)
        return f"NIFTY {strike:g} PE", None


def _message(t: dict, kind: str) -> tuple[str, str]:
    subject, body = _message_text(t, kind)
    subject = subject.replace("[Option] ", f"[Option] {SETUP_LABEL} | ", 1)
    if kind in ("armed", "entry"):
        body = _SETUP_LINE + body
    return subject, body


def _message_text(t: dict, kind: str) -> tuple[str, str]:
    if kind == "armed":
        strike = round(t["trigger"] / STEP) * STEP
        return (f"[Option] GET READY: NIFTY {strike:g} PE ({NAME})",
                f"Nifty 15-min pullback failed. BUY the ATM put only if Nifty trades below {t['trigger']:.2f} "
                f"before {t['until'][11:16]}.\nStop would be Nifty {t['stop']:.2f}.")
    name, prem = _premium(t["strike"], datetime.now())
    p = f"{prem:.2f}" if prem is not None else "check app"
    if kind == "entry":
        return (f"[Option] BUY: {name} - {NAME}",
                f"BUY: {name}\nPremium now: {p}\nStoploss: exit if Nifty goes above {t['stop']:.2f}\n"
                f"Half target: Nifty {t['half']:.2f} (book half, stop to cost {t['entry']:.2f})\n"
                f"Target: Nifty {t['target']:.2f}\nAfter the half: exit the rest on a 15-min close above the 21 EMA.\n"
                f"Out by 15:00.\nBacktest: ~60% win, PF ~1.6, but thin edge (fails a 5% worse-fill test).\n"
                f"Intraday only. Not investment advice; you place every order.")
    if kind == "half":
        return (f"[Option] SELL HALF: {name}",
                f"Nifty hit {t['half']:.2f}: book half (premium now {p}). Move the stop for the rest to cost: "
                f"Nifty {t['entry']:.2f}.")
    word = {"STOPLOSS": "STOPLOSS HIT", "COST": "REST OUT AT COST", "TARGET": "TARGET HIT",
            "TRAIL": "EXIT REST (15-min close above 21 EMA)", "TIME": "15:00 EXIT"}[t["outcome"]]
    return f"[Option] {word}: {name}", f"{word}: Nifty {t['exit']:.2f} at {t['exit_ts'][11:16]}. Premium now {p}. Sell now."


def _state_path(d: date) -> str:
    return os.path.join(_DIR, f"pullback15_{d}.json")


def cycle(send: bool = True) -> list[str]:
    now = datetime.now()
    d = now.date()
    t = evaluate(d, now)
    if not t:
        return []
    os.makedirs(_DIR, exist_ok=True)
    path = _state_path(d)
    st = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"sent": []}
    msgs = []
    for kind, ts in t["events"]:
        ev = f"{kind}:{ts}"
        if ev in st["sent"]:
            continue
        if kind == "armed" and any(x.startswith("entry:") for x in st["sent"]):
            continue
        subject, body = _message(t, kind)
        if send:
            try:
                from tradingagents.options.notify import send as notify
                notify(subject, body)
            except Exception as exc:
                logger.warning("pullback15 alert failed: %s", exc)
                continue
        st["sent"].append(ev)
        msgs.append(f"{subject}\n{body}")
        if kind == "exit":
            _journal(t)
    st["trade"] = t
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, default=str)
    return msgs


def _journal(t: dict) -> None:
    path = os.path.join(_DIR, "pullback15_trades.json")
    rows = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else []
    rows = [r for r in rows if r.get("date") != t["date"]] + [{k: v for k, v in t.items() if k != "events"}]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1, default=str)


def stats() -> str:
    path = os.path.join(_DIR, "pullback15_trades.json")
    rows = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else []
    n = len(rows)
    c = lambda *o: sum(r["outcome"] in o for r in rows)  # noqa: E731
    half = sum(bool(r.get("half_ts")) for r in rows)
    return (f"{NAME}: {n} closed | full target {c('TARGET')} | half target hit {half} | "
            f"straight to stoploss {c('STOPLOSS')} | 15:00 exit before half {sum(r['outcome'] == 'TIME' and not r.get('half_ts') for r in rows)}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "replay":
        print(json.dumps(evaluate(date.fromisoformat(sys.argv[2])), indent=1, default=str))
    else:
        print(stats())
