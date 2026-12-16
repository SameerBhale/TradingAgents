"""`tradingagents desk ...`: the algo desk (docs/desk/README.md): validate research cards, show status, give trades."""

from __future__ import annotations

import typer

from cli.console import console

app = typer.Typer(help="Algo desk: research cards through strict validation (V1-V6); trades only from cards that pass.",
                  no_args_is_help=True)


@app.command()
def validate(card: str = typer.Argument(..., help="Card id (D-001 ...) or 'all'"),
             redo_v5: bool = typer.Option(False, "--redo-v5", help="Re-run V5 after the 2026-12-16 validator fix "
                                          "(only a card it retired before its hold-out was read)")):
    """Run a card through V1-V6 once. A decided card is never re-run; the hold-out is read once."""
    from tradingagents.desk import options_card
    from tradingagents.desk.pipeline import CARDS, Desk

    ids = [*CARDS, options_card.CARD] if card.lower() == "all" else [card.upper()]
    for cid in ids:
        console.rule(f"{cid}")
        if cid == options_card.CARD:
            status = options_card.validate(log=console.print)
        elif cid in CARDS:
            desk = Desk(CARDS[cid], log=console.print)
            status = desk.redo_v5() if redo_v5 else desk.validate()
        else:
            console.print(f"[red]No card {cid}[/red]")
            raise typer.Exit(1)
        console.print(f"[bold]{cid}: {status}[/bold]")


@app.command()
def status():
    """Every card's stage verdicts, warnings and status."""
    from tradingagents.desk import options_card
    from tradingagents.desk.ledger import Ledger
    from tradingagents.desk.pipeline import CARDS

    titles = {**{c.id: c.title for c in CARDS.values()}, options_card.CARD: "Nifty/Sensex put rule (options)"}
    for cid, title in titles.items():
        d = Ledger(cid).data
        stages = " ".join(f"{k}:{v['verdict']}" for k, v in d["stages"].items())
        console.print(f"[bold]{cid}[/bold] {title}: [bold]{d['status']}[/bold]  ({len(d['runs'])} runs)  {stages}")
        for w in d["warnings"]:
            console.print(f"    warning: {w}")


@app.command()
def trades():
    """What the desk says to do: trades only from cards that passed every stage; the options card's paper record."""
    from tradingagents.desk import options_card
    from tradingagents.desk import strategies as st
    from tradingagents.desk.ledger import Ledger
    from tradingagents.desk.pipeline import CARDS

    live = [c for c in CARDS.values() if Ledger(c.id).data["status"] == "incubation"]
    for c in CARDS.values():
        d = Ledger(c.id).data
        v6 = d["stages"].get("V6", {}).get("result")
        extra = (f" (hold-out: PF {v6['pf']}, {v6['cagr_pct']}%/yr vs Nifty {v6.get('bench_cagr_pct')}%/yr)"
                 if v6 else "")
        console.print(f"{c.id} {c.title}: [bold]{d['status']}[/bold]{extra}")
    if live:
        panel = st.fresh_panel()
        for c in live:
            plan = st.live_plan(c.id, panel, Ledger(c.id).data["final_params"])
            console.rule(f"{c.id} {c.title}")
            if plan["kind"] == "portfolio":
                console.print(f"List formed at the {plan['formed_on']} close; buy at the next session's close, "
                              "equal weight; hold the month:")
                console.print(", ".join(s.removesuffix(".NS") for s in plan["hold"]))
            else:
                console.print(plan.get("rule", ""))
    else:
        console.print("[yellow]No stock algo has passed the desk: no stock trades from it. "
                      "Swing and value ideas stay in `tradingagents setups`.[/yellow]")
    console.rule(f"{options_card.CARD} Nifty/Sensex put rule (options)")
    p = options_card.paper(log=console.print)
    if not p["status"].startswith("incubation"):
        console.print(p["status"])
        return
    console.print(f"Paper only (no live alerts), replayed after each close, since {p['since']}: "
                  f"{p['trades']} trades, {p['weeks']} weeks" +
                  (f"; PF {p['pf']}, win {p['win_pct']}%, avg {p['avg_r']}R, total {p['sum_r']}R" if p["trades"] else "")
                  + f". {p['verdict']}.")
    for t in p.get("last", []):
        console.print(f"  {t['date']} {t['symbol']} {t['strike']:.0f} {t['side']}: {t['r']:+.2f}R")


@app.command()
def paper(record: bool = typer.Option(False, "--record", help="Append today's snapshot (the scheduled task does this)")):
    """Silent paper record of every strategy since 2026-12-17: stock cards, the put rule replay, the live journals."""
    import json as _json

    from tradingagents.desk import paper as pp

    snap = pp.record() if record else pp.snapshot()
    console.print(f"Paper since {snap['since']}, last session {snap['session']}")
    for cid, v in snap["cards"].items():
        console.print(f"  {cid}: {_json.dumps(v)}")
    console.print(f"  live (silent watcher): {_json.dumps(snap['live_journal'])}")
