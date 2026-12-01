# Intraday index option buying: research and the two live rules

`tradingagents options ...` and `/optiontrade`. Separate from the swing / value / multibagger code.
Buying only (no selling), intraday only, Nifty 50 and Sensex. Two rules are live (user's decision, 2 Dec 2026):
the put rule below and the expiry-day ORB (next section). Nothing else is alerted.

## Live rule 1: the put rule

Signals on the index's own 5-minute chart; risk managed in option premium points.

| Step | Rule |
|---|---|
| Signal | 9 EMA below 21 EMA **and** price below the session average (VWAP without volume: an index has none), newly true on a red candle. Only each index's **first** crossover signal of the day counts; a second one means a choppy day. |
| Confirm | The next candle breaks the signal candle's low (the user's "confirmation candle"). |
| Buy | The **put one strike OTM** (tested best: OTM 2.60 / 4.81 vs ATM 2.05 / 3.33 vs ITM 1.74 / 2.56). Contract within 7 days of expiry. **Fixed rule: on expiry day the expiring contract only before 12:00; after 12:00 always the next expiry.** |
| Filters | Fill between 10:00 and 13:00. India VIX above its 09:15 open (IV expanding). |
| Stoploss | **20 premium points on Nifty, 60 on Sensex** (same risk: Sensex moves about 3x the points; a 20-point Sensex stop lost in every test), or the index going back above the 21 EMA. If the premium is under 20, the premium itself is the most you can lose. |
| Target | Sell **half at +2x the stop** (Nifty +40, Sensex +120); hold the rest until a 5-min close above the 21 EMA. Everything out by 15:15. |
| Frequency | One trade at a time, at most 3 a day. Trades usually run for hours, so in practice about 1 a day on signal days, about 30 a year; many days have none. |
| Grade | BEST when the index's 5-day realized volatility is above India VIX (Thorp: options cheap against recent moves; 4.60 / 5.64 vs 1.67 / 4.75, but only 51 trades, so a label, not a filter), else GOOD. |
| Size | Risk per lot is about Rs 1,300 (Nifty 20 x 65) or Rs 1,200 (Sensex 60 x 20). Keep it within 1-2% of trading capital per trade (full Kelly from these stats is 22-45%: far too aggressive). |

## Backtest (one trade at a time, all costs)

Data: Upstox 5-minute index and India VIX bars (Jan 2022 - Nov 2026). Option premiums are priced
on every bar at the bar's worst and best index print with Black-Scholes on the real time left to the
15:30 expiry bell (theta), IV = India VIX x a ratio fitted per index and days-to-expiry on 8,000+
official NSE / BSE bhavcopy closes (checked on real OTM puts too: median error +2% Nifty, +4%
Sensex). Costs: Rs 20 brokerage per order, STT, exchange, GST, stamp, SEBI, and 0.75% slippage per
side (min 0.5 point). A bar touching both stop and target counts as the stop.

| Period | Trades | Win % | Avg / trade | Profit factor | Longest losing run |
|---|---|---|---|---|---|
| 2022-24 (develop) | 79 | 41% | +31% of premium | 2.60 | 6 |
| 2025-26 (unseen) | 61 | 53% | +51% of premium | 4.81 | 4 |

By year (profit factor): 2022 3.06, 2023 **1.13**, 2024 4.67, 2025 5.63, 2026 4.20.

Stress: double slippage 2.12 / 4.04; premiums 5% worse than the model at entry and exit 1.78 / 3.15;
**10% worse on both 1.25 / 2.11**.

Live check: `tradingagents options replay <date>` runs a day minute by minute through the live
engine; replays of Sep-Nov 2026 matched the backtest's trades.

**Honest caveats.** About 30 variants were tried to reach this rule (stops, strikes, filters), which
flatters the result: expect live results clearly below the table. Most of the profit comes from a few
big winners; runs of 4-6 losers are normal. A scoring bug (duplicate rows when combining Nifty and
Sensex) was found by the replay check and fixed before these numbers. `options log` records the real
NSE premium at every alert so the live record can confirm or reject the backtest.

### Earlier version (index stop, superseded)

Stop on the index's 21 EMA, ATM put, 10:00-12:00, one trade a day: 2.30 / 3.99. Replaced because the
premium-point stop is tighter, easier to place as a broker order, and tested better.

## Live rule 2: expiry-day opening-range breakout (ORB), from 2 Dec 2026

`tradingagents/options/orb.py`; alerted by the same watcher, recorded in the same journal (rule "ORB").

