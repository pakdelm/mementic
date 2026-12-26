"""The init command."""

from __future__ import annotations

import os
from pathlib import Path

import typer

from mementic.cli import context
from mementic.console import (
    COLOR_DIM,
    COLOR_HEADER,
    COLOR_PATH,
    COLOR_WARN,
    console,
    escape,
    panel,
    rule,
    text,
)
from mementic.inject import GITIGNORE_MEMORY_DIR_HINT, is_memory_dir_gitignored, sync_enforcement
from mementic.paths import ProjectPaths, display_path

_GITIGNORE_WARNING: str = f"Warning: {GITIGNORE_MEMORY_DIR_HINT}"


def _resolve_target_path(target: str | None, paths: ProjectPaths) -> Path:
    """Resolve and normalize the target instruction file path.

    Args:
        target: Raw ``--target`` value from the CLI, or ``None`` for ``AGENTS.md``.
        paths: Resolved project paths for the current invocation.

    Returns:
        Normalized target instruction file path.

    Raises:
        ValueError: If ``target`` is empty, whitespace-only, or points to an
            existing directory.
    """
    if target is None:
        return paths.agents_md

    stripped = target.strip()
    if not stripped:
        raise ValueError("--target cannot be empty.")

    expanded = Path(stripped).expanduser()
    candidate = expanded if expanded.is_absolute() else paths.base_dir / expanded
    resolved = Path(os.path.normpath(str(candidate)))
    if resolved.is_dir():
        raise ValueError("--target must be a file path, not a directory.")
    return resolved


def init(
    rules_only: bool = typer.Option(
        False,
        "--rules-only",
        help="Create .mementic/rules/ without touching instruction files",
    ),
    target: str | None = typer.Option(
        None,
        "--target",
        metavar="PATH",
        help="Target instruction file to sync (supports ~ expansion; defaults to AGENTS.md).",
    ),
) -> None:
    """Initialize mementic in the current directory.

    Creates ``.mementic/rules/`` when missing (idempotent) and syncs the
    enforcement section in the target instruction file (``AGENTS.md`` by
    default, or the path passed to ``--target``). ``--rules-only`` skips
    the instruction sync and is mutually exclusive with ``--target``. Does
    not modify ``.gitignore``; warns if ``.gitignore`` still ignores
    ``.mementic/``. Always initializes in CWD without walking up to an
    ancestor store.
    """
    if rules_only and target is not None:
        typer.echo("Error: --target and --rules-only are mutually exclusive.", err=True)
        raise typer.Exit(code=1)

    paths = context.resolve_paths(walk_up=False)
    try:
        target_path = _resolve_target_path(target, paths)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    created = not paths.rules_dir.is_dir()
    if created:
        try:
            paths.rules_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    rules_label = display_path(paths.rules_dir, paths.base_dir)
    target_label = display_path(target_path, paths.base_dir)
    enforcement_note = (
        "Skipped instruction file enforcement block (--rules-only)."
        if rules_only
        else sync_enforcement(target_path, label=target_label)
    )
    rules_state = "created" if created else "already exists"

    extra = (
        (text(f"[{COLOR_WARN}]{escape(_GITIGNORE_WARNING)}[/]"),)
        if is_memory_dir_gitignored(paths.base_dir)
        else ()
    )
    console.print(
        panel(
            text(
                f"[{COLOR_HEADER} bold]Rules[/]: "
                f"[{COLOR_PATH}]{escape(rules_label)}[/] "
                f"[{COLOR_DIM}]({rules_state})[/]"
            ),
            rule(),
            text(escape(enforcement_note)),
            *extra,
            title="Mementic initialized",
        )
    )
