"""Query commands and their context-pack rendering.

Every text query emits one plain ``[mementic: ...]`` summary line for the
agent-enforcement contract. JSON mode skips that line.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import typer
from typer.core import TyperCommand, TyperGroup

if TYPE_CHECKING:
    from typer._click import Context as ClickContext

from mementic.cli import context
from mementic.cli.query_files import files
from mementic.context import (
    DEFAULT_EVOLUTION_MAX_TOKENS,
    build_context_pack,
    format_constraint_line,
    format_context_pack_json,
    format_evolution,
    format_file_history_json,
    search_store,
    split_pack_budget,
)
from mementic.text import sanitize

_STOP_WORDS_HINT = (
    "No searchable terms left after removing common stop words. Try specific topic keywords."
)

_COL_ID: str = "ID"
_COL_TITLE: str = "Title"
_COL_DESCRIPTION: str = "Description"
_COL_MATCH: str = "Match"


class _DefaultQueryContext(typer.Context):
    """Context for the hidden default query command that hides ``_query`` from paths."""

    @property
    def command_path(self) -> str:
        """Attribute usage and error paths to ``mementic query`` instead of ``_query``."""
        if self.parent is not None:
            return self.parent.command_path
        return super().command_path


class _DefaultQueryCommand(TyperCommand):
    """Hidden default command whose usage and error output attribute to ``mementic query``."""

    context_class = _DefaultQueryContext


class QueryTyperGroup(TyperGroup):
    """Command group that routes free-text queries to the hidden default command."""

    DEFAULT_COMMAND_NAME: str = "_query"

    def parse_args(self, ctx: ClickContext, args: list[str]) -> list[str]:
        """Route non-subcommand invocations and option-first queries to ``_query``."""
        if args and args[0] not in ("-h", "--help") and args[0] not in self.commands:
            args = [self.DEFAULT_COMMAND_NAME, *args]
        return super().parse_args(ctx, args)


query_app = typer.Typer(
    cls=QueryTyperGroup,
    help="Search and retrieve from the knowledge graph",
)


def _validate_max_tokens(max_tokens: int | None) -> None:
    """Exit with code 2 when ``--max-tokens`` is provided and non-positive."""
    if max_tokens is not None and max_tokens < 1:
        typer.echo(
            f"Error: --max-tokens must be at least 1 (got {max_tokens}). "
            "Pass a positive total token budget, or omit the flag to use "
            "the module defaults.",
            err=True,
        )
        raise typer.Exit(code=2)


def _run_pack_query(
    terms: list[str],
    *,
    max_tokens: int | None,
    json_output: bool,
    compact: bool,
) -> None:
    """Run a live-only, dead-path-filtered context-pack query."""
    paths = context.resolve_paths()
    with context.resolve_store(paths) as store:
        constraints = store.get_live_constraints()
        decisions = store.get_live_decisions()
    max_constraint_tokens, max_decision_tokens = split_pack_budget(max_tokens)

    if json_output:
        result_json = format_context_pack_json(
            decisions,
            constraints,
            max_constraint_tokens=max_constraint_tokens,
            max_decision_tokens=max_decision_tokens,
            keywords=terms,
            path_exists=paths.entity_exists,
        )
        typer.echo(json.dumps(result_json, indent=2, default=str))
        return

    result = build_context_pack(
        decisions,
        constraints,
        max_constraint_tokens=max_constraint_tokens,
        max_decision_tokens=max_decision_tokens,
        keywords=terms,
        path_exists=paths.entity_exists,
    )
    stats = result.stats
    display_terms = result.normalized_terms or terms
    kw_list = ", ".join(display_terms)
    typer.echo(
        f"[mementic: {stats.shown_constraints} of {stats.matched_constraints} constraints, "
        f"{stats.shown_decisions} of {stats.matched_decisions} decisions | {kw_list}]"
    )
    if compact:
        typer.echo(sanitize(result.text))
        return

    from mementic.console import (
        COLOR_DIM,
        console,
        escape,
        markdown,
        panel,
        rule,
        text,
    )

    summary = text(
        f"[{COLOR_DIM}]{stats.shown_constraints} of {stats.matched_constraints} constraints, "
        f"{stats.shown_decisions} of {stats.matched_decisions} decisions[/]"
    )
    console.print(
        panel(
            summary,
            rule(),
            markdown(result.text),
            title=f"Context pack: {escape(kw_list)}",
        )
    )


def _run_human_search(terms: list[str], *, show_snippets: bool) -> None:
    """Run an FTS5 BM25 human-readable query including deprecated entries."""
    with context.resolve_store() as store:
        store_result = search_store(store, terms)

    search_result = store_result.search
    decision_successors = store_result.decision_successors
    constraint_successors = store_result.constraint_successors

    raw_query = " ".join(terms)
    display_terms = (
        ", ".join(search_result.normalized_terms) if search_result.normalized_terms else raw_query
    )
    typer.echo(
        f"[mementic: {len(search_result.constraints)} constraints, "
        f"{len(search_result.decisions)} decisions | {display_terms}]"
    )

    from mementic.cli.views import SUPERSEDED_HEADER, format_successor_cell
    from mementic.console import (
        COLOR_DIM,
        COLOR_HEADER,
        COLOR_ID,
        COLOR_WARN,
        console,
        escape,
        panel,
        table,
        text,
    )

    if search_result.all_stop_words:
        console.print(text(_STOP_WORDS_HINT))
        return

    panel_lines: list[Any] = []
    if search_result.decisions:
        decisions_table = table(
            show_header=bool(decision_successors) or show_snippets,
            show_edge=False,
            padding=(0, 1),
        )
        decisions_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
        decisions_table.add_column(_COL_TITLE, overflow="fold")
        if show_snippets:
            decisions_table.add_column(_COL_MATCH, style=COLOR_DIM, overflow="fold")
        if decision_successors:
            decisions_table.add_column(SUPERSEDED_HEADER, style=COLOR_WARN, overflow="fold")
        for decision_match in search_result.decisions:
            decision = decision_match.entry
            row = [escape(decision.id), escape(decision.title)]
            if show_snippets:
                row.append(escape(decision_match.snippet))
            if decision_successors:
                successors = decision_successors.get(decision.id, [])
                row.append(escape(format_successor_cell(successors)))
            decisions_table.add_row(*row)
        panel_lines.append(
            text(f"[{COLOR_HEADER} bold]Decisions ({len(search_result.decisions)})[/]")
        )
        panel_lines.append(decisions_table)

    if search_result.constraints:
        if panel_lines:
            panel_lines.append(text(""))
        constraints_table = table(
            show_header=bool(constraint_successors) or show_snippets,
            show_edge=False,
            padding=(0, 1),
        )
        constraints_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
        constraints_table.add_column(_COL_DESCRIPTION, overflow="fold")
        if show_snippets:
            constraints_table.add_column(_COL_MATCH, style=COLOR_DIM, overflow="fold")
        if constraint_successors:
            constraints_table.add_column(SUPERSEDED_HEADER, style=COLOR_WARN, overflow="fold")
        for constraint_match in search_result.constraints:
            constraint = constraint_match.entry
            row = [escape(constraint.id), escape(constraint.description)]
            if show_snippets:
                row.append(escape(constraint_match.snippet))
            if constraint_successors:
                successors = constraint_successors.get(constraint.id, [])
                row.append(escape(format_successor_cell(successors)))
            constraints_table.add_row(*row)
        panel_lines.append(
            text(f"[{COLOR_HEADER} bold]Constraints ({len(search_result.constraints)})[/]")
        )
        panel_lines.append(constraints_table)

    if not panel_lines:
        console.print(text(f'No matches for "{escape(raw_query)}".'))
        return
    console.print(panel(*panel_lines, title=f'Search: "{escape(raw_query)}"'))


def _run_query(
    terms: list[str],
    *,
    max_tokens: int | None = None,
    json_output: bool = False,
    compact: bool = False,
    include_deprecated: bool = True,
    show_snippets: bool = True,
) -> None:
    """Dispatch a query across JSON, compact pack, and human search modes."""
    _validate_max_tokens(max_tokens)
    if json_output or compact or not include_deprecated:
        _run_pack_query(
            terms,
            max_tokens=max_tokens,
            json_output=json_output,
            compact=compact,
        )
        return
    if max_tokens is not None:
        typer.echo(
            "Error: --max-tokens only applies to context-pack output "
            "(-c/--compact, --json, or `query keywords`).",
            err=True,
        )
        raise typer.Exit(code=2)
    _run_human_search(terms, show_snippets=show_snippets)


@query_app.command(name="_query", hidden=True, cls=_DefaultQueryCommand)
def _query(
    terms: list[str] | None = typer.Argument(
        None, help="Search terms or natural-language question (e.g. 'how do we handle auth')"
    ),
    max_tokens: int | None = typer.Option(
        None,
        "--max-tokens",
        help="Total token budget for the pack; overrides both section budgets proportionally",
    ),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Agent-friendly output: summary line plus undecorated pack text",
    ),
) -> None:
    """Search constraints and decisions by natural-language question or keywords."""
    if not terms:
        typer.echo(
            "Error: Missing search terms. "
            "Usage: mementic query [-c/--compact] [--json] <topic or question>",
            err=True,
        )
        raise typer.Exit(code=2)
    _run_query(
        terms,
        max_tokens=max_tokens,
        json_output=json_output,
        compact=compact,
        include_deprecated=True,
        show_snippets=True,
    )


@query_app.command(hidden=True)
def keywords(
    keywords: list[str] = typer.Argument(
        ..., help="Keywords for matching (e.g. auth login session pydantic)"
    ),
    max_tokens: int | None = typer.Option(
        None,
        "--max-tokens",
        help="Total token budget for the pack; overrides both section budgets proportionally",
    ),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Agent-friendly output: summary line plus undecorated pack text",
    ),
) -> None:
    """Return ranked context pack of constraints and decisions matched by keywords."""
    _run_query(
        keywords,
        max_tokens=max_tokens,
        json_output=json_output,
        compact=compact,
        include_deprecated=False,
        show_snippets=False,
    )


@query_app.command()
def file(
    path: str = typer.Argument(..., help="File path to trace evolution for"),
    prefix: bool = typer.Option(False, "--prefix", help="Use prefix matching for entity paths"),
    max_tokens: int = typer.Option(
        DEFAULT_EVOLUTION_MAX_TOKENS,
        "--max-tokens",
        help="Maximum token budget for the decision trace",
    ),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Agent-friendly output: summary line plus undecorated pack text",
    ),
) -> None:
    """Show constraints and decisions affecting a specific file."""
    if max_tokens < 1:
        typer.echo(
            f"Error: --max-tokens must be at least 1 (got {max_tokens}).",
            err=True,
        )
        raise typer.Exit(code=2)
    paths = context.resolve_paths()
    try:
        canonical_path = paths.canonical_entity_path(path)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    # Canonicalizing runs the path through Path, which drops a trailing
    # separator. Stored entity paths never end with one, so the separator is
    # what bounds a prefix match to a directory rather than a sibling name
    # (``repo-a/src`` vs ``repo-a/src-legacy``); restore it for directory
    # prefixes.
    if prefix and path.strip().endswith(("/", "\\")) and canonical_path:
        if not canonical_path.endswith("/"):
            canonical_path += "/"
    with context.resolve_store(paths) as store:
        constraints = store.get_constraints_for_path(
            canonical_path, prefix=prefix, path_exists=paths.entity_exists
        )
        decisions = store.get_decisions_for_path(
            canonical_path, prefix=prefix, path_exists=paths.entity_exists
        )

    if json_output:
        result = format_file_history_json(canonical_path, decisions, constraints)
        typer.echo(json.dumps(result, indent=2, default=str))
        return

    evolution_text = format_evolution(canonical_path, decisions, max_tokens=max_tokens)
    if constraints:
        evolution_text += "\n\n### Constraints\n"
        for constraint in constraints:
            evolution_text += format_constraint_line(constraint) + "\n"
    typer.echo(
        f"[mementic: {len(constraints)} constraints, {len(decisions)} decisions | {canonical_path}]"
    )
    if compact:
        typer.echo(sanitize(evolution_text))
        return

    from mementic.console import console, escape, markdown, panel

    console.print(panel(markdown(evolution_text), title=f"File history: {escape(canonical_path)}"))


@query_app.command(hidden=True)
def search(
    terms: list[str] = typer.Argument(
        ..., help="Search terms for titles, rationales, and descriptions"
    ),
) -> None:
    """Full-text search across decisions and constraints.

    Deprecated entries stay searchable.
    """
    _run_query(terms, include_deprecated=True, show_snippets=False)


@query_app.command()
def stats() -> None:
    """Show graph statistics."""
    from mementic.console import console, kv_table, panel

    with context.resolve_store() as store:
        graph_stats = store.stats()
    stats_table = kv_table()
    stats_table.add_column("Metric", style="bold", width=20)
    stats_table.add_column("Value", justify="right")
    labels = {
        "decisions": "Decisions",
        "constraints": "Constraints",
        "paths": "Entry paths",
        "deprecated": "Deprecated",
    }
    for key, value in graph_stats.items():
        stats_table.add_row(labels.get(key, key.title()), str(value))
    console.print(panel(stats_table, title="Graph statistics"))


query_app.command(name="files")(files)
