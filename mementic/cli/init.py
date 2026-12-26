"""The init command."""

from __future__ import annotations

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
from mementic.paths import display_path

_GITIGNORE_WARNING: str = f"Warning: {GITIGNORE_MEMORY_DIR_HINT}"


def init(
    rules_only: bool = typer.Option(
        False,
        "--rules-only",
        help="Create .mementic/rules/ without touching AGENTS.md",
    ),
) -> None:
    """Initialize mementic in the current directory.

    Creates ``.mementic/rules/`` when missing (idempotent) and syncs the
    enforcement section in ``AGENTS.md``. ``--rules-only`` skips the
    ``AGENTS.md`` sync. Does not modify ``.gitignore``; warns if
    ``.gitignore`` still ignores ``.mementic/``. Always initializes in CWD
    without walking up to an ancestor store.
    """
    paths = context.resolve_paths(walk_up=False)
    created = not paths.rules_dir.is_dir()
    if created:
        try:
            paths.rules_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    rules_label = display_path(paths.rules_dir, paths.base_dir)
    agents_label = display_path(paths.agents_md, paths.base_dir)
    enforcement_note = (
        "Skipped AGENTS.md enforcement block (--rules-only)."
        if rules_only
        else sync_enforcement(paths.agents_md, label=agents_label)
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
