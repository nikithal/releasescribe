"""
main.py — CLI entrypoint.

Demo flow:
    python -m releasescribe.main run --repo psf/requests --from v2.31.0 --to v2.32.0

The CLI:
  1. invokes the graph until it hits the interrupt before `publish`,
  2. prints the draft and asks the human to approve / edit / reject,
  3. resumes the graph with the human's decision,
  4. reports the result (or the error, if a tool fell over).
"""
from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()
import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from .graph import build_graph

app = typer.Typer(add_completion=False, help="ReleaseScribe — release-notes agent.")
console = Console()


@app.command()
def run(
    repo: str = typer.Option(..., help="owner/name, e.g. psf/requests"),
    from_ref: str = typer.Option(..., "--from", help="start ref (exclusive)"),
    to_ref: str = typer.Option("HEAD", "--to", help="end ref (inclusive)"),
    mode: str = typer.Option("dry-run", help="dry-run | changelog | release"),
):
    graph = build_graph()
    config = {"configurable": {"thread_id": repo}}  # thread_id = memory key per repo

    initial: dict = {
        "repo": repo, "from_ref": from_ref, "to_ref": to_ref,
        "publish_mode": mode, "retries": 0,
    }

    # 1) Run until the interrupt (or until it ends early on empty/error).
    state = graph.invoke(initial, config)

    if state.get("error"):
        console.print(Panel(f"[red]{state['error']}[/red]", title="Stopped"))
        raise typer.Exit(code=1)

    draft = state.get("draft_md", "")
    if not state.get("categorized"):
        # ended via end_empty
        console.print(Panel(draft or "Nothing to do.", title="ReleaseScribe"))
        raise typer.Exit()

    # 2) Human-in-the-loop: show the draft and ask.
    console.print(Panel(Markdown(draft), title=f"Draft release notes — {repo} {to_ref}"))
    choice = console.input("[bold]Approve? [y]es / [e]dit / [n]o:[/bold] ").strip().lower()

    human_edits = None
    if choice == "n":
        console.print("[yellow]Aborted. Nothing published.[/yellow]")
        raise typer.Exit()
    if choice == "e":
        console.print("Paste edited markdown, end with a line containing only EOF:")
        lines: list[str] = []
        while True:
            line = console.input()
            if line.strip() == "EOF":
                break
            lines.append(line)
        human_edits = "\n".join(lines)

    # 3) Resume the graph past the interrupt with the human's decision.
    graph.update_state(config, {"approved": True, "human_edits": human_edits})
    final = graph.invoke(None, config)

    # 4) Report.
    if final.get("error"):
        console.print(Panel(f"[red]{final['error']}[/red]", title="Publish failed"))
        raise typer.Exit(code=1)
    console.print(Panel(f"[green]Done.[/green] Released ref recorded: "
                        f"{final.get('last_released_ref')}", title="ReleaseScribe"))


@app.command()
def show_last(repo: str = typer.Option(..., help="owner/name")):
    """Inspect persisted memory: what ref did we last release for this repo?"""
    graph = build_graph()
    config = {"configurable": {"thread_id": repo}}
    snapshot = graph.get_state(config)
    last = (snapshot.values or {}).get("last_released_ref")
    console.print(f"Last released ref for {repo}: {last or '(none yet)'}")


if __name__ == "__main__":
    app()
