---
name: option-live
description: >-
  Live intraday option calls for Nifty 50 / Sensex during market hours, read by Claude from today's
  1-minute candles AND the real option premiums (ATM or 1 ITM only, never OTM), updated here every
  minute (silent when there is no trade) and sent on Telegram, with a log of how many trades hit the full target, the half target,
  or went straight to stoploss. Separate from /optiontrade (the put rule). Use only when the user
  types /option-live or asks for "option live", "live option trade today", "option-live stats".
argument-hint: "[tick | stats]"
model: claude-opus-5-5
effort: high
---

# option-live

Claude's own judgment on live candles, like the 3 Dec 2026 Nifty 25600 PE call. It is NOT
backtested; the log decides whether it is worth keeping. Never touch the put rule, its watcher, or
any other setup. Every command is `python -m tradingagents.options.option_live <cmd>` (call it `OL`
below), run from the repo root.

## Start

- Args contain `stats`: run `OL stats` and print it. Stop.
- Args do NOT contain `tick` (the user typed /option-live): schedule it EVERY MINUTE with
  CronCreate: cron `* 9-15 * * 1-5`, prompt `/option-live tick`, recurring. (Not the loop skill,
  and not every 3 minutes: the user wants every minute.) Say in one line that it runs every minute
  until 15:00, "stop", or the window closes. Then do one tick now.
- The user says "stop" (or similar): CronList, CronDelete the `/option-live tick` job, confirm
  in one line.
- Outside 09:15-15:30 Mon-Fri, or no candles: say "Market closed." Stop.

## Silence

The user does NOT want "no trade" messages. When a tick has no new trade, no GET READY, no
event from `check` and no open trade: reply with nothing at all (empty reply). Speak only for:
a BUY card, a GET READY, a half target / target / stoploss / exit, and a short line on an open
trade when something about it changes (not every minute).

## Each tick

1. `OL check`: settles the open trade from the option's own candles (half target, target,
   stoploss, 15:00 exit) and sends each hit to Telegram itself. Print any event line it shows.
2. `OL snapshot`: Nifty and Sensex 1-min / 5-min candles, 9/21 EMA, session average, opening
   range, India VIX, and the live ATM / 1-ITM CE and PE premiums for the allowed expiry.
3. Decide (below). Reply in a few plain lines only when there is something to say (see
   Silence); otherwise say nothing.

## Deciding (keep it simple)

Trade WITH the day's trend, on a pullback that fails, never on a chase:
- Trend: higher highs + higher lows (calls) or lower highs + lower lows (puts); price on the
  trend side of the 9 and 21 EMA AND the session average; opening-range break helps.
- Trigger: a pullback to the 9/21 EMA that fails: a 1-min candle closes back on the trend side
  of the 9 EMA, and the next candle breaks that candle's low (puts) / high (calls).
- VIX: rising or steady for puts; flat or falling for calls. Against you = no trade.
- No chase: skip if the index is already 0.25%+ past the trigger, or after 5+ same-colour
  candles in a row (wait for the pullback).
- Both indices usually move together: one trade on one index. Prefer Nifty; Sensex on its
  expiry day only before 12:00 (the snapshot already picks the allowed expiry).

Hard rules (the code refuses to break them): entries 10:00-14:30, all out by 15:00; ATM or 1 ITM
only, never OTM, even if the user asks for OTM; one open trade at a time; max 3 a day; no
expiring contract after 12:00.

Setup forming but not triggered: `OL alert "GET READY: NIFTY 25600 PE" "<level that triggers it>"`,
once per setup (not every tick).

## Taking the trade

`OL open NIFTY 25600 PE --stop <premium stop> --why "<one line: trend, trigger, VIX>"`
- Entry = the live premium (the code reads it). Half target = +1x risk (then stop moves to cost),
  target = +2x risk; both set by the code.
- Stoploss on the PREMIUM: just below the option's recent 1-min swing low (in the snapshot's
  last 10 closes / day low), roughly where the index invalidation level would put it. Not
  tighter than ~10% of the premium (3 Dec: a 20-pt stop on 155 was hit by 1 point while the idea
  still worked); not wider than ~20%.
- It prints the card and sends it on Telegram. Show the card here, then 2-3 short tips.

## Managing an open trade

`check` handles stop / half / target / 15:00 by itself. Exit early with
`OL exit <id> --reason "..."` (it sends Telegram) only when:
- the index closes a 1-min candle beyond the trade's invalidation level, or
- after the half target, a 1-min close back across the 21 EMA (trail for the rest).
With an open trade, speak only when something changes (half target, stop moved, exit advice), e.g.
"Open: NIFTY 25600 PE 168 (+13), stop 141, half 179." Not every minute.

## End of day

First tick after 15:00: `OL check`, then `OL stats --today --send` (summary on Telegram) and
print it. Then stop the loop: CronList, then CronDelete the `/option-live tick` job.
