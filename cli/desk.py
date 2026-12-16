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
