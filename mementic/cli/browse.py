"""Browse commands: flat ``list`` and ``history`` over plain-text rules."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

import typer

from mementic.cli import context
from mementic.cli.paging import (
    DEFAULT_OFFSET,
    Page,
    format_page_footer,
    format_tsv_row,
    slice_page,
)
from mementic.models import VALID_RULE_KINDS
from mementic.refs import AmbiguousRefError, resolve_rule_ref
from mementic.store import RuleFormatError

if TYPE_CHECKING:
    from typing import TypeAlias

    from mementic.models import Rule, RuleKind

    RulePage: TypeAlias = Page[Rule]

_LIST_COMMAND: str = "mementic list"
_HISTORY_COMMAND: str = "mementic history"

_COL_KIND: str = "Kind"
_COL_ID: str = "ID"
_COL_DATE: str = "Date"
_COL_DEPRECATED: str = "Deprecated"
_COL_STATEMENT: str = "Statement"
_COL_REASON: str = "Reason"

_WIDTH_KIND: int = 8
_WIDTH_DATE: int = 10


def _validate_kind(kind: str | None) -> RuleKind | None:
    """Validate ``--kind``, exiting cleanly on an unknown value."""
    if kind is None:
        return None
    normalized = kind.strip().lower()
    if normalized not in VALID_RULE_KINDS:
        typer.echo(
            f"Error: Invalid kind '{kind}'. Valid: {', '.join(sorted(VALID_RULE_KINDS))}",
            err=True,
        )
        raise typer.Exit(code=1)
    return cast(Literal["rule", "rejected"], normalized)


def _render_empty_or_offset(page: Page[Any], empty_message: str) -> bool:
    """Print an empty-result or past-end notice and return True if no table should render."""
    from mementic.console import COLOR_DIM, console, text

    if page.total == 0:
        console.print(text(empty_message))
        return True
    if not page.items:
        console.print(
            text(f"[{COLOR_DIM}]No entries at offset {page.offset} ({page.total} total).[/]")
        )
        return True
    return False


def _print_panel_with_footer(
    *renderables: Any,
    title: str,
    page: Page[Any],
    command: str,
) -> None:
    """Print a Rich panel and a dimmed pagination footer when results are truncated."""
    from mementic.console import COLOR_DIM, console, escape, panel, text

    console.print(panel(*renderables, title=title))
    footer = format_page_footer(page, command)
    if footer is not None:
        console.print(text(f"[{COLOR_DIM}]{escape(footer)}[/]"))


def _render_list_compact(page: RulePage, *, archived: bool) -> None:
    """Emit tab-separated rule rows without Rich imports or markup escaping."""
    for rule in page.items:
        if archived:
            date = (rule.deprecated_at or rule.created_at)[:10]
            fields = [rule.kind, rule.id, date, rule.statement, rule.deprecated_reason or ""]
        else:
            date = rule.created_at[:10] if rule.created_at else ""
            fields = [rule.kind, rule.id, date, rule.statement]
        typer.echo(format_tsv_row(fields))


def _render_list_rich(page: RulePage, *, archived: bool, command: str) -> None:
    """Render rules as a Rich table inside a panel with an optional page footer."""
    empty_message = "No archived rules found." if archived else "No rules found."
    if _render_empty_or_offset(page, empty_message):
        return

    from mementic.cli.views import format_rule_kind_badge
    from mementic.console import COLOR_DIM, COLOR_ID, escape, table

    rules_table = table()
    rules_table.add_column(_COL_KIND, width=_WIDTH_KIND, no_wrap=True)
    rules_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
    rules_table.add_column(
        _COL_DEPRECATED if archived else _COL_DATE,
        style=COLOR_DIM,
        no_wrap=True,
        width=_WIDTH_DATE,
    )
    rules_table.add_column(_COL_STATEMENT, overflow="fold")
    if archived:
        rules_table.add_column(_COL_REASON, style=COLOR_DIM, overflow="fold")

    for rule in page.items:
        badge = format_rule_kind_badge(rule)
        if archived:
            date = (rule.deprecated_at or rule.created_at)[:10]
            reason = rule.deprecated_reason or ""
            rules_table.add_row(
                badge,
                escape(rule.id),
                date,
                escape(rule.statement),
                escape(reason) if reason else f"[{COLOR_DIM}]no reason recorded[/]",
            )
        else:
            date = rule.created_at[:10] if rule.created_at else ""
            rules_table.add_row(badge, escape(rule.id), date, escape(rule.statement))

    title_prefix = "Archived rules" if archived else "Rules"
    _print_panel_with_footer(
        rules_table,
        title=f"{title_prefix} ({page.shown} of {page.total})",
        page=page,
        command=command,
    )


def list_rules(
    kind: str | None = typer.Option(
        None,
        "--kind",
        help="Filter by kind: rule or rejected",
    ),
    archived: bool = typer.Option(
        False,
        "--archived",
        help="List archived rules from .mementic/archive/ instead of active rules",
    ),
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--limit",
        "-n",
        min=0,
        help="Maximum number of rules to show. Pass 0 for all.",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        "-o",
        min=0,
        help="Number of newest rules to skip.",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """List active or archived rules in a scannable table."""
    validated_kind = _validate_kind(kind)
    with context.resolve_store() as store:
        try:
            rules = store.list_rules(archived=archived, kind=validated_kind)
        except (RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    if archived:
        rules.sort(key=lambda rule: rule.id)
        rules.sort(key=lambda rule: rule.deprecated_at or "", reverse=True)
    else:
        rules.sort(key=lambda rule: rule.id)
        rules.sort(key=lambda rule: rule.created_at, reverse=True)
    page = slice_page(rules, n=n, offset=offset)
    if compact:
        _render_list_compact(page, archived=archived)
        return

    command = _LIST_COMMAND
    if validated_kind is not None:
        command = f"{command} --kind {validated_kind}"
    if archived:
        command = f"{command} --archived"
    _render_list_rich(page, archived=archived, command=command)


def _render_history_all_compact(page: RulePage) -> None:
    """Emit tab-separated archived rule rows without Rich imports."""
    for rule in page.items:
        typer.echo(
            format_tsv_row(
                (
                    rule.deprecated_at or "",
                    rule.kind,
                    rule.id,
                    rule.deprecated_reason or "",
                )
            )
        )


def _render_history_all_rich(page: RulePage) -> None:
    """Render archived rules as a Rich table with an optional page footer."""
    if _render_empty_or_offset(page, "No archived rules recorded yet."):
        return

    from mementic.cli.views import format_rule_kind_badge
    from mementic.console import COLOR_DIM, COLOR_ID, escape, table

    dep_table = table()
    dep_table.add_column(_COL_DEPRECATED, style=COLOR_DIM, no_wrap=True, width=_WIDTH_DATE)
    dep_table.add_column(_COL_KIND, width=_WIDTH_KIND, no_wrap=True)
    dep_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
    dep_table.add_column(_COL_REASON, overflow="fold")
    for rule in page.items:
        date = (rule.deprecated_at or "")[:10]
        reason = rule.deprecated_reason or ""
        dep_table.add_row(
            date,
            format_rule_kind_badge(rule),
            escape(rule.id),
            escape(reason) if reason else f"[{COLOR_DIM}]no reason recorded[/]",
        )
    _print_panel_with_footer(
        dep_table,
        title=f"Archived rules ({page.shown} of {page.total})",
        page=page,
        command=_HISTORY_COMMAND,
    )


def _render_history_one_compact(rule: Rule) -> None:
    """Emit one resolved rule's lifecycle record as TSV without Rich imports."""
    status = "archived" if rule.archived else "active"
    typer.echo(
        format_tsv_row(
            (
                status,
                rule.kind,
                rule.id,
                rule.deprecated_at or rule.created_at,
                rule.deprecated_reason or "",
                rule.statement,
            )
        )
    )


