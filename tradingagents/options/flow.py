"""Order-flow / open-interest DATA COLLECTION (no signals, no alerts).

Free history of intraday option-chain OI and order-book depth does not exist, so OI / PCR / order-flow
ideas cannot be backtested today. This collects it going forward: once a minute in market hours, the
Nifty option chain (nearest expiry; on expiry day also the next one), strikes within +-15 steps of the
index, with OI, change in OI, volume, best bid / ask with sizes, total buy / sell quantity (book
imbalance), IV and LTP. After 3-6 months there is enough to test OI / PCR / order-flow setups.

Runs on its own thread with its own NSE session, so a slow or failing request never delays a put alert.
Cost: one ~330 KB request per minute (~0.1 s). Disk: ~2 MB CSV per day while collecting, compacted to
parquet (~0.2-0.3 MB) after the close.

    ~/.tradingagents/options/flow/NIFTY-YYYY-MM-DD.parquet
"""

from __future__ import annotations

import csv
import glob
import logging
import os
import threading
import time as _time
from datetime import date, datetime, time

import requests

logger = logging.getLogger(__name__)

SYMBOL = "NIFTY"
STEP = 50
WIDTH = 15                   # strikes each side of the index
OPEN, CLOSE = time(9, 15), time(15, 30)
FIELDS = ["ts", "underlying", "expiry", "strike", "side", "ltp", "oi", "chg_oi", "volume", "iv",
          "bid", "bid_qty", "ask", "ask_qty", "tot_buy_qty", "tot_sell_qty"]
_URL = "https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol={s}&expiry={e}"
_INFO = "https://www.nseindia.com/api/option-chain-contract-info?symbol={s}"

_thread: threading.Thread | None = None


def _dir() -> str:
    p = os.path.join(os.path.expanduser("~"), ".tradingagents", "options", "flow")
    os.makedirs(p, exist_ok=True)
    return p


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 "
                                    "Safari/537.36", "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9",
                      "Referer": "https://www.nseindia.com/option-chain"})
    try:
        s.get("https://www.nseindia.com/option-chain", timeout=10)
    except requests.RequestException:
        pass
    return s


def _expiries(s: requests.Session, d: date) -> list[date]:
    r = s.get(_INFO.format(s=SYMBOL), timeout=10)
    exps = sorted(datetime.strptime(x, "%d-%b-%Y").date() for x in r.json().get("expiryDates", []))
    exps = [e for e in exps if e >= d]
    return exps[:2] if exps and exps[0] == d else exps[:1]


def snapshot(s: requests.Session, now: datetime, expiries: list[date]) -> list[list]:
    rows = []
    for exp in expiries:
        r = s.get(_URL.format(s=SYMBOL, e=exp.strftime("%d-%b-%Y")), timeout=10)
        rec = r.json()["records"]
        spot = float(rec.get("underlyingValue") or 0)
        atm = round(spot / STEP) * STEP
        for row in rec["data"]:
            k = float(row.get("strikePrice", 0))
            if abs(k - atm) > WIDTH * STEP:
                continue
            for side in ("CE", "PE"):
                q = row.get(side)
                if not q:
                    continue
                rows.append([now.isoformat(timespec="seconds"), spot, exp.isoformat(), k, side,
                             q.get("lastPrice"), q.get("openInterest"), q.get("changeinOpenInterest"),
                             q.get("totalTradedVolume"), q.get("impliedVolatility"), q.get("buyPrice1"),
                             q.get("buyQuantity1"), q.get("sellPrice1"), q.get("sellQuantity1"),
                             q.get("totalBuyQuantity"), q.get("totalSellQuantity")])
    return rows


def _csv(d: date) -> str:
    return os.path.join(_dir(), f"{SYMBOL}-{d:%Y-%m-%d}.csv")


def _append(d: date, rows: list[list]) -> None:
    path = _csv(d)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(FIELDS)
        w.writerows(rows)


def compact() -> int:
    """CSV -> parquet for every finished day (not today before the close). Returns files compacted."""
    import pandas as pd
    n = 0
    now = datetime.now()
    for path in glob.glob(os.path.join(_dir(), f"{SYMBOL}-*.csv")):
        d = date.fromisoformat(os.path.basename(path)[len(SYMBOL) + 1:-4])
        if d == now.date() and now.time() < CLOSE:
            continue
        try:
            df = pd.read_csv(path, parse_dates=["ts"])
            df.to_parquet(path[:-4] + ".parquet", index=False)
            os.remove(path)
            n += 1
        except Exception as exc:
            logger.warning("flow compact failed for %s: %s", path, exc)
    return n


def _loop() -> None:
    s, s_made = None, 0.0
    exps: list[date] = []
    exps_day: date | None = None
    last_min = None
    while True:
        now = datetime.now()
        if now.weekday() >= 5 or now.time() >= CLOSE:
            return
        minute = now.replace(second=0, microsecond=0)
        if now.time() >= OPEN and minute != last_min:
            last_min = minute
            try:
                if s is None or _time.time() - s_made > 1800:     # fresh cookies every 30 min
                    s, s_made = _session(), _time.time()
                if exps_day != now.date() or not exps:
                    exps, exps_day = _expiries(s, now.date()), now.date()
                rows = snapshot(s, now, exps)
                if rows:
                    _append(now.date(), rows)
            except Exception as exc:
                logger.debug("flow snapshot failed: %s", exc)
                s = None
        _time.sleep(5)


def start() -> None:
    """Start the once-a-minute collector on a daemon thread (idempotent)."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _thread = threading.Thread(target=_loop, name="flow-collector", daemon=True)
    _thread.start()


def status() -> str:
    import pandas as pd
    files = sorted(glob.glob(os.path.join(_dir(), f"{SYMBOL}-*.*")))
    if not files:
        return "Order-flow / OI collection: no data yet (starts with the watcher in market hours)."
    days = sorted({os.path.basename(f)[len(SYMBOL) + 1:len(SYMBOL) + 11] for f in files})
    size = sum(os.path.getsize(f) for f in files) / 1e6
    last = files[-1]
    try:
        df = pd.read_parquet(last) if last.endswith(".parquet") else pd.read_csv(last)
        mins = df["ts"].nunique()
    except Exception:
        mins = "?"
    return (f"Order-flow / OI collection: {len(days)} day(s) ({days[0]} to {days[-1]}), {size:.1f} MB. "
            f"Last day: {mins} minute snapshots. Testable after ~3-6 months (no signals until then).")
