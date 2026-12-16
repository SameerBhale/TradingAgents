"""Live index-option alerts for the setup that passed the backtest (docs/OPTIONS.md).

THE RULE (intraday; signals on the index's own 5-minute chart; risk in OPTION premium points):
  1. Signal  : 9 EMA below 21 EMA and price below the session average (VWAP without volume), newly
               true on a red 5-min candle. Only each index's FIRST crossover signal of the day counts.
  2. Confirm : the next 5-min candle breaks the signal candle's low -> buy the PUT one strike OTM.
  3. Filters : fill between 10:00 and 13:00; India VIX above its 09:15 open (IV expanding);
               contract within 7 days of expiry; on expiry day the expiring contract only before
               12:00, the next expiry after 12:00.
  4. Risk    : stoploss 20 premium points on Nifty, 60 on Sensex (the same risk: Sensex moves ~3x the
               points), or the index closing back through the 21 EMA, whichever comes first.
  5. Target  : sell HALF at +2x the stop (Nifty +40 points); hold the rest until a 5-min close above
               the 21 EMA. Everything out by 15:15. Nothing overnight.
  6. One trade at a time, at most 3 a day (in practice 0-2: one per index).
Calls and Bank Nifty did not pass the backtest and are not alerted.

The live code calls the same strategy function the backtest used; `replay` runs any past day
minute by minute to prove the live engine and the backtest agree.
"""

from __future__ import annotations

import json
import logging
import os
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import pandas as pd
import requests

from tradingagents.options import calendar as cal
from tradingagents.options import pricing
from tradingagents.options.backtest import Variant, choose_expiry, option_price, pick_strike
from tradingagents.options.data import INDICES, VIX_KEY, _HIST, _HEADERS, _cache_dir, _frame, _get, bars, intraday
from tradingagents.options.strategies import emavwap

logger = logging.getLogger(__name__)

SYMBOLS = ("NIFTY", "SENSEX")
SIDES = ("PE",)
SETUP = "emavwap_trail_confirm"
STOP_PTS = {"NIFTY": 20.0, "SENSEX": 60.0}
TARGET_X = 2.0
MAX_TRADES_DAY = 3
RULE = Variant(strike="OTM1", expiry="noon", window=(time(10, 0), time(13, 0)), max_dte=7, chop_max=1,
               max_trades=1, half_r=2, vix_up_today=True)
SQUARE_OFF = time(15, 15)
OPEN, CLOSE = time(9, 15), time(15, 30)


def rule_for(symbol: str) -> Variant:
    """The backtest Variant for one index (premium stop differs by index)."""
    import copy
    v = copy.copy(RULE)
    v.prem_stop = STOP_PTS[symbol]
    v.prem_target = TARGET_X * STOP_PTS[symbol]
    return v


# ---------------------------------------------------------------- data
_day_cache: dict[tuple, pd.DataFrame] = {}


def _hist_1m(key: str, d: date) -> pd.DataFrame:
    from urllib.parse import quote
    k = (key, d)
    if k in _day_cache:
        return _day_cache[k]
    df = _frame(_get(_HIST.format(key=quote(key, safe=""), n=1, to=d.isoformat(), frm=d.isoformat())))
    if d < date.today():
        _day_cache[k] = df
    return df


def today_1m(key: str, d: date, now: datetime | None = None) -> pd.DataFrame:
    """1-minute bars for day d up to `now` (live: Upstox intraday; replay: the historical day)."""
    live = d == date.today() and now is None
    df = intraday(key, 1) if live else pd.DataFrame()
    if df.empty:
        df = _hist_1m(key, d)
    df = df[df.index.date == d] if len(df) else df
    if now is not None and len(df):
        df = df[df.index + pd.Timedelta(minutes=1) <= now]    # only completed minutes
    return df[["open", "high", "low", "close"]] if len(df) else df


