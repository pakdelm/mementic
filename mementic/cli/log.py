"""The log command."""

from __future__ import annotations

import json
from typing import Any, Protocol

import typer

from mementic.cli import context
from mementic.cli.paging import (
    DEFAULT_OFFSET,
    Page,
    build_page,
    format_page_footer,
    format_tsv_row,
)
from mementic.text import format_timestamp

_LOG_COMMAND: str = "mementic log"

_COL_TIMESTAMP: str = "Timestamp (UTC)"
_COL_ACTION: str = "Action"
_COL_RULE_ID: str = "Rule ID"
_COL_SUMMARY: str = "Summary"

_WIDTH_TIMESTAMP: int = 16
_WIDTH_ACTION: int = 10


class _AuditRow(Protocol):
    """Minimal row interface consumed by audit log renderers."""

    def __getitem__(self, key: str) -> Any: ...


AuditPage = Page[_AuditRow]


def _parse_details(raw: object) -> object:
    """Decode JSON audit details when stored as a JSON string."""
    if not isinstance(raw, (str, bytes)):
        return raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _summary_from_details(details: object) -> str:
    """Extract a one-line summary from an audit-log details payload."""
    if isinstance(details, dict) and "title" in details:
        return str(details["title"])
    if isinstance(details, dict) and "description" in details:
        return str(details["description"])
    if isinstance(details, dict) and "relation" in details:
        return f"{details.get('source', '')} -> {details.get('target', '')} ({details['relation']})"
    if isinstance(details, str):
        return details
    return "-"


def _render_compact(page: AuditPage) -> None:
    """Emit tab-separated audit rows without Rich imports or markup escaping."""
    for row in page.items:
        summary = _summary_from_details(_parse_details(row["details"]))
        typer.echo(
            format_tsv_row(
                (
                    format_timestamp(row["timestamp"]),
                    str(row["action"]),
                    str(row["entity_id"]),
                    summary,
                )
            )
        )


def _render_rich(page: AuditPage) -> None:
    """Render audit rows as a Rich table inside a panel with an optional page footer."""
    from mementic.cli.views import ellipsize
    from mementic.console import (
        COLOR_DIM,
        COLOR_FAIL,
        COLOR_ID,
        COLOR_SUCCESS,
        COLOR_WARN,
        console,
        escape,
        panel,
        table,
        text,
    )

    if page.total == 0:
        console.print(text("No changes recorded yet."))
        return
    if not page.items:
        console.print(
            text(f"[{COLOR_DIM}]No entries at offset {page.offset} ({page.total} total).[/]")
        )
        return

    action_styles = {
        "add": COLOR_SUCCESS,
        "remove": COLOR_FAIL,
        "deprecate": COLOR_WARN,
        "update": COLOR_SUCCESS,
    }

    audit_table = table()
    audit_table.add_column(_COL_TIMESTAMP, style=COLOR_DIM, no_wrap=True, width=_WIDTH_TIMESTAMP)
    audit_table.add_column(_COL_ACTION, no_wrap=True, width=_WIDTH_ACTION)
    audit_table.add_column(_COL_RULE_ID, style=COLOR_ID, overflow="fold")
    audit_table.add_column(
        _COL_SUMMARY,
        no_wrap=True,
        overflow="ellipsis",
        width=context.DEFAULT_LOG_SUMMARY_WIDTH,
    )
    for row in page.items:
        action = row["action"]
        details = _parse_details(row["details"])
        action_style = action_styles.get(action, "")
        action_text = f"[{action_style}]{action}[/]" if action_style else action
        audit_table.add_row(
            format_timestamp(row["timestamp"]),
            action_text,
            escape(row["entity_id"]),
            ellipsize(
                escape(_summary_from_details(details)),
                context.DEFAULT_LOG_SUMMARY_WIDTH,
            ),
        )
    console.print(panel(audit_table, title=f"Audit log ({page.shown} of {page.total})"))
    footer = format_page_footer(page, _LOG_COMMAND)
    if footer is not None:
        console.print(text(f"[{COLOR_DIM}]{escape(footer)}[/]"))


def log(
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--n",
        "-n",
        min=0,
        help="Number of log entries to show (0 for all)",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        min=0,
        help="Number of newest entries to skip",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """Show recent graph changes from the audit log."""
    with context.resolve_store() as store:
        rows = store.get_audit_entries(limit=n, offset=offset)
        total = store.count_audit_entries()
    page: AuditPage = build_page(rows, total=total, n=n, offset=offset)
    if compact:
        _render_compact(page)
        return
    _render_rich(page)
