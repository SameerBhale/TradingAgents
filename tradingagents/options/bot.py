"""Always-on Telegram bot: message it anything ("hi") and it answers with the system status.

    Market hours : the live trade (or "no trade right now"), today's trades so far, and how long ago the
                   alert watcher last checked (so a stopped watcher is noticed at once).
    Outside      : "System ON, market closed", the next session, the last trade given and its outcome.
    "review"     : the trade record summary.     "help": what it understands.

Only the chat in TA_TELEGRAM_CHAT_ID gets answers; anyone else is ignored. Run by the TA-Options-Bot
scheduled task at logon (scripts/register_option_alerts.ps1).
"""

from __future__ import annotations

import json
import logging
import os
import time as _time
from datetime import date, datetime, timedelta

import requests

from tradingagents.options import notify

logger = logging.getLogger(__name__)
_API = "https://api.telegram.org/bot{token}/{method}"


def _dir() -> str:
    p = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(p, exist_ok=True)
    return p


def heartbeat() -> None:
    """Called by the watcher every loop."""
    json.dump({"at": datetime.now().isoformat(timespec="seconds"), "pid": os.getpid()},
              open(os.path.join(_dir(), "heartbeat.json"), "w"))


def _last_beat() -> datetime | None:
    p = os.path.join(_dir(), "heartbeat.json")
    try:
        return datetime.fromisoformat(json.load(open(p))["at"])
    except Exception:
        return None


def _next_session(now: datetime) -> str:
    d = now.date()
    if now.weekday() < 5 and now.time() < datetime.min.replace(hour=9, minute=15).time():
        return f"today {d:%a %d %b} 09:15"
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return f"{d:%a %d %b} 09:15"


def _trade_line(r: dict) -> str:
    o = r.get("outcome") or {}
    if o.get("status") == "closed":
        how = " + ".join(e["reason"] for e in o.get("exits", []))
        res = f"{o['ret%']:+.1f}% ({how})"
    else:
        res = o.get("status") or "open / not settled yet"
    lv = f" bought {r['entry']}, SL {r['sl']}, T {r['target']}" if r.get("entry") else ""
    return f"{r['date']} {r['contract']}{lv}: {res}"


def status_text(text: str = "", now: datetime | None = None) -> str:
    from tradingagents.options import journal, live
    now = now or datetime.now()
    t = (text or "").strip().lower()
    if t in ("help", "/help", "/start"):
        return ("Send anything to get the status. Words I know: 'trade' (live trade now), 'review' (trade record), "
                "'help'. Trade alerts come by themselves 09:15-15:30.")
    if "review" in t:
        try:
            journal.settle()
        except Exception:
            pass
        rows = sorted(journal.load().values(), key=lambda r: r["id"])[-10:]
        if not rows:
            return "No option trades given yet."
        return "Last trades:\n" + "\n".join(_trade_line(r) for r in rows) + \
            "\n\nFull table: tradingagents options review"
    if live.is_market_time(now):
        beat = _last_beat()
        age = (now - beat).total_seconds() if beat else None
        if age is not None and age < 120:
            head = f"System ON. Market open. Alert watcher checked {age:.0f}s ago."
        else:
            head = ("WARNING: market is open but the alert watcher is NOT running "
                    f"(last check {'never' if beat is None else f'{age / 60:.0f} min ago'}). "
                    "Run: schtasks /run /tn TA-Options-Watch")
        try:
            cur = live.now_text()
        except Exception as exc:
            cur = f"(could not read the market: {type(exc).__name__})"
        today = [r for r in journal.load().values() if r["date"] == now.date().isoformat()]
        parts = [head, cur or "No live option trade right now."]
        if today:
            parts.append("Today so far:\n" + "\n".join(_trade_line(r) for r in sorted(today, key=lambda r: r["id"])))
        return "\n\n".join(parts)
    try:
        journal.settle()
    except Exception:
        pass
    rows = sorted(journal.load().values(), key=lambda r: r["id"])
    last = _trade_line(rows[-1]) if rows else "No option trades given yet."
    return (f"System ON. Market closed. Next session {_next_session(now)}; the alert watcher starts at 09:14.\n\n"
            f"Last trade: {last}")


def _offset_path() -> str:
    return os.path.join(_dir(), "bot_offset.json")


def run(poll: int = 50) -> None:
    token, chat = notify._token(), notify._chat()
    if not token or not chat:
        raise RuntimeError("Telegram is not set up (TA_TELEGRAM_BOT_TOKEN / TA_TELEGRAM_CHAT_ID in .env).")
    try:
        offset = json.load(open(_offset_path()))["offset"]
    except Exception:
        offset = 0
    while True:
        try:
            r = requests.get(_API.format(token=token, method="getUpdates"),
                             params={"offset": offset, "timeout": poll}, timeout=poll + 15)
            updates = r.json().get("result", []) if r.status_code == 200 else []
            if r.status_code != 200:
                _time.sleep(5)
        except requests.RequestException:
            _time.sleep(5)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            json.dump({"offset": offset}, open(_offset_path(), "w"))
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != chat:
                continue                                  # only the owner's chat gets answers
            try:
                reply = status_text(msg.get("text", ""))
            except Exception as exc:
                reply = f"System ON, but the status check failed: {type(exc).__name__}: {exc}"
            try:
                notify.send_telegram("Status", reply)
            except Exception as exc:
                logger.warning("bot reply failed: %s", exc)