def to_5m(df1: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    if df1.empty:
        return df1
    out = df1.resample("5min", origin="start_day", offset="15min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    last_min = df1.index[-1]
    return out[out.index + pd.Timedelta(minutes=5) <= last_min + pd.Timedelta(minutes=1)]   # completed only


_hist_cache: dict[tuple, pd.DataFrame] = {}


def history_5m(symbol: str, d: date) -> pd.DataFrame:
    """Previous ~10 sessions of 5-min bars (warms up the EMAs exactly as the backtest saw them)."""
    k = (symbol, d)
    if k not in _hist_cache:
        df = bars(INDICES[symbol]["key"], d - timedelta(days=20), d - timedelta(days=1))
        if not len(df):
            return df          # a failed fetch (e.g. no internet at 09:14) must not stick for the whole day
        _hist_cache[k] = df[["open", "high", "low", "close"]]
    return _hist_cache[k]


# ---------------------------------------------------------------- option chain (NSE)
_nse = None


def _nse_session() -> requests.Session:
    global _nse
    if _nse is None:
        _nse = requests.Session()
        _nse.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                           "Chrome/124.0 Safari/537.36", "Accept": "*/*",
                             "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/option-chain"})
        try:
            _nse.get("https://www.nseindia.com/option-chain", timeout=15)
        except requests.RequestException:
            pass
    return _nse


def nse_expiries(symbol: str) -> list[date]:
    try:
        r = _nse_session().get(f"https://www.nseindia.com/api/option-chain-contract-info?symbol={symbol}", timeout=15)
        return [datetime.strptime(x, "%d-%b-%Y").date() for x in r.json().get("expiryDates", [])]
    except Exception:
        return []


def nse_quote(symbol: str, expiry: date, strike: float, kind: str) -> dict | None:
    """Live LTP / bid / ask / IV / OI for one NSE index option from NSE's option-chain page."""
    if INDICES[symbol]["exchange"] != "NSE":
        return None
    try:
        url = (f"https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol={symbol}"
               f"&expiry={expiry.strftime('%d-%b-%Y')}")
        r = _nse_session().get(url, timeout=15)
        for row in r.json()["records"]["data"]:
            if float(row.get("strikePrice", 0)) == float(strike) and row.get(kind):
                q = row[kind]
                return {"ltp": q.get("lastPrice"), "bid": q.get("buyPrice1"), "ask": q.get("sellPrice1"),
                        "iv": q.get("impliedVolatility"), "oi": q.get("openInterest"), "source": "NSE option chain"}
    except Exception as exc:
        logger.warning("NSE option chain failed: %s", exc)
    return None


# ---------------------------------------------------------------- the engine
@dataclass
class Trade:
    symbol: str
    side: str
    state: str                       # ARMED, ACTIVE, HALF_BOOKED, TRAILED, CLOSED, CANCELLED
    signal_ts: datetime
    trigger: float                   # index level that triggers the buy
    idx_stop: float                  # index level (21 EMA) that also stops the trade
    expiry: date | None = None
    strike: float | None = None
    fill_ts: datetime | None = None
    fill_spot: float | None = None
    entry: float | None = None       # option premium paid (live ask / LTP, else model)
    sl: float | None = None          # premium stoploss
    target: float | None = None      # premium target for the first half
    events: list = field(default_factory=list)   # (key, ts, text)
    note: str = ""
    quote: dict = field(default_factory=dict)
    source: str = ""
    vix: tuple = ()
    grade: str = "GOOD"
    rv5: float | None = None
    exits: list = field(default_factory=list)    # [{"leg", "premium", "reason", "ts"}] for the journal

    def key(self) -> str:
        return f"{self.symbol}-{self.signal_ts:%H%M}"


def _vix_at(vix1: pd.DataFrame, at) -> tuple[float, float]:
    if vix1.empty:
        return float("nan"), float("nan")
    day_open = float(vix1["open"].iloc[0])
    upto = vix1[vix1.index <= pd.Timestamp(at)]
    return (float(upto["close"].iloc[-1]) if len(upto) else day_open), day_open


def _pricer(symbol: str, side: str, strike: float, expiry: date, vix1: pd.DataFrame, anchor: float = 1.0):
    def price(spot: float, when) -> float:
        v, _ = _vix_at(vix1, when)
        w = pd.Timestamp(when).to_pydatetime()
        return anchor * option_price(symbol, spot, strike, side, w, expiry, v)
    return price


def _rv5(five: pd.DataFrame, d: date) -> float | None:
    """Realized volatility of the last 5 sessions (annualized %), known before today's open."""
    import numpy as np
    closes = five["close"].groupby(five.index.date).last()
    closes = closes[closes.index < d]
    if len(closes) < 6:
        return None
    return float(np.log(closes).diff().tail(5).std() * np.sqrt(252) * 100)