def _render_history_one_rich(rule: Rule) -> None:
    """Render one resolved active or archived rule as a Rich detail panel."""
    from mementic.cli.views import format_rule_kind_badge
    from mementic.console import (
        COLOR_DIM,
        COLOR_ID,
        COLOR_SUCCESS,
        COLOR_WARN,
        console,
        escape,
        kv_table,
        panel,
    )

    detail = kv_table()
    detail.add_column("Field", style="bold", width=12)
    detail.add_column("Value", overflow="fold")

    status_markup = f"[{COLOR_WARN}]archived[/]" if rule.archived else f"[{COLOR_SUCCESS}]active[/]"
    detail.add_row("Status", status_markup)
    detail.add_row("Kind", format_rule_kind_badge(rule))
    detail.add_row("ID", f"[{COLOR_ID}]{escape(rule.id)}[/]")
    if rule.created_at:
        detail.add_row("Created", escape(rule.created_at))
    if rule.archived:
        if rule.deprecated_at:
            detail.add_row("Deprecated", escape(rule.deprecated_at))
        detail.add_row(
            "Reason",
            escape(rule.deprecated_reason)
            if rule.deprecated_reason
            else f"[{COLOR_DIM}]no reason recorded[/]",
        )
    if rule.scope:
        detail.add_row("Scope", escape(", ".join(rule.scope)))
    detail.add_row("Statement", escape(rule.statement))
    if rule.why:
        detail.add_row("Why", escape(rule.why))
    if rule.instead:
        detail.add_row("Instead", escape(rule.instead))

    console.print(panel(detail, title=f"History: {escape(rule.id)}"))


def history(
    slug: str | None = typer.Argument(
        None,
        help=(
            "Rule slug or unique prefix of at least 3 characters, active or archived. "
            "Omit to list archived rules."
        ),
    ),
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--limit",
        "-n",
        min=0,
        help="Maximum number of records to show. Pass 0 for all.",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        "-o",
        min=0,
        help="Number of records to skip.",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """Show archived rules from ``.mementic/archive/`` or inspect one rule by slug/prefix."""
    with context.resolve_store() as store:
        if slug is None:
            try:
                archived_rules = store.list_rules(archived=True)
            except (RuleFormatError, OSError) as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(code=1) from exc
            archived_rules.sort(key=lambda rule: rule.id)
            archived_rules.sort(key=lambda rule: rule.deprecated_at or "", reverse=True)
            page = slice_page(archived_rules, n=n, offset=offset)
            if compact:
                _render_history_all_compact(page)
                return
            _render_history_all_rich(page)
            return

        try:
            resolved = resolve_rule_ref(store, slug, include_archived=True)
        except (AmbiguousRefError, ValueError, RuleFormatError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    if compact:
        _render_history_one_compact(resolved)
        return
    _render_history_one_rich(resolved)
