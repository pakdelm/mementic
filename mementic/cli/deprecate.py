"""The deprecate command."""

from __future__ import annotations

import typer

from mementic.cli import context
from mementic.console import (
    COLOR_DIM,
    COLOR_ID,
    COLOR_SUCCESS,
    console,
    escape,
    text,
)
from mementic.entries import RuleWriter
from mementic.paths import display_path
from mementic.refs import AmbiguousRefError
from mementic.store import RuleFormatError


def deprecate(
    ids: list[str] = typer.Argument(
        ...,
        help="Rule slugs or unique prefixes to deprecate (min 3 chars, case-insensitive)",
    ),
    reason: str = typer.Option("", "--reason", "-r", help="Reason for deprecation"),
) -> None:
    """Move one or more active rules from ``.mementic/rules/`` to ``.mementic/archive/``.

    Records ``deprecated_at`` and optional ``deprecated_reason`` in frontmatter
    while preserving the Markdown body verbatim. All references are resolved
    before any file is moved so an invalid or ambiguous prefix mutates nothing.
    """
    paths = context.resolve_paths()
    with context.resolve_store(paths) as store:
        try:
            result = RuleWriter(store, base_dir=paths.base_dir).deprecate_rules(
                ids,
                reason=reason or None,
            )
        except (AmbiguousRefError, ValueError, RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    for outcome in result.outcomes:
        archive_label = display_path(outcome.archive_path, paths.base_dir)
        if outcome.reason:
            console.print(
                text(
                    f"Deprecated [{COLOR_ID}]{escape(outcome.rule_id)}[/] "
                    f"[{COLOR_DIM}]({escape(archive_label)})[/]: {escape(outcome.reason)}"
                )
            )
        else:
            console.print(
                text(
                    f"Deprecated [{COLOR_ID}]{escape(outcome.rule_id)}[/] "
                    f"[{COLOR_DIM}]({escape(archive_label)})[/]."
                )
            )

    if len(result.outcomes) > 1:
        count = len(result.outcomes)
        console.print(text(f"Summary: [{COLOR_SUCCESS}]{count} deprecated[/]"))