def _grade(t: "Trade", five: pd.DataFrame, vix1: pd.DataFrame, d: date) -> None:
    """Thorp's test as a label (not a filter: 51 trades only): BEST when the index has recently moved more
    than options price in (5-day realized vol above India VIX), else GOOD."""
    t.rv5 = _rv5(five, d)
    hist_vix = bars(VIX_KEY, d - timedelta(days=10), d - timedelta(days=1))
    prev_vix = float(hist_vix["close"].iloc[-1]) if len(hist_vix) else None
    t.grade = "BEST" if (t.rv5 and prev_vix and t.rv5 > prev_vix) else "GOOD"


def _round(x: float) -> float:
    return round(round(x / 0.05) * 0.05, 2)


# ---------------------------------------------------------------- live ticks (seconds, not minutes)
_ticks: dict[str, dict] = {}     # name -> {"minute": Timestamp, "open", "high", "low", "close"}


def _fetch_ticks() -> dict[str, float]:
    """Latest index prints: NSE (Nifty 50, India VIX) and BSE (Sensex). Missing ones are left out."""
    out = {}
    try:
        r = _nse_session().get("https://www.nseindia.com/api/allIndices", timeout=8)
        for x in r.json().get("data", []):
            if x.get("index") == "NIFTY 50":
                out["NIFTY"] = float(x["last"])
            elif x.get("index") == "INDIA VIX":
                out["VIX"] = float(x["last"])
    except Exception as exc:
        logger.debug("NSE ticks failed: %s", exc)
    try:
        r = requests.get("https://api.bseindia.com/BseIndiaAPI/api/getScripHeaderData/w?Debtflag=&scripcode=1"
                         "&seriesid=", headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bseindia.com/"},
                         timeout=8)
        out["SENSEX"] = float(str(r.json()["CurrRate"]["LTP"]).replace(",", ""))
    except Exception as exc:
        logger.debug("BSE tick failed: %s", exc)
    return out


def _with_tick(df: pd.DataFrame, name: str, clock: datetime) -> pd.DataFrame:
    """Merge the ticks seen in the current minute (across 15-second polls) into a forming 1-min bar, so a
    trigger or stop is caught within seconds instead of at the minute's close."""
    tk = _ticks.get(name)
    minute = pd.Timestamp(clock).floor("min")
    if not tk or tk["minute"] != minute:
        return df
    bar = pd.DataFrame({"open": [tk["open"]], "high": [tk["high"]], "low": [tk["low"]], "close": [tk["close"]]},
                       index=pd.DatetimeIndex([minute]))
    if len(df) and minute in df.index:
        row = df.loc[minute]
        bar.loc[minute, "open"] = row["open"]
        bar.loc[minute, "high"] = max(row["high"], tk["high"])
        bar.loc[minute, "low"] = min(row["low"], tk["low"])
        df = df.drop(index=minute)
    return pd.concat([df, bar]).sort_index()


def poll_ticks(clock: datetime | None = None) -> None:
    clock = clock or datetime.now()
    minute = pd.Timestamp(clock).floor("min")
    for name, px in _fetch_ticks().items():
        tk = _ticks.get(name)
        if not tk or tk["minute"] != minute:
            _ticks[name] = {"minute": minute, "open": px, "high": px, "low": px, "close": px}
        else:
            tk.update(high=max(tk["high"], px), low=min(tk["low"], px), close=px)


