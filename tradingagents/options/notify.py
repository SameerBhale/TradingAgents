"""Where option alerts go: Telegram (default when a bot is set up) and/or Gmail.

.env:
    TA_TELEGRAM_BOT_TOKEN=123456:ABC...     from @BotFather (/newbot)
    TA_TELEGRAM_CHAT_ID=987654321           `tradingagents options telegram-chatid` finds it
    TA_OPTIONS_ALERTS=telegram              telegram | email | both (default: telegram if a bot is set, else email)
"""

from __future__ import annotations

import html
import logging
import os
import re
import time

import requests

logger = logging.getLogger(__name__)
_API = "https://api.telegram.org/bot{token}/{method}"


def _token() -> str:
    return os.environ.get("TA_TELEGRAM_BOT_TOKEN", "").strip()


def _chat() -> str:
    return os.environ.get("TA_TELEGRAM_CHAT_ID", "").strip()


def channels() -> list[str]:
    mode = os.environ.get("TA_OPTIONS_ALERTS", "").strip().lower()
    if mode in ("telegram", "email"):
        return [mode]
    if mode == "both":
        return ["telegram", "email"]
    return ["telegram"] if _token() and _chat() else ["email"]


def _to_html(subject: str, body: str) -> str:
    text = html.escape(body)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    return f"<b>{html.escape(subject)}</b>\n\n{text}"


def send_telegram(subject: str, body: str, retries: int = 3) -> None:
    token, chat = _token(), _chat()
    if not token or not chat:
        raise RuntimeError("Telegram is not set up: add TA_TELEGRAM_BOT_TOKEN and TA_TELEGRAM_CHAT_ID to .env "
                           "(see `tradingagents options telegram-chatid`).")
    payload = {"chat_id": chat, "text": _to_html(subject, body)[:4000], "parse_mode": "HTML",
               "disable_web_page_preview": True}
    last = None
    for attempt in range(retries):
        try:
            r = requests.post(_API.format(token=token, method="sendMessage"), json=payload, timeout=15)
            if r.status_code == 200 and r.json().get("ok"):
                return
            if r.status_code == 429:
                time.sleep(int(r.json().get("parameters", {}).get("retry_after", 2)))
                continue
            last = r.json().get("description", r.text[:200])
            if r.status_code == 400 and "parse" in str(last).lower():   # bad HTML: send as plain text
                payload.pop("parse_mode", None)
                payload["text"] = f"{subject}\n\n{body}"[:4000]
                continue
        except requests.RequestException as exc:
            last = type(exc).__name__
        time.sleep(1 + attempt)
    raise RuntimeError(f"Telegram send failed: {last}")


def send(subject: str, body: str) -> None:
    """Send on every configured channel; raise only if all of them fail."""
    errors = []
    for ch in channels():
        try:
            if ch == "telegram":
                send_telegram(subject, body)
            else:
                from tradingagents.alerts import send_email
                send_email(subject, body)
        except Exception as exc:
            errors.append(f"{ch}: {exc}")
    if errors and len(errors) == len(channels()):
        raise RuntimeError("; ".join(errors))
    for e in errors:
        logger.warning("alert channel failed: %s", e)


def find_chat_id() -> list[tuple[str, str]]:
    """Chats that have messaged the bot (send it any message first): [(chat_id, name)]."""
    token = _token()
    if not token:
        raise RuntimeError("Add TA_TELEGRAM_BOT_TOKEN to .env first (from @BotFather).")
    r = requests.get(_API.format(token=token, method="getUpdates"), timeout=15)
    out = {}
    for u in r.json().get("result", []):
        msg = u.get("message") or u.get("channel_post") or {}
        c = msg.get("chat") or {}
        if c.get("id") is not None:
            out[str(c["id"])] = c.get("username") or c.get("title") or c.get("first_name") or ""
    return list(out.items())
