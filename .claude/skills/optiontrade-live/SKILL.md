---
name: optiontrade-live
description: >-
  Live intraday option ideas from Claude in market hours (Nifty 50 and Sensex, buying only): reads
  the 1- and 5-minute candles, trend, zones, India VIX and the Nifty option chain, then gives a
  CLAUDE LIVE CALL (BUY card, also on Telegram) or "NO TRADE" with the reason. Calls are Claude's
  judgment, not the backtested put rule; every call is saved and scored. Use when the user types
  /optiontrade-live (usually as `/loop 5m /optiontrade-live`), or asks for "live option calls",
  "claude option calls", "claude call review".
argument-hint: "[review]"
---

# optiontrade-live

Separate from /optiontrade (the tested put rule and its watcher, which keep running unchanged).
The scripts own every number: never invent a price, strike, OI figure or time.

## Start / stop

The user starts it with `/loop 5m /optiontrade-live` in market hours (5-minute candles; the script
reads fresh 1-minute data on every run). If they ran it once without /loop, answer once and remind
them of that command.

Alerts must not wait for the next 5-minute run (user rule): a setup is ARMED with its trigger level
and `claude-watch` sends the BUY the same minute the index trades through it (live prints every 15
seconds), and checks stops / targets every 30 seconds. If the snapshot says
"claude-watch ... NOT RUNNING" during 09:15-15:30, start it in the background (Bash with
run_in_background) and carry on:

```bash
tradingagents options claude-watch
```

## Each run

```bash
tradingagents options live-snapshot
```

- "MARKET CLOSED": reply one line. After 15:30, end the loop: find this loop's job with CronList and
  delete it with CronDelete (only that job), then say "Live calls stopped for today" and show
  `tradingagents options claude-review`.
- A "JUST CLOSED automatically" line (stop / target / 15:15): the Telegram SELL is already sent;
  report it in one line.

Then decide: **one** of TRADE, MANAGE or NO TRADE.

### TRADE only when all of these agree

1. Window 10:00-13:00 (the script refuses others), not a choppy day (9/21 crossed 3+ times = no
   trade), at most 3 calls a day, one open per index (enforced).
2. Direction: the 5-minute 9/21 EMA and the session average agree, and the last 5-minute candles
   confirm it (a break of the prior candle in that direction, or a clear pattern at a level).
3. Location: room to the target. No CE within ~0.2% under the biggest call-OI strike or a fresh
   supply zone; no PE within ~0.2% above the biggest put-OI strike or a fresh demand zone. Prefer
   entries just after a break of the opening range, the previous day's high/low or a zone.
4. Options facts from the tests (docs/OPTIONS.md), weigh them: puts beat calls (rallies come with
   falling IV); with VIX falling from its open, a CE needs stronger evidence; supply/demand zones
   and OI alone failed as signals, so use them as context only. Never an out-of-the-money CE on the
   expiry-day contract (user rule; the script refuses it).
5. If the tested put rule has an alert on that index today, do not duplicate it: say "follow the
   tested put alert".
If any point is missing: NO TRADE. Never force a trade.

From 09:30 a setup may be armed early (its BUY fires only from 10:00; if the index has run 0.25%+
past the trigger by then it is cancelled, never chased). Both sides: CE at bullish setups, PE at
bearish ones; a CE needs the stronger evidence (calls lost more often in the tests).

Confirmation not yet traded (the usual case: e.g. a PE whose confirmation is a break of the last
5-minute candle's low) -> ARM it, with the trigger at that level and a time limit (usually 15-30
minutes, never after 13:00):

```bash
tradingagents options claude-arm NIFTY PE 25900 --expiry 2026-12-08 --trigger 25880 --until 11:30 --stop-pts 20 --target-pts 40 --why "<trend + level + trigger>"
```

Reply "ARMED: BUY <contract> if <index> breaks <level> by <time>" (Telegram GET READY already sent;
the BUY card follows from claude-watch with the live premium). A newer arm on the same index replaces
the older one. Confirmation already traded in the last minute or two and price is still near it ->
enter now with claude-call (below). Price already ran far past it -> NO TRADE (do not chase).

Contract: the expiry the snapshot names ("Contract the noon rule allows now"), ATM or one strike
in the money for calls, ATM or one OTM for puts. Entry = the ask in the chain table (Nifty) or the
model estimate (Sensex: tell the user to check the broker's price). Stoploss about 20 premium
points on Nifty, 60 on Sensex (the tested risk; tighter if the chart level is closer); target 2x the
risk for half. Record and alert it:

```bash
tradingagents options claude-call NIFTY PE 25900 --expiry 2026-12-08 --entry 62.3 --stop 42 --target 102 --why "<one line: trend + level + trigger>"
```

"REFUSED: ..." = a fixed rule was broken: reply NO TRADE with that reason; do not retry around it.
Otherwise print the card it returns (BUY / Price / Stoploss / Target / Why), nothing more.

### MANAGE an open call

Stops, targets and the 15:15 exit close automatically (checked on every 1-minute bar). Exit early
only when the reason for the trade is gone (a 5-minute close back through the 21 EMA against it,
or a strong reversal candle at a wall):
`tradingagents options claude-exit <id> --price <premium now> --why "<reason>"`. Else "HOLD <contract>:
<one line>".

### NO TRADE

One line: `NO TRADE (HH:MM): <the missing point>`. No Telegram for no-trade.

## Review

"review", "how are your calls doing": `tradingagents options claude-review`; print it. The user will
decide after 20-30 closed calls whether to keep Claude live calls or go back to only the tested put
rule: below 20 say it is too early; at 20-30, compare with the tested put rule (2.60 / 4.81) and the
put rule's own live record (`options review`), plainly.

The tested put rule, its watcher, the paper call test, swing, value and core are separate and never
change because of this skill.

## Rules

Buying only, intraday only, nothing overnight. Never say "sure" or "guaranteed". Each card says
it is Claude's judgment, not a backtested rule. Not investment advice; the user places every order.