def evaluate(d: date, now: datetime | None = None, live_quote: bool = True) -> list[Trade]:
    """Every trade of day d for the rule, from the bars available up to `now` (None = live)."""
    live = now is None and d == date.today()
    clock = now or datetime.now()
    vix1 = today_1m(VIX_KEY, d, now)
    if live:
        vix1 = _with_tick(vix1, "VIX", clock)
    cands = []
    for sym in SYMBOLS:
        one = today_1m(INDICES[sym]["key"], d, now)
        if live:
            one = _with_tick(one, sym, clock)
        if one.empty:
            continue
        done = one[one.index + pd.Timedelta(minutes=1) <= pd.Timestamp(clock)]   # signals: completed minutes only
        five = pd.concat([history_5m(sym, d), to_5m(done)])
        five = five[~five.index.duplicated(keep="last")]
        orders = [o for o in emavwap(five, sym, trail=True, confirm=True) if o.signal_ts.date() == d]
        if orders and orders[0].side in SIDES:          # chop rule: the index's first signal only
            cands.append((sym, orders[0], one, five))

    def _rank(c):
        exp = choose_expiry(c[0], c[1].signal_ts, RULE.expiry)
        dte = (cal.expiry_dt(exp) - c[1].signal_ts).total_seconds() if exp else 1e12
        return (c[1].signal_ts, dte, SYMBOLS.index(c[0]))
    cands.sort(key=_rank)

    trades: list[Trade] = []
    busy_until: datetime | None = None
    count = 0
    for sym, o, one, five in cands:
        t = Trade(sym, o.side, "ARMED", o.signal_ts, round(o.trigger, 2), round(o.stop, 2), note=o.note)
        latest = min(one.index[-1] + pd.Timedelta(minutes=1), pd.Timestamp(clock))
        free = (busy_until is None or busy_until <= o.signal_ts) and count < MAX_TRADES_DAY
        window = one[(one.index >= o.signal_ts) & (one.index < o.expires)]
        hit = window[window["low"] <= o.trigger]
        if hit.empty:
            vnow, vopen = _vix_at(vix1, o.signal_ts)
            exp = choose_expiry(sym, o.signal_ts, RULE.expiry)
            if not (free and RULE.window[0] <= o.signal_ts.time() < RULE.window[1] and vnow > vopen and exp and
                    (cal.expiry_dt(exp) - o.signal_ts).total_seconds() / 86400 <= RULE.max_dte):
                continue
            t.expiry, t.strike, t.vix = exp, pick_strike(sym, o.trigger, o.side, RULE.strike), (vnow, vopen)
            est = _pricer(sym, o.side, t.strike, exp, vix1)(o.trigger, latest)
            t.entry = _round(est)
            t.sl, t.target = _round(max(est - STOP_PTS[sym], 0.05)), _round(est + TARGET_X * STOP_PTS[sym])
            t.source = "estimate at the trigger"
            _grade(t, five, vix1, d)
            t.events.append(("armed", o.signal_ts, "armed"))
            if latest >= o.expires:
                t.state = "CANCELLED"
                t.events.append(("cancel", o.expires, f"{sym} did not break {o.trigger:,.2f} in time: no trade"))
            trades.append(t)
            continue
        f_ts = hit.index[0]
        f_spot = min(o.trigger, float(hit.iloc[0]["open"]))
        vnow, vopen = _vix_at(vix1, f_ts)
        exp = choose_expiry(sym, f_ts.to_pydatetime(), RULE.expiry)
        free = (busy_until is None or busy_until <= f_ts.to_pydatetime()) and count < MAX_TRADES_DAY
        if not free or not (RULE.window[0] <= f_ts.floor("5min").time() < RULE.window[1]) or not vnow > vopen \
                or exp is None or (cal.expiry_dt(exp) - f_ts).total_seconds() / 86400 > RULE.max_dte \
                or f_spot >= o.stop:
            continue                          # filtered out exactly as the backtest skips it
        count += 1
        t.state, t.fill_ts, t.fill_spot, t.expiry, t.vix = "ACTIVE", f_ts.to_pydatetime(), round(f_spot, 2), exp, \
            (vnow, vopen)
        t.strike = pick_strike(sym, f_spot, o.side, RULE.strike)
        model_entry = _pricer(sym, o.side, t.strike, exp, vix1)(f_spot, f_ts)
        q = nse_quote(sym, exp, t.strike, o.side) if (live_quote and now is None) else None
        live_px = (q.get("ask") or q.get("ltp")) if q else None
        entry = float(live_px) if live_px else model_entry
        t.quote, t.source = (q or {}), ("NSE option chain" if live_px else "model estimate")
        t.entry = _round(entry)
        t.sl = _round(max(entry - STOP_PTS[sym], 0.05))
        t.target = _round(entry + TARGET_X * STOP_PTS[sym])
        t.events.append(("entry", f_ts, "entry"))
        _grade(t, five, vix1, d)
        anchor = entry / model_entry if model_entry > 0 else 1.0
        exit_ts = _manage(t, one, five, _pricer(sym, o.side, t.strike, exp, vix1, anchor))
        busy_until = exit_ts if exit_ts is not None else datetime.max
        trades.append(t)
    return trades


