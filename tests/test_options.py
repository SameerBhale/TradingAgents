"""Offline tests for the index-option buying module (no network)."""

from datetime import date, datetime, time

import numpy as np
import pandas as pd
import pytest

from tradingagents.options import backtest as bt
from tradingagents.options import calendar as cal
from tradingagents.options import pricing
from tradingagents.options.strategies import emavwap, session_avg


def test_black_scholes_put_call_parity_and_iv_roundtrip():
    s, k, t, iv = 25000.0, 25000.0, 3 / 365, 0.14
    c, p = pricing.bs(s, k, t, iv, "CE"), pricing.bs(s, k, t, iv, "PE")
    parity = s * np.exp(-pricing.Q * t) - k * np.exp(-pricing.R * t)
    assert abs((c - p) - parity) < 1e-6
    assert abs(pricing.implied_vol(p, s, k, t, "PE") - iv) < 1e-4
    g = pricing.greeks(s, k, t, iv, "PE")
    assert -0.6 < g["delta"] < -0.4 and g["theta"] < 0


def test_theta_decays_toward_expiry():
    far = pricing.bs(25000, 25000, 5 / 365, 0.14, "PE")
    near = pricing.bs(25000, 25000, 1 / 365, 0.14, "PE")
    assert near < far


def test_noon_rule_switches_to_next_expiry(monkeypatch):
    monkeypatch.setattr(cal, "_cal", {"NIFTY": [date(2026, 12, 1), date(2026, 12, 8)]})
    assert bt.choose_expiry("NIFTY", datetime(2026, 12, 1, 11, 59)) == date(2026, 12, 1)
    assert bt.choose_expiry("NIFTY", datetime(2026, 12, 1, 12, 0)) == date(2026, 12, 8)
    assert bt.choose_expiry("NIFTY", datetime(2026, 11, 30, 14, 0)) == date(2026, 12, 1)


def test_session_average_resets_daily():
    idx = pd.date_range("2026-11-26 09:15", periods=3, freq="5min").append(
        pd.date_range("2026-11-27 09:15", periods=2, freq="5min"))
    df = pd.DataFrame({"high": [11, 12, 13, 21, 22], "low": [9, 10, 11, 19, 20], "close": [10, 11, 12, 20, 21],
                       "open": [10, 11, 12, 20, 21]}, index=idx)
    avg = session_avg(df)
    assert avg.iloc[3] == pytest.approx(20.0)        # new day starts fresh
    assert avg.iloc[2] == pytest.approx(11.0)


def _trend_day():
    """A flat morning then a steady 5-min decline: should give a bearish signal after the cross."""
    idx = pd.date_range("2026-11-27 09:15", "2026-11-27 15:25", freq="5min")
    n = len(idx)
    base = np.r_[np.full(15, 25000.0) + np.sin(np.arange(15)) * 3, 25000 - np.arange(1, n - 14) * 6.0]
    close = base[:n]
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame({"open": open_, "close": close, "high": np.maximum(open_, close) + 2,
                       "low": np.minimum(open_, close) - 2}, index=idx)
    return df


def test_emavwap_confirm_gives_a_put_with_stop_above():
    orders = emavwap(_trend_day(), "NIFTY", trail=True, confirm=True)
    puts = [o for o in orders if o.side == "PE"]
    assert puts, "a steady decline must produce a bearish signal"
    o = puts[0]
    assert o.stop > o.trigger and o.trail == "ema21" and not o.extra.get("market")


def test_charges_include_stt_on_sell():
    ch = bt.charges("NIFTY", 100 * 65, 120 * 65, date(2026, 1, 5))
    assert ch > 40   # two brokerages plus STT, exchange, GST, stamp


