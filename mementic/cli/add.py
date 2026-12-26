"""Flat add and reject commands for plain-text rules."""

from __future__ import annotations

import typer

from mementic.cli import context
from mementic.cli.views import rule_add_summary
from mementic.console import console, text
from mementic.entries import RuleWriter
from mementic.paths import display_path
from mementic.store import RuleFormatError


def add(
    statement: str = typer.Argument(..., help="Architectural rule statement."),
    why: str = typer.Option(..., "--why", help="Why this rule exists."),
    scope: list[str] | None = typer.Option(
        None,
        "--scope",
        "-s",
        help="Scoped file or directory path. Repeat to bind multiple paths.",
    ),
    rule_id: str | None = typer.Option(
        None,
        "--id",
        help="Explicit rule slug. Auto-generated from statement if omitted.",
    ),
) -> None:
    """Record a new active architectural rule in ``.mementic/rules/<slug>.md``."""
    paths = context.resolve_paths()
    with context.resolve_store(paths) as store:
        try:
            rule, written_path = RuleWriter(
                store, base_dir=paths.base_dir, input_dir=paths.cwd
            ).add_rule(
                statement,
                why=why,
                scope=scope or (),
                rule_id=rule_id,
            )
        except (ValueError, RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    console.print(text(rule_add_summary(rule, display_path(written_path, paths.base_dir))))


def reject(
    proposal: str = typer.Argument(..., help="Rejected proposal or approach."),
    why: str = typer.Option(..., "--why", help="Why this proposal was rejected."),
    instead: str = typer.Option(
        "",
        "--instead",
        help="Recommended alternative approach.",
    ),
    scope: list[str] | None = typer.Option(
        None,
        "--scope",
        "-s",
        help="Scoped file or directory path. Repeat to bind multiple paths.",
    ),
    rule_id: str | None = typer.Option(
        None,
        "--id",
        help="Explicit rule slug. Auto-generated from proposal if omitted.",
    ),
) -> None:
    """Record a rejected architectural alternative in ``.mementic/rules/<slug>.md``."""
    paths = context.resolve_paths()
    with context.resolve_store(paths) as store:
        try:
            rule, written_path = RuleWriter(
                store, base_dir=paths.base_dir, input_dir=paths.cwd
            ).reject_rule(
                proposal,
                why=why,
                instead=instead,
                scope=scope or (),
                rule_id=rule_id,
            )
        except (ValueError, RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    console.print(text(rule_add_summary(rule, display_path(written_path, paths.base_dir))))
