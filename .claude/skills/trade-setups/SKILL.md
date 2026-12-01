---
name: trade-setups
description: >-
  NSE trade list: top 10 swing setups (BEST, then BETTER, then GOOD; stop 5-10%, target 10-20% for half, rest trailed on
  the 20 EMA, no time limit) from nine strategies (52-week breakout, Minervini VCP,
  Qullamaggie flag and episodic pivot, Kell EMA crossback, breakout + retest, CT + retest,
  @VCPSwing buy before breakout, supply/demand zone; the demand zone uses its own 2-8% zone stop
  and a 2R target)
  and top 10 value buys (3-12 months), with BEST / BETTER / GOOD / OK / AVOID verdicts; liquid
  micro caps included with a caution. No money or quantity. Use for /trade-setups,
  /trade-setup, "setups", "what to buy", "swing setups", "value buy", "how long to hold".
argument-hint: "[-all] [--with-core] [--limit 10] [--no-micro] [--refresh]"
---

# trade-setups

The scanner owns every number: never invent or change a price, level or date.

## Run

```bash
tradingagents setups --brief --strict --top 20 --value 20 --limit 10
```

`--strict` is the user's standing choice (2026-11-30): swing shows only BEST / BETTER / GOOD (OK and AVOID
hidden); value shows GOOD and OK (fundamentally sound), AVOID hidden. Hidden ideas are still logged and
scored by `calls review`. When strict leaves no swing trade, say "No BEST or GOOD swing trade today."
Top 10 of each (user, 2026-12-02): up to 10 swing rows shown BEST first, then BETTER, then GOOD, and up
to 10 value rows (GOOD / OK), from a pool of 20 each. Demand zones stay as designed: at most 2 zone rows.
- `-all`, `--all` or "all": `tradingagents setups --brief --all` (every grade, plus the core and the
  multibagger list; replaces --strict). Print the multibagger section as given.
- "with core" (without all): `tradingagents setups --brief --strict --top 20 --value 20 --limit 10 --with-core`.
Pass the user's arguments. `--with-core` only when asked. The multibagger list is NOT part
of this (it is /multibagger) except with `--all`. If the header date is older than the last session, say so
and re-run with `--refresh` after 18:00 IST. Do not open the JSON or docs unless the user
asks "why" about a pick (`~/.tradingagents/scans/setups-<date>.json`, docs/STRATEGY.md).

## Reply

1. The output as printed (tables, Bull / Bear lines). No money, quantity or sizing columns;
   never ask how much the user will invest.
2. One **Judge** line each for the top 3 swing ideas and the top value buy: TAKE / HALF /
   SKIP, never looser than the verdict, saying plainly why it is good or bad *today*.
   For a MICRO row, repeat the caution in plain words (thin float, operator and circuit
   risk, the stop can gap; half size). For value, a one-off profit jump is not growth.
3. What to do: swing = stop-limit buy (trigger = buy above, limit = max) before 09:15;
   after the fill a GTT OCO with the stop and the target for HALF; when the target fills,
   stop to cost and sell the rest on a close below the 20-day EMA. A "Demand zone" row is a plain
   LIMIT buy at the price shown (fills only if the stock falls into the zone; stop under the zone,
   usually 2-4%; no buy-stop). Value = limit buy at or
   below the price, stop and target as a GTT OCO, review each quarterly result. Skip AVOID.
   Offer `stock-report` for the top value buy (run it only on a yes).

Verdicts: BEST (GOOD + success rate 40%+, volume building up, RS 80+), BETTER (two of
those), GOOD (setup making money lately, money flow IN, no results in the hold, clean
news), OK (one risk; half size), AVOID (setup losing lately or bad news). Money flow =
delivery % 20-day / 100-day average: say "funds are taking delivery".

Sources: fundamentals are Screener.in (exchange filings, latest quarter) over Yahoo, promoter
pledge from NSE; prices Upstox -> Yahoo -> NSE bhavcopy; live prices NSE cm-market -> Yahoo. Never quote Yahoo alone: when a
number matters (debt, ROE, a profit jump), say which source it came from.

## Other requests

- A list from the user ("pick the best of X, Y, Z", "swing or value?"): `tradingagents pick SYM1 SYM2 ... --markdown`;
  print it, then one Judge line for the best (TAKE / HALF / SKIP). If every row is AVOID, say so; never force a pick.
- Live ("did X trigger", "update"): `tradingagents alerts status [--gaps]`; one line per
  change (TRIGGERED, RAN PAST MAX = do not chase, STOP / TARGET HIT, value IN BUY ZONE).
  Never re-run the scan during market hours.
- Alerts: `tradingagents alerts test | digest | watch --gaps` (scripts/register_alerts.ps1).
- Feedback: `tradingagents calls feedback SYMBOL "why" --good|--bad`, `calls review`;
  suggest a rule change only when a group has 20+ closed calls.
- A held position: `tradingagents journal list`, then its rule (swing: the 20-EMA exit;
  value: 3-12 months, reviewed each quarter, not backtested).

## NSE live data (MCP servers `cm-market` and `nse-bhavcopy`, in .mcp.json)

NSE's own public servers; call their tools directly when connected (else skip this):
- Market check before the reply: `nse-bhavcopy` `get_market_mood` (India VIX and its trend)
  and `get_market_breadth` for the list's date. One line: "Market: VIX x (up/down), breadth
  a:d". VIX up 15%+ in a week or breadth below 0.5 = say "risky tape, prefer HALF".
- During 09:15-15:30 IST: `cm-market` `cm_get_stock_quote` for a named stock's live price,
  `cm_get_index_quote` ("NIFTY 50"), `nse_get_market_movers`, `cm_get_open_bell` /
  `cm_get_closing_bell` for "how is the market". About 1 minute behind; say so.
- Corporate actions (split, bonus, dividend) for a pick: `get_corporate_actions`.
These are context only: never change a scanner level from them. `alerts status` already
uses NSE's live feed (Yahoo fallback).

## Rules

Never say "sure", "guaranteed" or call a stock a multibagger. The edge per trade is small
(docs/STRATEGY.md). Not investment advice; the user places every order.
