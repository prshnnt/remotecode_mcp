"""Everything the terminal shows. Text from files and paths is never treated as markup."""
import json
import re

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

from .oauth import CLIENT_ID, client_secret

out = Console(highlight=False)
err = Console(stderr=True, highlight=False)

KINDS = {"A": ("added", "green"), "M": ("modified", "yellow"), "D": ("deleted", "red")}


def clean(value) -> str:
    """Remove control characters so a file can't rewrite your terminal."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "?", str(value))


def say(message: str, style: str = "") -> None:
    out.print(Text(clean(message), style=style), soft_wrap=True)


def ok(message: str) -> None:
    say(message, "bold green")


def warn(message: str) -> None:
    say(message, "yellow")


def error(message) -> None:
    err.print(Text(f"Error: {clean(message)}", style="bold red"), soft_wrap=True)


def fields(rows) -> Table:
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan")
    grid.add_column(overflow="fold")
    for name, value in rows:
        grid.add_row(name, value if isinstance(value, Text) else Text(clean(value)))
    return grid


def panel(title: str, body, color: str = "cyan") -> None:
    out.print(Panel(body, title=f"[bold]{title}[/]", title_align="left", border_style=color,
                    box=box.ROUNDED, padding=(1, 2), expand=False))


def mode_text(mode: str) -> Text:
    if mode == "safe":
        return Text("SAFE (Docker)", style="bold green")
    return Text("DIRECT (real files)", style="bold yellow")


def ask_mode(root) -> str:
    body = Table.grid(padding=(0, 2))
    body.add_row("[bold green]1[/]", "[bold green]Safe mode[/]\nAgent works on a Docker copy; you review")
    body.add_row("[bold yellow]2[/]",
                 "[bold yellow]This folder[/]\nAgent changes real files and runs commands as you")
    panel("remotecode_mcp", body, "magenta")
    say(f"Project: {root}", "dim")
    return "safe" if Prompt.ask("Choose", choices=["1", "2"], console=out) == "1" else "direct"


def oauth_panel(public_url: str, token: str) -> None:
    rows = [("Server URL", f"{public_url}/mcp"), ("Client ID", CLIENT_ID),
            ("Client secret", client_secret(token))]
    panel("OAuth (for remote agents)", fields(rows), "magenta")
    say("Enter these in the agent. In the browser page that opens, paste the access token.", "dim")


def running_panel(mode: str, port: int, token: str, background: bool,
                  public_url: str | None = None) -> None:
    url = f"http://127.0.0.1:{port}/mcp"
    rows = [("Mode", mode_text(mode)), ("Port", str(port)), ("URL", url), ("Token", token)]
    panel("remotecode_mcp is running", fields(rows), "green" if mode == "safe" else "yellow")
    # Outside the panel, so copying does not pick up border characters.
    say("\nClaude Code:", "bold cyan")
    say(f'claude mcp add --transport http remotecode_mcp {url} --header "Authorization: Bearer {token}"')
    say("\nOther agents (JSON):", "bold cyan")
    say(json.dumps({"mcpServers": {"remotecode_mcp": {
        "type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}}}, indent=2))
    say("")
    if public_url:
        oauth_panel(public_url, token)
        say("")
    if background:
        say("Running in the background: you can use or close this window.", "green")
        say("remotecode logs -f   watch the agent\nremotecode stop      stop the server", "dim")
    else:
        say("Press Ctrl+C to stop.", "dim")
    if mode == "safe":
        say("remotecode pull      review the agent's changes", "dim")


def instances_table(items) -> None:
    if not items:
        warn("Nothing is running.")
        return
    table = Table(box=box.ROUNDED, border_style="cyan", header_style="bold cyan")
    table.add_column("Port", style="bold")
    table.add_column("Mode")
    table.add_column("Folder", overflow="fold")
    for item in items:
        table.add_row(str(item["port"]), mode_text(item["mode"]), Text(clean(item["folder"])))
    out.print(table)


def changes_table(items) -> None:
    table = Table(box=box.ROUNDED, border_style="cyan", header_style="bold cyan")
    table.add_column("Change")
    table.add_column("File", overflow="fold")
    table.add_column("Note", style="bold red")
    for kind, rel, _, note in items:
        word, color = KINDS[kind]
        table.add_row(Text(word, style=color), Text(clean(rel)), Text(clean(note)))
    out.print(table)


def diff_line(line: str) -> None:
    if line.startswith(("+++", "---")):
        style = "bold"
    else:
        style = {"+": "green", "-": "red", "@": "cyan"}.get(line[:1], "")
    say(line, style)
