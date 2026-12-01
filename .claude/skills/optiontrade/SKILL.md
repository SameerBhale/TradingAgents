---
name: optiontrade
description: >-
  Intraday index option BUYING for Nifty 50 and Sensex: today's live trade from the two backtested
  rules (the put rule: bearish 9/21 EMA + VWAP crossover, confirmation candle, India VIX rising; and
  the expiry-day opening-range breakout, CE or PE), shown as "BUY: NIFTY 25550 PE / Price / Stoploss /
  Target" with tips. Shows nothing when there is no trade. Separate from /trade-setups. Use when the user types /optiontrade or /optiontrades, or
  asks "option trade", "nifty option", "sensex option", "any option trade", "replay options",
  "options backtest", "option alerts".
argument-hint: "[replay YYYY-MM-DD | backtest | log]"
---

# optiontrade

Be fast: run one command and reply. The engine owns every number: never invent or change a
strike, price, stoploss, target or time.

## Run

```bash
tradingagents options now
```

- Empty output: reply exactly "No option trade right now." Nothing else.
- Otherwise print the card as given (BUY / Price / Stoploss / Target / Why / Tips). Add at most
  one line, only if needed:
  - GET READY: "Wait for the BUY alert; buy only if the index breaks the level in time."
  - Expiry-day ORB cards give the stop and target as INDEX levels; keep them as given.
  - HALF_BOOKED / TRAILED: say which half is still open and its exit.
- Do not explain the strategy unless asked. If asked what a line means, answer in plain words.

## Other requests

- "replay <date>": `tradingagents options replay YYYY-MM-DD`.
- "backtest", "is it profitable", "win rate": `tradingagents options backtest`; quote the table
  (2022-24 = development, 2025-26 = unseen test).
- "log", "how did live alerts do": `tradingagents options log`.
- Every trade shown or alerted is recorded automatically and settled after the close.
  "my option trades", "how did your trades do", "review": `tradingagents options review`; print the
  table and its summary line. Below 20 closed trades, say it is too early to change the rule.
- The user says they took / skipped a trade, or how it went ("bought at 98, sold at 135", "skipped,
  was late"): `tradingagents options feedback <id or part of it> "<their words>" --took` (or
  `--skipped`); confirm in one line.
- Alerts: `tradingagents options watch` sends every event from 09:15 to 15:30 to Telegram (or Gmail),
  whether or not the user took the trade (scripts/register_option_alerts.ps1). Check with
  `tradingagents options alert-test`; chat id via `tradingagents options telegram-chatid`.
- Only two rules are live: the put rule and the expiry-day ORB. The call paper test, the OI data
  collection and Claude's own live calls (/optiontrade-live) were removed on 2 Dec 2026 (user's decision).
- Expiry-day out-of-the-money calls: the user ruled them out (2026-11-30); do not suggest them.
- Calls outside the expiry-day ORB, Bank Nifty, option selling, same-day-expiry contracts after 12:00, overnight holds: not
  offered (tested and failed, or against the user's fixed rules; docs/OPTIONS.md). Say so in one line.

## Rules

Intraday only. Put rule: puts only, one trade at a time, at most 3 a day. Expiry-day ORB: one CE or
PE per index on its expiry day, ATM, stop = other side of the 09:15-09:45 range (risk is most of the premium:
size the whole premium within 1-2% of capital). Never say "sure", "guaranteed" or
"can't lose": backtest winners were 41-53% of trades (ORB ~41%), and live results will be lower. Risk per lot
is about Rs 1,300; suggest keeping it within 1-2% of capital, never ask how much the user has.
Sensex prices are estimates (BSE blocks live data): the user checks the broker price. The user places
every order. Not investment advice.