def _manage(t: Trade, one: pd.DataFrame, five: pd.DataFrame, price) -> datetime | None:
    """Minute by minute after the fill, exactly as backtested: the premium (priced at each minute's worst
    and best index print, theta included) against the stop / target, the index 21-EMA stop, the trailing
    half on 5-min closes, 15:15. Returns the close time, or None while the trade is still open."""
    e21 = five["close"].ewm(span=21, adjust=False).mean()
    a_open = b_open = True
    pend_trail = False
    for ts, b in one[one.index >= pd.Timestamp(t.fill_ts)].iterrows():
        end = ts + pd.Timedelta(minutes=1)
        if ts.time() >= SQUARE_OFF:
            px = price(float(b["open"]), ts)
            for leg, op in (("A", a_open), ("B", b_open)):
                if op:
                    t.exits.append({"leg": leg, "premium": round(px, 2), "reason": "15:15", "ts": ts})
            t.events.append(("squareoff", ts, f"15:15: sell {'everything' if a_open and b_open else 'the rest'} "
                                              f"(about {px:.1f})"))
            t.state = "CLOSED"
            return ts.to_pydatetime()
        p_adv = price(float(b["high"]), ts + pd.Timedelta(seconds=30))
        p_fav = price(float(b["low"]), ts + pd.Timedelta(seconds=30))
        if p_adv <= t.sl or b["high"] >= t.idx_stop:
            why = f"premium fell to the stoploss {t.sl:.2f}" if p_adv <= t.sl else \
                f"{t.symbol} went back above {t.idx_stop:,.2f} (21 EMA)"
            spx = t.sl if p_adv <= t.sl else price(t.idx_stop, ts)
            for leg, op in (("A", a_open), ("B", b_open)):
                if op:
                    t.exits.append({"leg": leg, "premium": round(max(spx, 0.05), 2), "reason": "stop", "ts": ts})
            t.events.append(("stop", ts, f"STOP: {why}: sell {'everything' if a_open and b_open else 'the rest'}"))
            t.state = "CLOSED"
            return ts.to_pydatetime()
        if a_open and p_fav >= t.target:
            a_open = False
            t.exits.append({"leg": "A", "premium": t.target, "reason": "target", "ts": ts})
            t.events.append(("half", ts, f"TARGET {t.target:.2f} reached: sell HALF"
                                         + (", hold the rest" if b_open else " (trade closed)")))
            t.state = "HALF_BOOKED" if b_open else "CLOSED"
            if not b_open:
                return ts.to_pydatetime()
        if pend_trail and b_open:
            pend_trail = False
        if b_open and end.minute % 5 == 0:
            k = end - pd.Timedelta(minutes=5)
            if k in e21.index and k >= pd.Timestamp(t.fill_ts).floor("5min") and five.loc[k, "close"] > e21[k]:
                b_open = False
                px = price(float(five.loc[k, "close"]), end)
                t.exits.append({"leg": "B", "premium": round(px, 2), "reason": "trail", "ts": end})
                t.events.append(("trail", end, f"move over ({t.symbol} 5-min close {five.loc[k, 'close']:,.2f} above "
                                               f"the 21 EMA {e21[k]:,.2f}): sell the "
                                               f"{'rest' if not a_open else 'trailing half'} (about {px:.1f})"
                                               + ("" if not a_open else f"; the other half keeps SL {t.sl:.2f} and "
                                                  f"target {t.target:.2f}")))
                t.state = "TRAILED" if a_open else "CLOSED"
                if not a_open:
                    return end.to_pydatetime()
    return None


# ---------------------------------------------------------------- text
def contract(t: Trade) -> str:
    return f"{t.symbol} {t.strike:,.0f} {t.side}" if t.strike else t.symbol