| Step | Rule |
|---|---|
| Day | Only on the index's own weekly **expiry day** (Nifty Tuesday, Sensex Thursday; holiday shifts from the exchange calendar). |
| Range | High and low of 09:15-09:45 (1-minute index prints). GET READY alert at 09:45 with both levels. |
| Entry | First **fresh** break of either side between 10:00 and 13:00 (the minute before was inside the range): above -> **ATM CALL**, below -> **ATM PUT**. A call is never out of the money on the expiring contract. Noon rule: the expiring contract before 12:00, the next expiry after 12:00. One minute breaking both sides = no trade. |
| Stoploss | The other side of the range (index level). |
| Target | 2x the risk in index points; else everything out at 15:15. A minute touching both counts as the stop. |
| Frequency | One trade per index per expiry day (~85 a year for both indices). Runs alongside the put rule. |
| Size | The stop is wide on expiry day: the premium can fall 70-90% before it hits, so the risk is most of the premium paid. Size it so the whole premium is within 1-2% of capital. |

Backtest (1-minute bars Jan 2022 - Nov 2026, same pricing, slippage and charges as the put rule):

| Year | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|
| Trades | 45 | 44 | 83 | 93 | 85 |
| Profit factor | 1.92 | 1.91 | 1.87 | 1.51 | 1.75 |

~41% winners; the top 5 wins are only 11% of the gains (not a few lucky trades). Premiums 5% worse at entry
and exit: 1.59 (2022-24) / 1.36 (2025-26). The same ORB on non-expiry days fails (1.23 / 1.11, stressed
0.58 / 0.62), and so does every ORB variant over all days (best 1.48 / 1.37, stressed 0.89 / 0.93; grid of
OR 5/15/30/60 min x touch / 5-min close x stop opposite / middle / premium x target 1R/2R/3R/close).

**Honest caveat.** It was found by splitting a 144-variant ORB grid by day type, which flatters it; expiry-day
option prices move fast and come from the model in the backtest. The live record (`options review`, judged at
20 closed trades) must confirm it. Live check: `options replay <date>` reproduced the backtest's ORB trades
on all 26 expiry days of Sep-Nov 2026.

## Alerts

`options watch` (Task Scheduler, 09:14 weekdays) checks every 15 seconds (live NSE / BSE index prints merged into the forming minute, so triggers and stops alert within ~15 s; signals still use completed 5-min candles only) and sends GET READY / BUY /
SELL HALF / SELL REST / STOPLOSS / SQUARE OFF / CANCELLED for the put rule, and GET READY (range) / BUY /
TARGET HIT / STOPLOSS / SQUARE OFF / CANCELLED for the expiry-day ORB (subject tagged "[expiry-day ORB]"). Channel: Telegram when
`TA_TELEGRAM_BOT_TOKEN` and `TA_TELEGRAM_CHAT_ID` are in `.env` (bot from @BotFather; chat id from
`options telegram-chatid`), else Gmail; `TA_OPTIONS_ALERTS=telegram|email|both` overrides.
`options alert-test` sends a sample. At 12:00, if no BUY has been sent that day, a "No trade yet today" update is sent (entries still possible until 13:00; silent on holidays). The PC must be on and awake 09:14-15:30.

Status bot (`TA-Options-Bot`, at logon, always on): message the Telegram bot anything and it replies:
in market hours the live trade or "no trade right now", today's trades, and how long ago the watcher
checked (warns if it stopped); outside market hours "System ON, market closed", the next session and
the last trade. "review" lists recent trades. Only TA_TELEGRAM_CHAT_ID gets answers. Both tasks run
windowless via `scripts/run_headless.py` (logs in ~/.tradingagents/options/) and on battery.

**As a hedge for swing trades** (Nov 30 check): put P&L per lot averaged Rs 2,171 a month in months the Nifty
fell 3%+, Rs 252 in months it rose 3%+ (monthly correlation -0.25), but Rs ~0 in the worst month (Mar 2026,
-11%: the setup rarely fired). A diversifier, not insurance: one lot is far too small to offset a swing book.

**Weekly summary**: `tradingagents weekly` (task TA-Weekly, Saturdays 10:00, scripts/register_weekly.ps1); see tradingagents/weekly.py:
three messages: (1) trade plan for next week: swing BEST / BETTER / GOOD and value GOOD / OK that can still
be entered (from a fresh Friday-close list, or earlier calls within 3% of the entry), each with entry, stop and
target (no core: run `/trade-setup with core` or `-all` for it); (2) results: top 3 winners / losers per
swing and value, and the record;
(3) options: the week's trades from both live rules and each rule's live record.

## Trade record (to improve the rule)

Every trade given to the user (shown by /optiontrade or mailed) is saved in
`~/.tradingagents/options/trades.json` with the levels given and the live NSE premium, settled after
the close by replaying the day through the same engine, and can carry the user's feedback
(`options feedback <id> "note" --took/--skipped`). `options review` shows each trade and the live win
rate / profit factor next to the backtest, separately for the put rule and the expiry-day ORB. No rule change
before 20 closed trades of that rule.

