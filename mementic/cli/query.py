"""Query commands and their context-pack rendering.

Every query emits one plain ``[mementic: ...]`` summary line for the
agent-enforcement contract.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import typer
from typer.core import TyperCommand, TyperGroup

if TYPE_CHECKING:
    from typer._click import (
        Context as ClickContext,
        HelpFormatter as ClickHelpFormatter,
        Parameter as ClickParameter,
    )

from mementic.cli import context
from mementic.cli.query_files import files
from mementic.context import (
    CONTEXT_PACK_DEFAULT_MAX_TOKENS,
    build_rule_context_pack,
    format_rule_file_history,
)
from mementic.store import RuleFormatError
from mementic.text import sanitize

_USAGE_PREFIX: str = "Usage: "
_FREE_TEXT_METAVAR: str = "<topic or question>"
_FREE_TEXT_USAGE_ARGS: str = f"[OPTIONS] {_FREE_TEXT_METAVAR}"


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

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._formatting_help: bool = False

    def parse_args(self, ctx: ClickContext, args: list[str]) -> list[str]:
        """Route non-subcommand invocations and option-first queries to ``_query``."""
        if args and args[0] not in ("-h", "--help") and args[0] not in self.commands:
            args = [self.DEFAULT_COMMAND_NAME, *args]
        return super().parse_args(ctx, args)

    def format_usage(self, ctx: ClickContext, formatter: ClickHelpFormatter) -> None:
        """Render usage lines for both free-text queries and subcommands."""
        formatter.write_usage(
            ctx.command_path,
            _FREE_TEXT_USAGE_ARGS,
            prefix=_USAGE_PREFIX,
        )
        formatter.write_usage(
            ctx.command_path,
            self.subcommand_metavar,
            prefix=" " * len(_USAGE_PREFIX),
        )

    def format_help(self, ctx: ClickContext, formatter: ClickHelpFormatter) -> None:
        """Render group help including the default query command's visible parameters."""
        previous = self._formatting_help
        self._formatting_help = True
        try:
            super().format_help(ctx, formatter)
        finally:
            self._formatting_help = previous

    def get_params(self, ctx: ClickContext) -> list[ClickParameter]:
        """Prepend non-hidden default query parameters while formatting group help."""
        params = super().get_params(ctx)
        if not self._formatting_help:
            return params
        default_cmd = self.commands.get(self.DEFAULT_COMMAND_NAME)
        if default_cmd is None:
            return params
        forwarded = [param for param in default_cmd.params if not getattr(param, "hidden", False)]
        return [*forwarded, *params]


query_app = typer.Typer(
    cls=QueryTyperGroup,
    help="Search and retrieve from the rules store",
)


def _run_rule_query(terms: list[str], *, compact: bool) -> None:
    """Run a unified active-rules context-pack query for both Rich and compact modes."""
    paths = context.resolve_paths()
    with context.resolve_store(paths) as store:
        try:
            active_rules = store.list_rules(archived=False)
        except (RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    result = build_rule_context_pack(
        active_rules,
        max_tokens=CONTEXT_PACK_DEFAULT_MAX_TOKENS,
        keywords=terms,
        path_exists=paths.entity_exists,
    )
    stats = result.stats
    display_terms = result.normalized_terms or terms
    kw_list = ", ".join(display_terms)
    typer.echo(f"[mementic: {stats.shown_rules} of {stats.matched_rules} rules | {kw_list}]")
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

    summary = text(f"[{COLOR_DIM}]{stats.shown_rules} of {stats.matched_rules} rules[/]")
    console.print(
        panel(
            summary,
            rule(),
            markdown(result.text),
            title=f"Context pack: {escape(kw_list)}",
        )
    )


@query_app.command(name="_query", hidden=True, cls=_DefaultQueryCommand)
def _query(
    terms: list[str] | None = typer.Argument(
        None,
        metavar=_FREE_TEXT_METAVAR,
        help="Search terms or natural-language question (e.g. 'how do we handle auth')",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Agent-friendly output: summary line plus undecorated pack text",
    ),
) -> None:
    """Search active rules and rejected alternatives by natural-language question or keywords."""
    if not terms:
        typer.echo(
            "Error: Missing search terms. "
            f"Usage: mementic query [-c/--compact] {_FREE_TEXT_METAVAR}",
            err=True,
        )
        raise typer.Exit(code=2)
    _run_rule_query(terms, compact=compact)


@query_app.command()
def file(
    path: str = typer.Argument(..., help="File path to inspect scoped rules for"),
    prefix: bool = typer.Option(False, "--prefix", help="Use prefix matching for scope paths"),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Agent-friendly output: summary line plus undecorated pack text",
    ),
) -> None:
    """Show active rules and rejected alternatives affecting a specific file."""
    paths = context.resolve_paths()
    try:
        canonical_path = paths.canonical_entity_path(path)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if prefix and path.strip().endswith(("/", "\\")) and canonical_path:
        if not canonical_path.endswith("/"):
            canonical_path += "/"
    with context.resolve_store(paths) as store:
        try:
            rules = store.get_rules_for_path(canonical_path, prefix=prefix)
        except (RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    body = format_rule_file_history(canonical_path, rules, path_exists=paths.entity_exists)
    typer.echo(f"[mementic: {len(rules)} rules | {canonical_path}]")
    if compact:
        typer.echo(sanitize(body))
        return

    from mementic.console import console, escape, markdown, panel

    console.print(panel(markdown(body), title=f"File rules: {escape(canonical_path)}"))


@query_app.command()
def stats() -> None:
    """Show rules store statistics."""
    from mementic.console import console, kv_table, panel

    with context.resolve_store() as store:
        try:
            rule_stats = store.stats()
        except (RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    stats_table = kv_table()
    stats_table.add_column("Metric", style="bold", width=20)
    stats_table.add_column("Value", justify="right")
    labels = {
        "rules": "Rules",
        "rejected": "Rejected",
        "scoped_paths": "Scoped paths",
        "archived": "Archived",
    }
    for key, value in rule_stats.items():
        stats_table.add_row(labels.get(key, key.title()), str(value))
    console.print(panel(stats_table, title="Rules statistics"))


query_app.command(name="files")(files)