def card(t: Trade) -> str:
    """The trade in the user's format: Buy / Price / Stoploss / Target, then why and tips."""
    stop_pts = STOP_PTS[t.symbol]
    hi = _round(t.entry + max(2.0, 0.03 * t.entry))
    exp_txt = f"{t.expiry:%d %b}" + (" (expires TODAY)" if t.expiry == t.signal_ts.date() else "")
    head = "GET READY" if t.state == "ARMED" else "BUY"
    lines = [f"**{head}: {contract(t)}**  (expiry {exp_txt}, 1 strike OTM)",
             f"Setup: **{SETUP_LABEL}** - the main put rule (strongest backtest: PF 2.6 / 4.8)."]
    if t.state == "ARMED":
        lines.append(f"Add to watchlist now: **{t.symbol} {t.expiry:%d %b} {t.strike:.0f} {t.side}** "
                     f"(search \"{t.symbol} {t.strike:.0f} {t.side}\" and pick the {t.expiry:%d %b} expiry)")
        lines.append(f"Buy only if {t.symbol} falls below **{t.trigger:,.2f}** before "
                     f"{t.signal_ts + timedelta(minutes=5):%H:%M}. You will get a BUY alert when it does.")
        lines.append(f"Price: about {t.entry:.2f} (estimate)")
    else:
        lines.append(f"Price: **{t.entry:.2f} - {hi:.2f}**  (do not pay more than {hi:.2f})")
    if t.entry - stop_pts <= 0.05:
        lines.append(f"Stoploss: the whole premium is less than {stop_pts:.0f} points, so the most you can lose is "
                     f"{t.entry:.2f}; exit if {t.symbol} goes back above {t.idx_stop:,.2f}")
    else:
        lines.append(f"Stoploss: **{t.sl:.2f}**  ({stop_pts:.0f} points)")
    lines.append(f"Target: **{t.target:.2f}+**  (sell half at {t.target:.2f}; hold the rest while the fall continues)")
    vnow, vopen = t.vix or (float("nan"), float("nan"))
    if t.grade == "BEST":
        lines.append(f"Bonus: {t.symbol} moved more in the last 5 days ({t.rv5:.1f}% vol) than India VIX "
                     f"prices in: options are cheap.")
    confirm = "a break below {:,.2f} will confirm it" if t.state == "ARMED" else "the break below {:,.2f} confirmed it"
    lines.append(f"Why: {t.symbol} 5-min chart turned down (9 EMA below 21 EMA, price below VWAP); "
                 f"{confirm.format(t.trigger)}; India VIX rising ({vnow:.2f} vs {vopen:.2f} at open).")
    lot = {"NIFTY": 65, "SENSEX": 20}[t.symbol]
    tips = [f"Place the stoploss order in your broker right after you buy. Risk is about Rs "
            f"{stop_pts * lot:,.0f} per lot: keep it within 1-2% of your trading capital."]
    if t.expiry == t.signal_ts.date():
        tips.append("Expiring today: premium moves and decays fast, take the target when it comes.")
    if t.symbol == "SENSEX":
        tips.append("Sensex price is an estimate (BSE blocks live data): use your broker's price, keep the same "
                    f"{stop_pts:.0f}-point stop and +{TARGET_X * stop_pts:.0f} target.")
    elif t.quote and t.quote.get("bid") and t.quote.get("ask"):
        spread = float(t.quote["ask"]) - float(t.quote["bid"])
        if spread > 1.0:
            tips.append(f"Bid-ask gap is {spread:.2f}: use a limit order.")
    tips.append(f"Exit early if {t.symbol} goes back above {t.idx_stop:,.2f}. Everything out by 15:15.")
    lines.append("Tips: " + " ".join(tips))
    if t.source:
        lines.append(f"(Price source: {t.source}.)")
    for k, ts, txt in t.events:
        if k in ("half", "stop", "trail", "squareoff", "cancel"):
            lines.append(f"- {pd.Timestamp(ts):%H:%M} {txt}")
    return "\n".join(lines)


SETUP_LABEL = "BEST SETUP"   # Telegram tag for the main put rule; pullback15 alerts say "OK SETUP"

EVENT_SUBJECT = {"armed": "GET READY", "entry": "BUY", "half": "SELL HALF", "stop": "STOPLOSS",
                 "trail": "SELL REST", "squareoff": "SQUARE OFF", "cancel": "CANCELLED"}


# ---------------------------------------------------------------- state, log, watch
def _dir() -> str:
    p = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(p, exist_ok=True)
    return p


def _state(d: date) -> dict:
    path = os.path.join(_dir(), f"sent-{d:%Y-%m-%d}.json")
    return json.load(open(path)) if os.path.exists(path) else {"sent": [], "entries": {}}


