"""Browse commands: list decisions, constraints, entities, and history."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import typer

from mementic.cli import context
from mementic.cli.paging import (
    DEFAULT_OFFSET,
    Page,
    format_page_footer,
    format_tsv_row,
    slice_page,
)
from mementic.refs import AmbiguousRefError, resolve_store_ref
from mementic.text import format_timestamp

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Protocol, TypeAlias

    from mementic.models import Constraint, Decision

    class _HistoryRow(Protocol):
        def __getitem__(self, key: str) -> Any: ...

    DecisionPage: TypeAlias = Page[tuple[Decision, str | None]]
    ConstraintPage: TypeAlias = Page[tuple[Constraint, str | None]]
    EntityPage: TypeAlias = Page[tuple[str, bool]]
    HistoryPage: TypeAlias = Page[_HistoryRow]

list_app = typer.Typer(help="Browse decisions, constraints, and entities")

_LIST_DECISIONS_COMMAND: str = "mementic list decisions"
_LIST_CONSTRAINTS_COMMAND: str = "mementic list constraints"
_LIST_ENTITIES_COMMAND: str = "mementic list entities"
_HISTORY_COMMAND: str = "mementic history"

_VALID_STATUSES: set[str] = {"accepted", "deprecated", "active"}
_NONE_LABEL: str = "none"
_STATUS_OK_COMPACT: str = "ok"
_STATUS_DEPRECATED_COMPACT: str = "deprecated"
_STATUS_STALE_COMPACT: str = "stale"
_TRAIL_ARROW: str = " -> "
_TRAIL_SEPARATOR: str = ", "

_COL_STATUS: str = ""
_COL_ID: str = "ID"
_COL_DATE: str = "Date"
_COL_TITLE: str = "Title"
_COL_ENFORCED_BY: str = "Enforced By"
_COL_DESCRIPTION: str = "Description"
_COL_PATH: str = "Path"
_COL_AT_UTC: str = "At (UTC)"
_COL_ENTRY: str = "Entry"
_COL_REPLACED_BY: str = "Replaced By"
_COL_REASON: str = "Reason"

_WIDTH_STATUS: int = 6
_WIDTH_DATE: int = 10
_WIDTH_AT_UTC: int = 16
_SUPERSEDED_WIDTH: int = 16


def _validate_status(status: str | None) -> None:
    """Validate --status, exiting on an invalid value."""
    if status and status not in _VALID_STATUSES:
        typer.echo(
            f"Invalid status '{status}'. Valid: {', '.join(sorted(_VALID_STATUSES))}",
            err=True,
        )
        raise typer.Exit(code=1)


def _superseded_label(superseded_by: str | None) -> str:
    """Render the Superseded-by cell: successor ID, ``none``, or blank."""
    if superseded_by is None:
        return ""
    return _NONE_LABEL if superseded_by == "retired" else superseded_by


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


def _replacement_trail(entry_id: str, records: Sequence[_HistoryRow]) -> str:
    """Return the ordered ``entry -> successor -> ...`` ID trail.

    ``records`` arrive chronologically from the store, so successors of one
    entry keep tombstone order. Successors of the same entry share one
    trail position, which renders a split as ``a -> b, c`` while a linear
    chain stays ``x -> y -> z``. Skipping successors already in the trail
    keeps self-replacements and cycles out of the rendered text.

    Args:
        entry_id: The root entry the trail starts from.
        records: Deprecation rows ordered by tombstone stamp.

    Returns:
        The trail with siblings comma-joined and positions arrow-joined,
        root first.
    """
    successors_by_entry: dict[str, list[str]] = {}
    for record in records:
        successor = record["replaced_by"]
        if not successor:
            continue
        siblings = successors_by_entry.setdefault(record["entry_id"], [])
        if successor not in siblings:
            siblings.append(successor)

    positions = [entry_id]
    visited = {entry_id}
    frontier = [entry_id]
    while frontier:
        level: list[str] = []
        for node in frontier:
            for successor in successors_by_entry.get(node, []):
                if successor in visited:
                    continue
                visited.add(successor)
                level.append(successor)
        if not level:
            break
        positions.append(_TRAIL_SEPARATOR.join(level))
        frontier = level
    return _TRAIL_ARROW.join(positions)


def _render_decisions_compact(
    page: DecisionPage,
    *,
    show_superseded: bool,
) -> None:
    """Emit tab-separated decision rows without Rich imports or markup escaping."""
    for decision, superseded_by in page.items:
        date = decision.created_at[:10] if decision.created_at else ""
        status_label = _STATUS_OK_COMPACT if superseded_by is None else _STATUS_DEPRECATED_COMPACT
        fields: list[str] = [status_label, decision.id, date, decision.title]
        if show_superseded:
            fields.append(_superseded_label(superseded_by))
        typer.echo(format_tsv_row(fields))


def _render_decisions_rich(
    page: DecisionPage,
    *,
    show_superseded: bool,
    command: str,
) -> None:
    """Render decisions as a Rich table inside a panel with an optional page footer."""
    if _render_empty_or_offset(page, "No decisions found."):
        return

    from mementic.cli.views import SUPERSEDED_HEADER
    from mementic.console import (
        COLOR_DIM,
        COLOR_ID,
        COLOR_SUCCESS,
        COLOR_WARN,
        STATUS_DEPRECATED,
        STATUS_OK,
        escape,
        table,
    )

    decision_table = table()
    decision_table.add_column(_COL_STATUS, width=_WIDTH_STATUS)
    decision_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
    decision_table.add_column(_COL_DATE, style=COLOR_DIM, no_wrap=True, width=_WIDTH_DATE)
    decision_table.add_column(_COL_TITLE, overflow="fold")
    if show_superseded:
        decision_table.add_column(
            SUPERSEDED_HEADER,
            style=COLOR_WARN,
            overflow="fold",
            min_width=_SUPERSEDED_WIDTH,
        )
    for decision, superseded_by in page.items:
        date = decision.created_at[:10] if decision.created_at else ""
        icon = STATUS_OK if superseded_by is None else STATUS_DEPRECATED
        color = COLOR_SUCCESS if superseded_by is None else COLOR_WARN
        row = [
            f"[{color}]{icon}[/]",
            escape(decision.id),
            date,
            escape(decision.title),
        ]
        if show_superseded:
            superseded_cell = _superseded_label(superseded_by)
            row.append(escape(superseded_cell))
        decision_table.add_row(*row)
    _print_panel_with_footer(
        decision_table,
        title=f"Decisions ({page.shown} of {page.total})",
        page=page,
        command=command,
    )


@list_app.command()
def decisions(
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--n",
        "-n",
        min=0,
        help="Number of decisions to show (0 for all)",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        min=0,
        help="Number of newest decisions to skip",
    ),
    status: str | None = typer.Option(
        None,
        "--status",
        help="Filter by status: accepted, deprecated, active",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """List architectural decisions in a scannable table."""
    _validate_status(status)
    with context.resolve_store() as store:
        pairs = store.get_decisions_with_liveness()
    pairs.reverse()
    if status == "deprecated":
        pairs = [pair for pair in pairs if pair[1] is not None]
    elif status in ("accepted", "active"):
        pairs = [pair for pair in pairs if pair[1] is None]
    show_superseded = status == "deprecated"
    page = slice_page(pairs, n=n, offset=offset)
    if compact:
        _render_decisions_compact(page, show_superseded=show_superseded)
        return
    command = f"{_LIST_DECISIONS_COMMAND} --status {status}" if status else _LIST_DECISIONS_COMMAND
    _render_decisions_rich(page, show_superseded=show_superseded, command=command)


def _render_constraints_compact(
    page: ConstraintPage,
    *,
    show_superseded: bool,
) -> None:
    """Emit tab-separated constraint rows without Rich imports or markup escaping."""
    for constraint, superseded_by in page.items:
        status_label = _STATUS_OK_COMPACT if superseded_by is None else _STATUS_DEPRECATED_COMPACT
        fields: list[str] = [
            status_label,
            constraint.id,
            constraint.enforced_by or "",
            constraint.description,
        ]
        if show_superseded:
            fields.append(_superseded_label(superseded_by))
        typer.echo(format_tsv_row(fields))


def _render_constraints_rich(
    page: ConstraintPage,
    *,
    show_superseded: bool,
    command: str,
) -> None:
    """Render constraints as a Rich table inside a panel with an optional page footer."""
    if _render_empty_or_offset(page, "No constraints found."):
        return

    from mementic.cli.views import SUPERSEDED_HEADER
    from mementic.console import (
        COLOR_DIM,
        COLOR_ID,
        COLOR_SUCCESS,
        COLOR_WARN,
        STATUS_DEPRECATED,
        STATUS_OK,
        escape,
        table,
    )

    show_enforced = any(constraint.enforced_by for constraint, _ in page.items)
    constraint_table = table()
    constraint_table.add_column(_COL_STATUS, width=_WIDTH_STATUS)
    constraint_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
    if show_enforced:
        constraint_table.add_column(_COL_ENFORCED_BY, style=COLOR_DIM, overflow="fold")
    constraint_table.add_column(_COL_DESCRIPTION, overflow="fold")
    if show_superseded:
        constraint_table.add_column(
            SUPERSEDED_HEADER,
            style=COLOR_WARN,
            overflow="fold",
            min_width=_SUPERSEDED_WIDTH,
        )
    for constraint, superseded_by in page.items:
        icon = STATUS_OK if superseded_by is None else STATUS_DEPRECATED
        color = COLOR_SUCCESS if superseded_by is None else COLOR_WARN
        row = [f"[{color}]{icon}[/]", escape(constraint.id)]
        if show_enforced:
            row.append(f"via {escape(constraint.enforced_by)}" if constraint.enforced_by else "")
        row.append(escape(constraint.description))
        if show_superseded:
            superseded_cell = _superseded_label(superseded_by)
            row.append(escape(superseded_cell))
        constraint_table.add_row(*row)
    _print_panel_with_footer(
        constraint_table,
        title=f"Constraints ({page.shown} of {page.total})",
        page=page,
        command=command,
    )


@list_app.command()
def constraints(
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--n",
        "-n",
        min=0,
        help="Number of constraints to show (0 for all)",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        min=0,
        help="Number of newest constraints to skip",
    ),
    status: str | None = typer.Option(
        None,
        "--status",
        help="Filter by status: accepted, deprecated, active",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """List constraints in a scannable table."""
    _validate_status(status)
    with context.resolve_store() as store:
        pairs = store.get_constraints_with_liveness()
    pairs.reverse()
    if status == "deprecated":
        pairs = [pair for pair in pairs if pair[1] is not None]
    elif status in ("accepted", "active"):
        pairs = [pair for pair in pairs if pair[1] is None]
    show_superseded = status == "deprecated"
    page = slice_page(pairs, n=n, offset=offset)
    if compact:
        _render_constraints_compact(page, show_superseded=show_superseded)
        return
    command = (
        f"{_LIST_CONSTRAINTS_COMMAND} --status {status}" if status else _LIST_CONSTRAINTS_COMMAND
    )
    _render_constraints_rich(page, show_superseded=show_superseded, command=command)


def _render_entities_compact(page: EntityPage) -> None:
    """Emit tab-separated entity rows without Rich imports or markup escaping."""
    for path, exists in page.items:
        status_label = _STATUS_OK_COMPACT if exists else _STATUS_STALE_COMPACT
        typer.echo(format_tsv_row((status_label, path)))


def _render_entities_rich(page: EntityPage, *, command: str) -> None:
    """Render entity paths as a Rich table inside a panel with an optional page footer."""
    if _render_empty_or_offset(page, "No entities found."):
        return

    from mementic.console import (
        COLOR_FAIL,
        COLOR_ID,
        COLOR_SUCCESS,
        STATUS_FAIL,
        STATUS_OK,
        escape,
        table,
    )

    entity_table = table()
    entity_table.add_column(_COL_STATUS, width=_WIDTH_STATUS)
    entity_table.add_column(_COL_PATH, style=COLOR_ID, overflow="fold")
    for path, exists in page.items:
        if exists:
            marker = f"[{COLOR_SUCCESS}]{STATUS_OK}[/]"
        else:
            marker = f"[{COLOR_FAIL}]{STATUS_FAIL}[/]"
        entity_table.add_row(marker, escape(path))
    _print_panel_with_footer(
        entity_table,
        title=f"Entities ({page.shown} of {page.total})",
        page=page,
        command=command,
    )


@list_app.command()
def entities(
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--n",
        "-n",
        min=0,
        help="Number of entities to show (0 for all)",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        min=0,
        help="Number of newest entities to skip",
    ),
    stale: bool = typer.Option(
        False,
        "--stale",
        help="Show only paths referencing files that no longer exist",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """List referenced file paths in a scannable table."""
    paths = context.resolve_paths()
    with context.resolve_store(paths) as store:
        all_paths = store.get_all_paths()
    all_paths.reverse()
    items = [(path, paths.entity_exists(path)) for path in all_paths]
    if stale:
        items = [item for item in items if not item[1]]
    page = slice_page(items, n=n, offset=offset)
    if compact:
        _render_entities_compact(page)
        return
    command = f"{_LIST_ENTITIES_COMMAND} --stale" if stale else _LIST_ENTITIES_COMMAND
    _render_entities_rich(page, command=command)


def _render_history_compact(page: HistoryPage) -> None:
    """Emit tab-separated deprecation history rows without Rich imports or markup escaping."""
    for record in page.items:
        typer.echo(
            format_tsv_row(
                (
                    format_timestamp(record["at"]),
                    str(record["entry_id"]),
                    str(record["replaced_by"] or _NONE_LABEL),
                    str(record["reason"] or ""),
                )
            )
        )


def _render_history_all_rich(page: HistoryPage) -> None:
    """Render recent deprecation records as a Rich table with an optional page footer."""
    if _render_empty_or_offset(page, "No deprecation history recorded yet."):
        return

    from mementic.console import COLOR_DIM, COLOR_ID, escape, table

    dep_table = table()
    dep_table.add_column(_COL_AT_UTC, style=COLOR_DIM, no_wrap=True, width=_WIDTH_AT_UTC)
    dep_table.add_column(_COL_ENTRY, style=COLOR_ID, overflow="fold")
    dep_table.add_column(_COL_REASON, overflow="fold")
    for record in page.items:
        reason = record["reason"] or ""
        dep_table.add_row(
            format_timestamp(record["at"]),
            escape(record["entry_id"]),
            escape(reason) if reason else "[dim]no reason recorded[/]",
        )
    _print_panel_with_footer(
        dep_table,
        title=f"Deprecation history ({page.shown} of {page.total})",
        page=page,
        command=_HISTORY_COMMAND,
    )


def _render_history_chain_rich(
    page: HistoryPage,
    *,
    resolved_id: str,
    trail: str,
) -> None:
    """Render one entry's replacement chain as a Rich panel with an optional page footer."""
    from mementic.console import COLOR_DIM, COLOR_ID, escape, rule, table, text

    if _render_empty_or_offset(page, f"No deprecation history for '{escape(resolved_id)}'."):
        return

    dep_table = table()
    dep_table.add_column(_COL_AT_UTC, style=COLOR_DIM, no_wrap=True, width=_WIDTH_AT_UTC)
    dep_table.add_column(_COL_ENTRY, style=COLOR_ID, overflow="fold")
    dep_table.add_column(_COL_REPLACED_BY, overflow="fold")
    dep_table.add_column(_COL_REASON, overflow="fold")
    for record in page.items:
        successor = (
            f"[dim]{_NONE_LABEL}[/]"
            if record["replaced_by"] is None
            else escape(record["replaced_by"])
        )
        reason = record["reason"] or ""
        dep_table.add_row(
            format_timestamp(record["at"]),
            escape(record["entry_id"]),
            successor,
            escape(reason) if reason else "[dim]no reason recorded[/]",
        )
    _print_panel_with_footer(
        text(f"[{COLOR_ID} bold]{escape(trail)}[/]"),
        rule(),
        dep_table,
        title=f"History: {escape(resolved_id)}",
        page=page,
        command=f"{_HISTORY_COMMAND} {resolved_id}",
    )


