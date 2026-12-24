"""Rule line and file-history renderers."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from mementic.models import Rule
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
