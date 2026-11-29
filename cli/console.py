"""The one shared rich console (kept apart from cli.display so that the market commands
do not import the LLM agent graph just to print)."""

from rich.console import Console

console = Console()