def test_journal_scores_two_halves(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tradingagents.options import journal

    monkeypatch.setattr(journal, "_path", lambda: str(tmp_path / "trades.json"))
    t = SimpleNamespace(symbol="NIFTY", side="PE", strike=22550, expiry=date(2026, 10, 27), grade="BEST",
                        trigger=22602.6, idx_stop=22677.2, state="CLOSED", entry=100.0, sl=80.0, target=140.0,
                        fill_ts=datetime(2026, 10, 23, 10, 1), source="model", quote={},
                        signal_ts=datetime(2026, 10, 23, 10, 0), key=lambda: "NIFTY-1000",
                        exits=[{"leg": "A", "premium": 140.0, "reason": "target", "ts": "x"},
                               {"leg": "B", "premium": 80.0, "reason": "stop", "ts": "y"}])
    journal.record(t, "optiontrade")
    res = journal._result(t)
    assert res["exit_avg"] == 110.0 and res["win"] and 5 < res["ret%"] < 10   # +10% less charges
    journal.feedback("NIFTY-1000", True, "took it")
    assert journal.load()["2026-10-23-NIFTY-1000"]["feedback"]["took"] is True


def test_notify_channels_and_html(monkeypatch):
    from tradingagents.options import notify

    monkeypatch.delenv("TA_OPTIONS_ALERTS", raising=False)
    monkeypatch.delenv("TA_TELEGRAM_BOT_TOKEN", raising=False)
    assert notify.channels() == ["email"]
    monkeypatch.setenv("TA_TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TA_TELEGRAM_CHAT_ID", "1")
    assert notify.channels() == ["telegram"]
    monkeypatch.setenv("TA_OPTIONS_ALERTS", "both")
    assert notify.channels() == ["telegram", "email"]
    assert notify._to_html("S", "**a** <b>") == "<b>S</b>\n\n<b>a</b> &lt;b&gt;"


def test_noon_update_once_and_only_without_trades(monkeypatch):
    from tradingagents.options import live

    monkeypatch.setattr(live, "today_1m", lambda key, d, now=None: pd.DataFrame({"open": [1.0]}))
    d, at = date(2026, 12, 1), datetime(2026, 12, 1, 12, 0, 10)
    st = {"sent": []}
    assert live._noon_update(d, datetime(2026, 12, 1, 11, 59), st, send=False) is None
    assert "No trade yet" in live._noon_update(d, at, st, send=False)
    assert live._noon_update(d, at, st, send=False) is None            # only once
    st2 = {"sent": ["NIFTY-1005:entry"]}
    assert live._noon_update(d, at, st2, send=False) is None           # a trade was given: no message


def test_bot_status_replies(tmp_path, monkeypatch):
    from tradingagents.options import bot, journal, live

    monkeypatch.setattr(journal, "_path", lambda: str(tmp_path / "trades.json"))
    monkeypatch.setattr(bot, "_dir", lambda: str(tmp_path))
    closed = bot.status_text("hi", now=datetime(2026, 12, 5, 20, 0))          # Saturday night
    assert closed.startswith("System ON. Market closed") and "Mon 07 Dec 09:15" in closed
    monkeypatch.setattr(live, "now_text", lambda: "")
    opened = bot.status_text("hi", now=datetime(2026, 12, 7, 10, 0))
    assert "NOT running" in opened and "No live option trade" in opened      # no heartbeat yet
    bot.heartbeat()
    monkeypatch.setattr(bot, "_last_beat", lambda: datetime(2026, 12, 7, 9, 59, 50))
    assert "checked 10s ago" in bot.status_text("hi", now=datetime(2026, 12, 7, 10, 0))


def _orb_day(d, path):
    """1-min bars 09:15-15:29 following `path` [(HH:MM, price), ...] (linear in between), +-2 point wicks."""
    idx = pd.date_range(datetime.combine(d, time(9, 15)), datetime.combine(d, time(15, 29)), freq="1min")
    knots = pd.Series({pd.Timestamp(datetime.combine(d, time.fromisoformat(k))): v for k, v in path})
    px = knots.reindex(idx.union(knots.index)).interpolate(method="time").reindex(idx)
    return pd.DataFrame({"open": px, "high": px + 2, "low": px - 2, "close": px}, index=idx)


def test_expiry_day_orb_buys_the_break_and_stops_on_the_other_side(monkeypatch):
    from tradingagents.options import live, orb

    d = date(2026, 12, 1)
    up = _orb_day(d, [("09:15", 26000), ("09:44", 26050), ("10:00", 26040), ("10:30", 26100), ("11:00", 25950),
                      ("15:29", 25900)])
    vix = pd.DataFrame({"open": 12.0, "high": 12.0, "low": 12.0, "close": 12.0}, index=up.index)
    monkeypatch.setattr(cal, "is_expiry_day", lambda s, on: s == "NIFTY")
    monkeypatch.setattr(orb, "choose_expiry", lambda s, when, rule="noon": d)
    monkeypatch.setattr(live, "today_1m", lambda key, day, now=None:
                        (vix if "VIX" in key else up)[lambda f: f.index + pd.Timedelta(minutes=1) <= (now or
                                                      pd.Timestamp.max)])
    early = orb.evaluate(d, now=datetime.combine(d, time(9, 50)), live_quote=False)
    assert len(early) == 1 and early[0].state == "ARMED" and early[0].rule == "ORB"
    assert "range" in orb.card(early[0]) and early[0].key().startswith("ORB-NIFTY")
    t = orb.evaluate(d, now=datetime.combine(d, time(15, 31)), live_quote=False)[0]
    H, L = 26052.0, 25998.0                              # 09:15-09:45 high / low incl. wicks
    assert t.side == "CE" and t.fill_spot == pytest.approx(H) and t.idx_stop == pytest.approx(L)
    assert t.idx_target == pytest.approx(H + 2 * (H - L))
    assert t.strike == 26050 and t.exits[0]["reason"] == "stop" and t.state == "CLOSED"
    assert "BUY: NIFTY 26,050 CE" in orb.card(t)


def test_orb_only_on_expiry_days(monkeypatch):
    from tradingagents.options import orb

    monkeypatch.setattr(cal, "is_expiry_day", lambda s, on: False)
    assert orb.evaluate(date(2026, 12, 2), now=datetime(2026, 12, 2, 15, 31), live_quote=False) == []


def test_orb_never_buys_an_otm_call_on_the_expiring_contract(monkeypatch):
    from tradingagents.options import orb

    d = date(2026, 12, 1)
    monkeypatch.setattr(cal, "is_expiry_day", lambda s, on: True)
    assert orb.strike_for("NIFTY", 26030.0, "CE", d, d) == 26000      # 26050 would be OTM: step down
    assert orb.strike_for("NIFTY", 26030.0, "PE", d, d) == 26050