def _save_state(d: date, st: dict) -> None:
    json.dump(st, open(os.path.join(_dir(), f"sent-{d:%Y-%m-%d}.json"), "w"), indent=1)


def _log_call(t: Trade, event: str) -> None:
    """Every alert with the premium seen at that moment: the live record that checks the backtest."""
    rec = {"date": t.signal_ts.date().isoformat(), "contract": contract(t), "expiry": str(t.expiry), "event": event,
           "at": datetime.now().isoformat(timespec="seconds"), "entry": t.entry, "sl": t.sl, "target": t.target,
           "trigger": t.trigger}
    if event != "entry" and INDICES[t.symbol]["exchange"] == "NSE" and t.expiry:
        q = nse_quote(t.symbol, t.expiry, t.strike, t.side)
        rec["premium_now"] = q.get("ltp") if q else None
    with open(os.path.join(_dir(), "calls.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


def is_market_time(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    return now.weekday() < 5 and OPEN <= now.time() < CLOSE


def cycle(send: bool = True) -> list[str]:
    """One check: email every new event (only during market hours). Returns the messages."""
    now = datetime.now()
    if not is_market_time(now):
        return []
    d = now.date()
    st = _state(d)
    msgs = []
    poll_ticks(now)
    from tradingagents.options import guard
    halted = guard.paused()             # pause rules (guard.py): no new entries; open trades' exits still go out
    for t in evaluate(d):
        k_entry = t.key()
        if t.fill_ts and k_entry in st.get("entries", {}):   # keep the levels sent in the BUY alert
            e = st["entries"][k_entry]
            t.entry, t.sl, t.target = e["entry"], e["sl"], e["target"]
        for k, ts, _ in t.events:
            ev_id = f"{t.key()}:{k}"
            if ev_id in st["sent"]:
                continue
            if halted and k in ("armed", "entry") and k_entry not in st.get("entries", {}):
                continue
            subject = f"[Option] {SETUP_LABEL} | {EVENT_SUBJECT.get(k, k)}: {contract(t)}" + \
                (f" ({t.expiry:%d %b} expiry)" if t.expiry else "")
            if k == "entry":
                subject += f" @ {t.entry:.2f}, SL {t.sl:.2f}, T {t.target:.2f}"
            body = card(t) + "\n\nIntraday only. Not investment advice; you place every order."
            if send:
                from tradingagents.options.notify import send as notify
                try:
                    notify(subject, body)
                except Exception as exc:
                    logger.warning("alert failed: %s", exc)
                    continue
            st["sent"].append(ev_id)
            if k in ("armed", "entry"):
                try:
                    from tradingagents.options import journal
                    journal.record(t, "alert")
                except Exception as exc:
                    logger.warning("journal failed: %s", exc)
            if k == "entry":
                st.setdefault("entries", {})[k_entry] = {"entry": t.entry, "sl": t.sl, "target": t.target}
            if k != "armed":
                _log_call(t, k)
            msgs.append(f"{subject}\n{body}")
    noon = _noon_update(d, now, st, send)
    if noon:
        msgs.append(noon)
    _save_state(d, st)
    return msgs


NOON = time(12, 0)


def _noon_update(d: date, now: datetime, st: dict, send: bool) -> str | None:
    """Once a day at 12:00: if no BUY has been sent yet, say so (silent on holidays: no data)."""
    if now.time() < NOON or st.get("noon_sent"):
        return None
    if any(x.endswith(":entry") for x in st["sent"]):
        st["noon_sent"] = "had a trade"
        return None
    if today_1m(INDICES["NIFTY"]["key"], d).empty:      # holiday / no data: stay quiet
        return None
    subject = "[Option] No trade yet today"
    body = (f"12:00 update: no option trade so far today ({d:%a %d %b}). The setup did not appear on Nifty or "
            f"Sensex. New entries are allowed until 13:00; you will get an alert if one comes. If nothing by 13:00, "
            f"today is a no-trade day: no setup, no trade.")
    if send:
        from tradingagents.options.notify import send as notify
        try:
            notify(subject, body)
        except Exception as exc:
            logger.warning("noon update failed: %s", exc)
            return None
    st["noon_sent"] = now.isoformat(timespec="seconds")
    return subject + "\n" + body


def watch(every_sec: int = 15, send: bool = True) -> None:
    """Run 09:15-15:30 (Task Scheduler starts it at 09:14), checking every `every_sec` seconds."""
    gap_start: datetime | None = None
    while True:
        now = datetime.now()
        try:
            from tradingagents.options.bot import heartbeat
            heartbeat()
        except Exception:
            pass
        if now.weekday() >= 5 or now.time() >= CLOSE:
            try:
                from tradingagents.options import journal
                _time.sleep(90) if now.weekday() < 5 and now.time() < time(15, 31) else None
                journal.settle()
            except Exception as exc:
                logger.warning("journal settle failed: %s", exc)
            try:
                from tradingagents.options import guard
                guard.check(send)
            except Exception as exc:
                logger.warning("guard check failed: %s", exc)
            return
        if now.time() >= OPEN:
            try:
                for m in cycle(send):
                    print(m.splitlines()[0], flush=True)
            except Exception as exc:          # a data hiccup must not kill the day's watcher
                logger.warning("cycle failed: %s", exc)
            try:                              # second rule: NIFTY 15-min pullback put (own module and state);
                # off unless TA_OPTIONS_PULLBACK15=1: it failed the 5% premium stress, and only the main put
                # rule passed the algo desk (D-004, 2026-12-16)
                if os.getenv("TA_OPTIONS_PULLBACK15", "0") != "1":
                    raise _Skip
                from tradingagents.options import pullback15
                for m in pullback15.cycle(send):
                    print(m.splitlines()[0], flush=True)
            except _Skip:
                pass
            except Exception as exc:
                logger.warning("pullback15 cycle failed: %s", exc)
            gap_start = _gap_notice(gap_start, send)
        _time.sleep(every_sec)


class _Skip(Exception):
    pass


GAP_NOTICE_SEC = 60


def _gap_notice(gap_start: datetime | None, send: bool) -> datetime | None:
    """Track internet drops: once the connection is back after a gap of a minute or more, send one message
    saying when alerts were paused, so a setup in that window is not silently missed."""
    from tradingagents.options import data
    if data.offline_since is not None:
        return gap_start or data.offline_since
    if gap_start is None:
        return None
    back = datetime.now()
    if (back - gap_start).total_seconds() >= GAP_NOTICE_SEC:
        subject = f"[Option] NO INTERNET {gap_start:%H:%M}-{back:%H:%M}: alerts were paused"
        body = (f"The watcher could not reach the market data from {gap_start:%H:%M} to {back:%H:%M}. "
                "It is running again. A setup that came up in that window is sent now, late: check the "
                "chart before acting on it.")
        print(subject, flush=True)
        if send:
            try:
                from tradingagents.options.notify import send as notify
                notify(subject, body)
            except Exception as exc:
                logger.warning("gap notice failed: %s", exc)
    return None


def now_text() -> str:
    """For /optiontrade: today's armed / open trades, or an empty string when there are none."""
    now = datetime.now()
    if not is_market_time(now):
        return ""
    st = _state(now.date())
    out = []
    poll_ticks(now)
    for t in evaluate(now.date()):
        if t.state not in ("ARMED", "ACTIVE", "HALF_BOOKED", "TRAILED"):
            continue
        e = st.get("entries", {}).get(t.key())
        if e:
            t.entry, t.sl, t.target = e["entry"], e["sl"], e["target"]
        try:
            from tradingagents.options import journal
            journal.record(t, "optiontrade")
        except Exception as exc:
            logger.warning("journal failed: %s", exc)
        out.append(card(t))
    return "\n\n".join(out)


def replay(d: date, step_min: int = 1) -> list[str]:
    """Run day d minute by minute as if live (no mail, model premiums); returns each new event."""
    seen, out = set(), []
    t0 = datetime.combine(d, OPEN) + timedelta(minutes=step_min)
    while t0.time() <= CLOSE:
        for t in evaluate(d, now=t0, live_quote=False):
            for k, ts, txt in t.events:
                if (t.key(), k) not in seen:
                    seen.add((t.key(), k))
                    lvl = f"price {t.entry:.2f} SL {t.sl:.2f} T {t.target:.2f}" if t.entry else ""
                    out.append(f"{t0:%H:%M} {EVENT_SUBJECT.get(k, k):10s} {contract(t)} exp {t.expiry:%d %b} | "
                               f"{lvl} | {txt}")
        t0 += timedelta(minutes=step_min)
    return out
