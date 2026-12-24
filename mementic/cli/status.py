"""The status command."""

from __future__ import annotations

import typer

from mementic.cli import context
from mementic.console import (
    COLOR_DIM,
    COLOR_FAIL,
    COLOR_PATH,
    COLOR_SUCCESS,
    COLOR_WARN,
    STATUS_FAIL,
    STATUS_OK,
    STATUS_WARN,
    console,
    escape,
    panel,
    rule,
    table,
    text,
)
from mementic.health import check_rules_health
from mementic.paths import display_path


def status() -> None:
    """Show health checklist for mementic."""
    paths = context.resolve_paths()
    rules_state = "present" if paths.rules_dir.is_dir() else "not initialized"
    rules_label = display_path(paths.rules_dir, paths.base_dir)
    items = check_rules_health(
        paths.base_dir,
        rules_dir=paths.rules_dir,
        archive_dir=paths.archive_dir,
    )

    health_table = table(show_header=False, show_edge=False, padding=(0, 1))
    health_table.add_column("Status", width=7)
    health_table.add_column("Check", style="bold")
    health_table.add_column("Hint", style=COLOR_DIM)
    ok_count = 0
    has_failure = False
    for item in items:
        if item.status == "ok":
            health_table.add_row(
                f"[{COLOR_SUCCESS}]{STATUS_OK}[/]",
                escape(item.label),
                escape(item.hint or ""),
            )
            ok_count += 1
        elif item.status == "warn":
            health_table.add_row(
                f"[{COLOR_WARN}]{STATUS_WARN}[/]",
                escape(item.label),
                escape(item.hint or ""),
            )
        else:
            health_table.add_row(
                f"[{COLOR_FAIL}]{STATUS_FAIL}[/]",
                escape(item.label),
                escape(item.hint or ""),
            )
            has_failure = True

    console.print(
        panel(
            text(
                f"[{COLOR_DIM}]Rules[/]: [{COLOR_PATH}]{escape(rules_label)}[/] "
                f"[{COLOR_DIM}]({rules_state})[/]"
            ),
            rule(),
            health_table,
            rule(),
            text(f"[{COLOR_DIM}]{ok_count}/{len(items)} checks passed[/]"),
            title="Status",
        )
    )
    if has_failure:
        raise typer.Exit(code=1)
