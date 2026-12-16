---
name: algo-desk
description: >-
  The algo desk: research ideas (published papers, a stated mechanism) written as cards and taken through
  strict validation adapted from ath-quant-desk (baseline, block optimization with a cliff check, cost
  stress, Monte Carlo, time blocks, walk-forward, deflated Sharpe, a sealed 2-year hold-out run once),
  then paper incubation. Gives trades ONLY from cards that passed every stage; shows the options put
  rule's paper record. Use for /algo-desk, "algo trades", "desk status", "validate a new idea",
  "add a strategy card".
argument-hint: "[status | trades | validate D-00x | new <idea>]"
---

# algo-desk

The desk owns every number: never invent or round a figure, never call a retired card tradable.
Docs: docs/desk/README.md (rules, bars), docs/desk/RESULTS.md (record), docs/desk/cards/.

## Run

- Default / "trades": `tradingagents desk trades`. Print it. Stock trades appear only for a card in
  `incubation`; today none passed (D-001 retired V1, D-002 and D-003 retired at the hold-out).
  Then say in one line that swing and value ideas are in /trade-setup.
- "status": `tradingagents desk status` (stages, warnings, run counts).
- "validate D-00x": `tradingagents desk validate D-00x`. A decided card is never re-run and the
  hold-out is read once; never work around SealError.

## Paper mode (user, 2026-12-16: "paper trade all strategies, no Telegram, just a record")

NOTHING is sent: TA-Options-Watch runs `options watch --silent` (main put rule + pullback15 recorded in the
journals), TA-Weekly is disabled, TA-Desk-Paper (weekdays 18:30) appends `desk paper --record` to
~/.tradingagents/desk/paper.jsonl (D-001..D-003 bought at the 2026-12-17 close, the put rule replay, the
live journals). "how is the paper test" = `tradingagents desk paper`, `options guard`, `calls review`.
Turn alerts back on only when the user asks: drop --silent in scripts/register_option_alerts.ps1, re-run it,
and `Enable-ScheduledTask TA-Weekly`.

## Options (D-004, the put rule)

Silent paper mode (see above) since 2026-12-16: the watcher records the main put rule AND pullback15
(--silent turns pullback15 on), sends nothing. If the user asks for live alerts again: main put rule only.
The 4-week paper test runs alongside: `desk trades` replays the rule after each close (model
premiums); `tradingagents options log` / `options review` show the alerts with the NSE premium seen.
Verdict after 20 trades and 4 weeks (from about 2027-01-14): forward PF >= 1.15 and no worse than
half the backtest's +0.64R a trade; compare live premiums against the model. Pause rules (options/guard.py, agreed 2026-12-16): new BUY entries stop at 12R below the live peak or
last-20 PF < 0.8 (Telegram notice only when not silent); a >5% premium gap vs the model sends a REVIEW. `options guard`
shows the state; only the user lifts a pause (`options resume`). Turn alerts off with
`Unregister-ScheduledTask -TaskName TA-Options-* -Confirm:$false` if the user asks.

## A new idea ("new <idea>")

1. The idea needs a source (paper, book, documented behaviour) and an economic reason. No
   indicator mining. Families with 2+ failures are closed (stock momentum portfolios, low-vol).
2. Write the card from docs/desk/cards/ (rules, defaults, optimization blocks of 1-2 parameters,
   pass criteria) and commit it BEFORE any run.
3. Add the strategy to tradingagents/desk/strategies.py and the Card to pipeline.py, with a test
   in tests/test_desk.py; commit; then `desk validate`.
4. Warn: the 2024-11 to 2026-11 hold-out has been seen through D-002/D-003, so a new stock card's V6
   is weaker evidence; ask for a forward paper record before real money.

## Rules

Report failures as plainly as passes. Never say "sure" or "guaranteed". Not investment advice; the
user places every order.
