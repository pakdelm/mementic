"""Shared CLI context: resolved paths, store opening, and defaults."""

from __future__ import annotations

import typer

from mementic.paths import ProjectPaths
from mementic.store import RuleFormatError, RuleStore

DEFAULT_PAGE_SIZE: int = 20


def resolve_paths(*, walk_up: bool = True) -> ProjectPaths:
    """Resolve project and store paths for this invocation."""
    return ProjectPaths.from_cwd(walk_up=walk_up)


def resolve_store(paths: ProjectPaths | None = None) -> RuleStore:
    """Open the resolved plain-text rules store.

    Exits cleanly when ``.mementic/rules/`` is missing so read/write commands
    do not silently create a store. ``mementic init`` is the only creation path.

    Args:
        paths: Optional resolved paths. Resolved from CWD when omitted.

    Returns:
        An open :class:`RuleStore`.

    Raises:
        typer.Exit: When the rules directory does not exist or cannot be opened.
    """
    resolved = paths or resolve_paths()
    if not resolved.rules_dir.is_dir():
        typer.echo(
            f"Error: no mementic rules store in {resolved.base_dir}. "
            "Run 'mementic init' here, or cd to the directory that owns .mementic.",
            err=True,
        )
        raise typer.Exit(code=1)
    try:
        return RuleStore(resolved.rules_dir, resolved.archive_dir)
    except (RuleFormatError, OSError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
