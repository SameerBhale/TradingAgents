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

## Options (D-004, the put rule)

Paper only. The user stopped live options on 2026-12-04 for their health. The desk replays the rule
after each close, so nothing needs watching. Never restart live option alerts, the watcher or
Telegram option messages unless the user asks for that exact thing in this conversation. Verdict only
after 20 paper trades and 4 weeks: forward PF >= 1.15 and no worse than half the backtest's +0.64R a
trade. Even then, going live is the user's call: lay out the record and ask.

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
