"""The check command: list live rules for a diff."""

from __future__ import annotations

import typer

from mementic.cli import context
from mementic.cli.views import format_rule_detail_cell
from mementic.console import (
    COLOR_DIM,
    COLOR_ID,
    console,
    escape,
    panel,
    table,
    text,
)
from mementic.git import ChangedFile, GitDiffError, NotAWorkTreeError, changed_files
from mementic.models import Rule
from mementic.paths import ForeignGraphPathError, ProjectPaths
from mementic.store import RuleFormatError

CHECK_GLOBAL_LIMIT: int = 25

_SUMMARY_FORMAT: str = "[mementic: {rules} rules | {changed}]"
_NO_CHANGED_FILES: str = "no changed files"
_DISCLAIMER: str = "Lists the live rules for this diff. It does not verify the change."
_EMPTY_MATCHES: str = "No live rules apply to this diff."
_PANEL_TITLE_FORMAT: str = "Rules for this diff ({count})"
_OVERFLOW_NOTE_FORMAT: str = (
    "+{omitted} older global {noun} not shown. Run 'mementic query <topic>' to find {pronoun}."
)
_COL_RULE: str = "Rule"
_COL_ID: str = "ID"
_COL_SCOPE: str = "Scope"
_SCOPE_GLOBAL: str = "global"
_NOT_A_WORK_TREE: str = (
    "Error: {base} is not inside a Git work tree, so changed files cannot be read. "
    "Run 'mementic check' from the repository root, or use "
    "'mementic query file <path>'."
)


def _query_path(paths: ProjectPaths, reported: str) -> str:
    """Return the canonical query path for one Git-reported path.

    A path inside an initialized nested repository belongs to that store, so
    canonicalization refuses it; the listing stays informational, so the path
    Git printed is used unchanged instead.

    Args:
        paths: Resolved paths anchoring the rules store.
        reported: Repo-relative POSIX path as printed by Git.

    Returns:
        The canonical entity path, or ``reported`` for a nested store's path.
    """
    try:
        return paths.canonical_entity_path(reported)
    except ForeignGraphPathError:
        return reported


def _change_labels(
    paths: ProjectPaths, changes: list[ChangedFile]
) -> tuple[list[str], dict[str, str]]:
    """Return the canonical query paths and their display labels.

    A rename contributes both its old and new path so a rule scoped to either
    side matches, and both labels render as ``new (renamed from old)``.

    Args:
        paths: Resolved paths anchoring the rules store.
        changes: Changed files as reported by Git.

    Returns:
        The deduplicated canonical query paths in change order, and a map
        from each canonical path to the label shown in the table.
    """
    query_paths: list[str] = []
    labels: dict[str, str] = {}
    seen: set[str] = set()
    for change in changes:
        current = _query_path(paths, change.path)
        label = current
        candidates = [current]
        if change.previous_path is not None:
            previous = _query_path(paths, change.previous_path)
            label = f"{current} (renamed from {previous})"
            candidates.insert(0, previous)
        for candidate in candidates:
            labels.setdefault(candidate, label)
            if candidate not in seen:
                seen.add(candidate)
                query_paths.append(candidate)
    return query_paths, labels


def _changed_files_cell(matched: list[str], labels: dict[str, str]) -> str:
    """Render one rule's matched changed paths as a table cell.

    A directory scope and a rename can match the same file through both
    the old and new path, so labels are deduplicated while keeping their
    first-seen order.
    """
    rendered = (labels.get(path, path) for path in matched)
    return ", ".join(dict.fromkeys(rendered))


def _overflow_note(omitted: int) -> str:
    """Format the dim overflow note shown when older pathless rules are omitted."""
    noun = "rule" if omitted == 1 else "rules"
    pronoun = "it" if omitted == 1 else "them"
    return _OVERFLOW_NOTE_FORMAT.format(omitted=omitted, noun=noun, pronoun=pronoun)


def _sort_pathless_newest_first(rules: list[Rule]) -> list[Rule]:
    """Return pathless rules ordered by created_at descending, then id ascending."""
    ordered = sorted(rules, key=lambda rule: rule.id)
    ordered.sort(key=lambda rule: rule.created_at, reverse=True)
    return ordered


def _rule_row(rule: Rule, scope: str) -> list[str]:
    """Build one table row for a path-scoped or global rule."""
    return [
        format_rule_detail_cell(rule),
        escape(rule.id),
        escape(scope),
    ]


def check(
    base: str | None = typer.Option(
        None,
        "--base",
        metavar="REF",
        help=(
            "Diff the working tree against the merge-base with REF, so committed work "
            "on the branch is included; default is uncommitted changes only"
        ),
    ),
) -> None:
    """List the live rules (and rejected alternatives) that apply to git diff.

    ``--base`` widens the diff to the merge-base with REF, so work committed
    on the branch is listed alongside uncommitted edits; without it only
    uncommitted changes to tracked files appear.

    Informational only: the listing never fails because a rule matches. A
    missing rules store, a root outside a Git work tree, or an unreadable
    diff exits non-zero because the diff cannot be produced at all.
    """
    paths = context.resolve_paths()
    bound_matches: list[tuple[Rule, list[str]]] = []
    shown_pathless: list[Rule] = []
    omitted_pathless = 0
    labels: dict[str, str] = {}

    with context.resolve_store(paths) as store:
        try:
            changes = changed_files(paths.base_dir, base=base)
        except NotAWorkTreeError as exc:
            typer.echo(
                _NOT_A_WORK_TREE.format(base=paths.base_dir.as_posix()),
                err=True,
            )
            raise typer.Exit(code=1) from exc
        except GitDiffError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        if changes:
            query_paths, labels = _change_labels(paths, changes)
            try:
                active_rules = store.list_rules(archived=False)
                bound_matches, _unmatched = store.get_rules_for_paths(
                    query_paths,
                    rules=active_rules,
                )
                pathless = _sort_pathless_newest_first(
                    [rule for rule in active_rules if not rule.scope]
                )
            except (RuleFormatError, OSError) as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(code=1) from exc
            shown_pathless = pathless[:CHECK_GLOBAL_LIMIT]
            omitted_pathless = len(pathless) - len(shown_pathless)
            total_shown = len(bound_matches) + len(shown_pathless)
        else:
            total_shown = 0

    changed_label = f"{len(changes)} changed files" if changes else _NO_CHANGED_FILES
    typer.echo(_SUMMARY_FORMAT.format(rules=total_shown, changed=changed_label))
    typer.echo(_DISCLAIMER)

    if not changes:
        console.print(text("No changed files to check."))
        return
    if total_shown == 0:
        console.print(text(_EMPTY_MATCHES))
        return

    check_table = table()
    check_table.add_column(_COL_RULE, overflow="fold")
    check_table.add_column(_COL_ID, style=COLOR_ID, overflow="fold")
    check_table.add_column(
        _COL_SCOPE,
        style=COLOR_DIM,
        overflow="fold",
    )
    for rule, matched_paths in bound_matches:
        check_table.add_row(*_rule_row(rule, _changed_files_cell(matched_paths, labels)))
    for rule in shown_pathless:
        check_table.add_row(*_rule_row(rule, _SCOPE_GLOBAL))

    panel_title = _PANEL_TITLE_FORMAT.format(count=total_shown)
    if omitted_pathless > 0:
        overflow_note = _overflow_note(omitted_pathless)
        console.print(
            panel(
                check_table,
                text(f"[{COLOR_DIM}]{escape(overflow_note)}[/]"),
                title=panel_title,
            )
        )
    else:
        console.print(panel(check_table, title=panel_title))
