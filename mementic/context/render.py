"""Evolution and file-history renderers."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from mementic.context.ranking import rank_and_truncate
from mementic.models import Constraint, Decision, Rule
from mementic.text import MAX_ENTITY_LIST_CHARS, estimate_tokens, truncate_entity_list

PathExists = Callable[[str], bool]

DEFAULT_EVOLUTION_MAX_TOKENS: int = 1500
_MISSING_SUFFIX: str = " (missing)"


def _select_visible_paths(paths: list[str], max_chars: int) -> tuple[list[str], bool]:
    """Select the prefix of ``paths`` fitting within ``max_chars`` when joined."""
    visible: list[str] = []
    used = 0
    for index, path in enumerate(paths):
        added = len(path) if index == 0 else len(path) + 2
        if used + added > max_chars:
            return visible, True
        visible.append(path)
        used += added
    return visible, False


def _annotate_path(path: str, path_exists: PathExists) -> str:
    """Append the missing marker to ``path`` when ``path_exists(path)`` is false."""
    return f"{path}{_MISSING_SUFFIX}" if not path_exists(path) else path


def _format_bound_paths(
    paths: list[str],
    *,
    path_exists: PathExists | None = None,
    max_chars: int = MAX_ENTITY_LIST_CHARS,
) -> str:
    """Select visible paths up to ``max_chars`` first, then mark absent ones."""
    if not paths:
        return ""
    if path_exists is None:
        return truncate_entity_list(paths, max_chars=max_chars)
    visible, truncated = _select_visible_paths(paths, max_chars)
    if not visible:
        prefix = f"{paths[0][:max_chars]}..."
        return f"{prefix}{_MISSING_SUFFIX}" if not path_exists(paths[0]) else prefix
    rendered = ", ".join(_annotate_path(path, path_exists) for path in visible)
    return f"{rendered}..." if truncated else rendered


def _compact_evolution_line(decision: Decision) -> str:
    """Format a decision with provenance for evolution traces."""
    return f"- [{decision.created_at}] {decision.title}: {decision.rationale} (#{decision.id})"


def format_constraint_line(constraint: Constraint) -> str:
    """Format a constraint with its bound entities on one line.

    Bound path lists longer than ``MAX_ENTITY_LIST_CHARS`` are truncated at a
    delimiter boundary via :func:`mementic.text.truncate_entity_list`.

    Args:
        constraint: Constraint to render.

    Returns:
        Line of the form ``- <description> (#<id>, bound: <entities>)`` with
        ``none`` when the constraint binds no paths.
    """
    entities = truncate_entity_list(constraint.paths) if constraint.paths else "none"
    return f"- {constraint.description} (#{constraint.id}, bound: {entities})"


def _merged_decision_line(decision: Decision, matched_paths: Sequence[str]) -> str:
    """Format a decision with the queried paths it matched."""
    matched = ", ".join(matched_paths)
    return f"{_compact_evolution_line(decision)} (matched: {matched})"


def format_merged_history(
    queried_paths: Sequence[str],
    decisions: Sequence[tuple[Decision, Sequence[str]]],
    constraints: Sequence[tuple[Constraint, Sequence[str]]],
    *,
    unmatched_paths: Sequence[str] = (),
    max_tokens: int = DEFAULT_EVOLUTION_MAX_TOKENS,
) -> str:
    """Format a merged history pack for several queried files.

    Constraints appear in caller (store) order and are never truncated.
    Decisions are ranked by matched-path count descending, then by recency,
    and truncated to ``max_tokens``. Empty sections are omitted.

    Args:
        queried_paths: Paths in argument order.
        decisions: ``(decision, matched_paths)`` tuples.
        constraints: ``(constraint, matched_paths)`` tuples in store order.
        unmatched_paths: Queried paths that matched no entry.
        max_tokens: Token budget for the decision section.

    Returns:
        Markdown body with a header, constraints, ranked decisions, and any
        unmatched paths.
    """
    lines = [f"## Files queried ({len(queried_paths)})"]
    if queried_paths:
        lines.append(", ".join(queried_paths))

    if constraints:
        lines.append("")
        lines.append("### Constraints")
        for constraint, matched in constraints:
            lines.append(f"{format_constraint_line(constraint)} (matched: {', '.join(matched)})")

    if decisions:
        matched_by_id = {decision.id: matched for decision, matched in decisions}

        def line_formatter(decision: Decision) -> str:
            return _merged_decision_line(decision, matched_by_id[decision.id])

        selected, shown, total = rank_and_truncate(
            [(decision, len(matched)) for decision, matched in decisions],
            max_tokens,
            line_formatter=line_formatter,
        )
        lines.append("")
        lines.append("### Decisions")
        for decision in selected:
            lines.append(line_formatter(decision))
        if shown < total:
            lines.append(f"... and {total - shown} more decisions omitted (token budget).")

    if unmatched_paths:
        lines.append("")
        lines.append("### Unmatched paths")
        for path in unmatched_paths:
            lines.append(f"- {path}")

    return "\n".join(lines)


def format_evolution(
    entity_path: str,
    decisions: list[tuple[Decision, int]],
    max_tokens: int = DEFAULT_EVOLUTION_MAX_TOKENS,
) -> str:
    """Format an evolution trace using compact provenance lines.

    Args:
        entity_path: Entity path used in the heading.
        decisions: ``(decision, overlap)`` tuples.
        max_tokens: Token budget for the trace.

    Returns:
        Markdown evolution trace.
    """
    selected, shown, total = rank_and_truncate(
        decisions, max_tokens, line_formatter=_compact_evolution_line
    )

    lines = [f"## Evolution of {entity_path}"]
    if total == 0:
        lines.append(f"No architectural decisions found for {entity_path}.")
    else:
        for decision in selected:
            lines.append(_compact_evolution_line(decision))
        if shown < total:
            lines.append(f"... and {total - shown} more decisions omitted (token budget).")

    return "\n".join(lines)


def _collapse_whitespace(text: str) -> str:
    """Collapse internal newlines and repeated whitespace into single spaces."""
    return " ".join(text.split())


def format_rule_line(
    rule: Rule,
    *,
    path_exists: PathExists | None = None,
) -> str:
    """Format a rule or rejected alternative as a single compact Markdown bullet.

    Args:
        rule: Rule to render.
        path_exists: Optional predicate marking missing scope paths with `` (missing)``.

    Returns:
        Compact Markdown bullet showing ``REJECTED:`` for rejected rules,
        ``Why:`` when non-empty, ``Instead:`` when non-empty, and scope metadata.
    """
    prefix = "REJECTED: " if rule.kind == "rejected" else ""
    parts = [f"- {prefix}{_collapse_whitespace(rule.statement)}"]
    why = _collapse_whitespace(rule.why)
    if why:
        parts.append(f"Why: {why}")
    instead = _collapse_whitespace(rule.instead)
    if instead:
        parts.append(f"Instead: {instead}")
    body = " | ".join(parts)
    scope_suffix = ""
    if rule.scope:
        entities = _format_bound_paths(rule.scope, path_exists=path_exists)
        scope_suffix = f", scope: {entities}"
    return f"{body} (#{rule.id}{scope_suffix})"


def format_rule_file_history(
    entity_path: str,
    rules: Sequence[Rule],
    *,
    path_exists: PathExists | None = None,
    max_tokens: int = DEFAULT_EVOLUTION_MAX_TOKENS,
) -> str:
    """Format the active rules matching a single file or directory path.

    Args:
        entity_path: Queried path used in the heading.
        rules: Matching rules to render.
        path_exists: Optional predicate marking missing scope paths with `` (missing)``.
        max_tokens: Token budget for rendered rule lines.

    Returns:
        Markdown body listing matching rules within ``max_tokens``.
    """
    ordered = sorted(rules, key=lambda rule: rule.id)
    ordered.sort(key=lambda rule: rule.created_at, reverse=True)

    lines = [f"## Rules for {entity_path}"]
    if not ordered:
        lines.append(f"No architectural rules found for {entity_path}.")
        return "\n".join(lines)

    shown = 0
    tokens_used = 0
    for rule in ordered:
        rendered = format_rule_line(rule, path_exists=path_exists)
        line_tokens = estimate_tokens(rendered)
        if tokens_used + line_tokens > max_tokens:
            break
        lines.append(rendered)
        tokens_used += line_tokens
        shown += 1

    if shown < len(ordered):
        lines.append(f"... and {len(ordered) - shown} more rules omitted (token budget).")

    return "\n".join(lines)


def format_rule_merged_history(
    queried_paths: Sequence[str],
    matched_rules: Sequence[tuple[Rule, Sequence[str]]],
    *,
    unmatched_paths: Sequence[str] = (),
    path_exists: PathExists | None = None,
    max_tokens: int = DEFAULT_EVOLUTION_MAX_TOKENS,
) -> str:
    """Format a merged rule history pack for several queried files.

    Rules are ranked by matched-path count descending, then recency descending,
    then ID ascending, and truncated to ``max_tokens``. Empty sections are omitted.

    Args:
        queried_paths: Paths in argument order.
        matched_rules: ``(rule, matched_paths)`` pairs.
        unmatched_paths: Queried paths that matched no rule.
        path_exists: Optional predicate marking missing scope paths with `` (missing)``.
        max_tokens: Token budget for rendered rule lines.

    Returns:
        Markdown body with queried paths, ranked rules, and any unmatched paths.
    """
    lines = [f"## Files queried ({len(queried_paths)})"]
    if queried_paths:
        lines.append(", ".join(queried_paths))

    if matched_rules:
        ordered = sorted(matched_rules, key=lambda pair: pair[0].id)
        ordered.sort(key=lambda pair: pair[0].created_at, reverse=True)
        ordered.sort(key=lambda pair: len(pair[1]), reverse=True)

        selected_lines: list[str] = []
        tokens_used = 0
        for rule, matched in ordered:
            rendered = (
                f"{format_rule_line(rule, path_exists=path_exists)} (matched: {', '.join(matched)})"
            )
            line_tokens = estimate_tokens(rendered)
            if tokens_used + line_tokens > max_tokens:
                break
            selected_lines.append(rendered)
            tokens_used += line_tokens

        lines.append("")
        lines.append("### Rules")
        lines.extend(selected_lines)
        if len(selected_lines) < len(ordered):
            lines.append(
                f"... and {len(ordered) - len(selected_lines)} more rules omitted (token budget)."
            )

    if unmatched_paths:
        lines.append("")
        lines.append("### Unmatched paths")
        for path in unmatched_paths:
            lines.append(f"- {path}")

    return "\n".join(lines)