## Removed on 2 Dec 2026 (user's decision: keep only the two live rules)

- **Call paper test** (9/20 EMA cross + confirm, OTM call): 1.98 / 1.44, but 0.91 on 2025-26 with premiums 5%
  worse; it was tracked silently from 1 Dec and dropped before any trade closed. Also not used: an expiry-day
  OTM call version (1.40 / 1.26, against the user's no-expiry-day-OTM-call rule); calls only when VIX is below
  its 20-day median (2025-26 PF 0.23-1.11). More daily "filler" trades lost in 2025-26 (PF 0.55-0.82).
- **Option-chain (OI / order-flow) data collection**: stopped after one day; OI ideas can't be backtested
  without that history.
- **Claude live calls (/optiontrade-live)**: Claude's own judgment every 5 minutes, not a backtested rule. A
  candle-by-candle replay of its checklist: Jun-Nov 2026 323 trades, 36% won, PF 1.03 (+Rs 5.6k per lot;
  Jun -19k, Sep -14k); the put rule over the same months: 43 trades, PF 1.97, +Rs 19.8k.

## What was tested and rejected (profit factor 2022-24 / 2025-26)

| Setup (as published or as the user wrote it) | Result | Why rejected |
|---|---|---|
| Power of Stocks 5 EMA (PE 5-min, CE 15-min, 1:3) | 1.00 / 0.94 | No edge after costs and theta; 25% winners |
| Opening-range breakout, 1:2 | 1.08 / 0.85 | Failed the unseen period |
| Previous-day high / low + 20 SMA, 1:2 | 0.93 / 0.94 | No edge |
| Close at day high -> buy CE overnight (BTST) | 0.75 / 1.26 | Unstable; overnight, not intraday |
| EMA 9/21 + VWAP, fixed 1:2 | 0.97 / 1.00 | Breakeven; the trailing exit and filters made it the live rule |
| User's 9/20 EMA + RSI(14) vs 9 SMA + ADX > 20 | 0.87 / 0.96 | No edge; with the confirmation candle 0.95 / 1.00 |
| User's ORB retest + engulfing candle | 0.88 / 0.98 | No edge |
| Any CALL version of the live rule | VIX up 1.53 / 0.37; VIX down 1.02 / 0.82 | Calls failed the unseen period: rallies come with falling IV |
| Bank Nifty (monthly contracts only since Nov 2024) | 1.48 / 0.32 (12 trades) | Worked with weeklies, fails since they ended |
| Bullish (calls), premium stops, 5 setups x ATM/OTM (Nov 30 re-test) | best: user's RSI trend + confirm, OTM, VIX up 1.46 / 1.28 | Fails the stress test: premiums 5% worse -> 0.81 / 0.70; ~30% winners, 10-12 loss streaks |
| Calls, 3rd re-test (Nov 30): pure 9/20 and 9/21 EMA crossover (with/without confirm candle, daily-uptrend filter), 9/21+VWAP on gap-down / gap-up / uptrend days, oversold-RSI bounce; ATM/ITM/OTM, VIX up or not, 10-13 or 09:30-14:30 (~150 variants) | best: 9/20 cross + confirm, OTM, VIX up, 10-13: 1.98 / 1.44 | Fails the stress test: premiums 5% worse -> 1.25 / 0.91 |
| Calls + volume confirmation: signal candle's traded value in the 10 largest Nifty stocks >= 1.2 / 1.5 / 2x its normal for that time of day (~110 variants) | develop up to 7.4, unseen 0.0-1.4 | Classic overfit: the more volume demanded, the better 2022-24 and the worse 2025-26. On the live put rule it halves trades with no consistent gain |
| "Morning Tea" 9:15 first-candle (index proxy: break of the 09:15-09:20 candle, stop its other end, exit 09:45 / 10:30) | CE 0.49-0.71 / 0.42-0.91; PE 0.47-0.97 / 0.79-1.45 | No edge on the index after costs. The original is a 30-second stock-option scalp; that data isn't available here |
| Open interest from the official end-of-day F&O files (Nifty, 2022-26, all strikes; used the next day only): put/call ratio as a filter on the put rule (skip high-PCR days) | 2.44 -> 2.93-3.54 / 5.16 -> 2.78-3.46 | Inconsistent: the puts it removes lost in 2022-24 but were big winners in 2025-26 |
| Calls only on high put/call-ratio days (high PCR = next day up +17 / +11 bp, the one consistent OI fact) | 0.14-0.31 / 4.1-7.4 | Loses 2022-24, wins 2025-26: luck, not an edge (7-41 trades) |
| OI-wall breakout ("short covering"): 5-min close through yesterday's biggest call-OI strike (CE) / put-OI strike (PE), trail 21 EMA | CE 0.58-1.02 / 0.46-1.23; PE 1.19-1.59 / 1.44-2.33 | PE fails the 5% premium stress (0.70-0.97 in 2022-24) |
| Stocks-in-Play 5-min ORB on stock options (Zarattini et al. 2024; top-1/3/5 F&O stocks by opening relative volume, stop 10% ATR, hold to close) | underlying 0.38-0.51 / 0.44-0.49; options 0.25-0.43 | Dropped (user chose index options only); 5-min bars cannot resolve the tiny stop |
| "90% win rate" scalps: whole trade out at +2 to +10 pts, stop 20-40 | win 55-86%, never 90%; every version loses in at least one period (e.g. +5/-20: 0.58 / 1.22) | Costs eat small targets; one loss wipes out 4-8 wins. 90% win rates exist only in option SELLING (excluded: rare, huge losses) |
| Supply / demand zones (Dec 1): CE at a fresh demand zone, PE at a fresh supply zone (base + range-expansion leg-out on the 5- or 15-min index chart, left by 2x its height, first return only, max 3 sessions old); touch vs confirmation-candle entry, live exit vs sell-at-opposite-zone, ATM/OTM, 10-13 vs 09:30-14:30, VIX up or not (64 variants a side) | CE best 0.94 / 1.01 (no variant profitable in both periods); PE best 15-min touch, OTM, live exit 1.97 / 1.72 | PE fails the 5% premium stress (1.03 / 0.76); calls have no edge. Index has no volume, so the zones lack the volume check that makes the stock version work (stocks: +0.28R, added as the `demand` swing setup) |
| Stock Burner 9/21 EMA: cross on a candle of the same colour, retest of the 9 EMA, buy the retest candle's break, stop retest extreme / 21 EMA, 2R (Dec 2) | 0.92 / 0.84 (~400 trades a year) | Stressed 0.29 / 0.34; many small stop-outs |
| Supply / demand re-test (Dec 2, after a DD Nifty video): limit at the fresh zone's proximal line, stop beyond distal, 2R; or a rejection candle at the zone (5- and 15-min) | limit 1.00 / 0.54; rejection 1.19 / 1.95 on 25 / 15 trades | Limit loses; rejection too few trades to trust |
| VWAP + 9 EMA + exhaustion candle (Dec 2): fade a 2-3 ATR stretch from VWAP after a wide-range / long-wick candle once a 5-min close crosses back through the 9 EMA (target VWAP or 2R); or a trend pullback to the 9 EMA with a counter-trend wick (2R) | fade 0.31-0.43 / 0.24-1.02; pullback 1.31 / 1.01 | Fade loses; pullback stressed 0.58 / 0.49 |
| ORB, all days (144 variants: range 5/15/30/60 min, touch or 5-min close, stop other side / middle / premium, target 1-3R or close) | best 1.48 / 1.37 | Stressed 0.89 / 0.93; the edge is only on expiry days (now live rule 2) |
| Calls, 4th re-test (Dec 2, 1-min, index or 20/60 premium stop, 2R): (A) sweep under yesterday's low + 5-min close back above; (B) same at the 09:15-09:30 low; (C) gap-down day, first close back above the session average with 9 > 21 EMA; (D) daily uptrend, dip under the session average then a green close back above; (E) NR7 day, break of yesterday's high | A 1.33 / 1.09; B 0.54-0.81; C 2.33 / 0.58; D 0.51-0.76; E 0.27-0.96 | None passes both periods; all fail the 5% premium stress (A 0.68 / 0.53, C 1.08 / 0.34). Calls stay limited to the expiry-day ORB's upside breaks |
| 5-20 point stop on Sensex | lost in every test (5-30% winners) | Sensex premiums move ~3x Nifty's; scaled to 60 |
| 2nd / 3rd signal on the same index | 0.66 / 1.39 | Choppy days |
| Entries after 13:00 | 0.47 / 0.40 | Too little time left, theta |
| Aggressive sizing for total loss (competition style) | not tested | Against the minimum-risk goal |
| ADX > 20 filter on the live rule | inconsistent | Already true for 80% of trades |
| "No puts with RSI below 25" | removes the biggest winners | Oversold in a sell-off is when puts pay |

Kept from the user's strategy: the confirmation candle (2.06 / 2.90 vs 1.66 / 1.99 without),
"exit early, hold gains" (half at 1:2, trail the rest), "no setup, no trade".

## Data notes

- An index has no volume, so the "VWAP" is the session's running average of (H+L+C)/3.
- Expiry calendar: every expiry listed in the official bhavcopies (Nifty Thursday -> Tuesday,
  Bank Nifty weeklies ended Nov 2024, Sensex Friday -> Tuesday -> Thursday, holiday shifts).
- Live premiums: NSE option chain (Nifty). BSE blocks scripts from its chain, so Sensex premiums
  are the model estimate; check the broker before ordering.
