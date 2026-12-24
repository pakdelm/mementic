"""Batched ``mementic query files`` subcommand.

Queries several paths in one invocation, deduplicates canonical paths, and
emits a single merged rule pack.
"""

from __future__ import annotations

from collections.abc import Sequence

import typer

from mementic.cli import context
from mementic.context import format_rule_merged_history
from mementic.store import RuleFormatError
from mementic.text import sanitize

_SUMMARY_PATH_LIMIT: int = 3


def _format_paths_summary(paths: Sequence[str]) -> str:
    """Summarize queried paths for the compact summary line.

    Args:
        paths: Unique canonical paths in argument order.

    Returns:
        ``"<K> path(s): p1, p2, p3"`` truncated to the first three paths,
        with ``" (+R more)"`` appended when ``K`` exceeds the limit.
    """
    count = len(paths)
    noun = "path" if count == 1 else "paths"
    shown = ", ".join(paths[:_SUMMARY_PATH_LIMIT])
    label = f"{count} {noun}: {shown}"
    if count > _SUMMARY_PATH_LIMIT:
        label += f" (+{count - _SUMMARY_PATH_LIMIT} more)"
    return label


def files(
    paths: list[str] = typer.Argument(..., help="One or more file paths to inspect"),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Agent-friendly output: summary line plus undecorated pack text",
    ),
) -> None:
    """Show active rules and rejected alternatives affecting one or more files."""
    project_paths = context.resolve_paths()
    try:
        canonical_paths = [project_paths.canonical_entity_path(raw) for raw in paths]
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    unique_paths = list(dict.fromkeys(canonical_paths))

    with context.resolve_store(project_paths) as store:
        try:
            matched_rules, unmatched_paths = store.get_rules_for_paths(unique_paths)
        except (RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    body = format_rule_merged_history(
        unique_paths,
        matched_rules,
        unmatched_paths=unmatched_paths,
        path_exists=project_paths.entity_exists,
    )
    path_label = _format_paths_summary(unique_paths)
    typer.echo(f"[mementic: {len(matched_rules)} rules | {path_label}]")
    if compact:
        typer.echo(sanitize(body))
        return

    from mementic.console import console, escape, markdown, panel

    console.print(panel(markdown(body), title=f"Files rules: {escape(path_label)}"))