def history(
    entry_id: str | None = typer.Argument(
        None,
        help=(
            "Decision or constraint ID to trace "
            "(exact slug or unique prefix, min 3 chars; omit for recent records)"
        ),
    ),
    n: int = typer.Option(
        context.DEFAULT_PAGE_SIZE,
        "--n",
        "-n",
        min=0,
        help="Number of records to show (0 for all)",
    ),
    offset: int = typer.Option(
        DEFAULT_OFFSET,
        "--offset",
        min=0,
        help="Number of records to skip",
    ),
    compact: bool = typer.Option(
        False,
        "--compact",
        "-c",
        help="Emit tab-separated rows without Rich panels or colors",
    ),
) -> None:
    """Show deprecation records: one entry's lifecycle chain or recent records."""
    rows: Sequence[_HistoryRow] = ()
    records: Sequence[_HistoryRow] = ()
    resolved_id: str | None = None
    with context.resolve_store() as store:
        if entry_id is None:
            rows = store.get_all_deprecations()
        else:
            try:
                resolved = resolve_store_ref(store, entry_id)
            except AmbiguousRefError as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(code=1) from exc
            resolved_id = resolved.id if resolved is not None else entry_id
            entry_type = (
                resolved.kind if resolved is not None else store.get_entry_type(resolved_id)
            )
            for candidate_kind in ([entry_type] if entry_type else []) + (
                ["decision", "constraint"] if not entry_type else []
            ):
                records = store.get_replacement_chain(candidate_kind, resolved_id)
                if records:
                    break

    if resolved_id is None:
        page = slice_page(rows, n=n, offset=offset)
        if compact:
            _render_history_compact(page)
            return
        _render_history_all_rich(page)
        return

    page = slice_page(records, n=n, offset=offset)
    if compact:
        _render_history_compact(page)
        return
    trail = _replacement_trail(resolved_id, records) if records else ""
    _render_history_chain_rich(page, resolved_id=resolved_id, trail=trail)
