"""Evolution, JSON, and file-history renderers."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from mementic.context.builder import (
    CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
    CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
    build_context_pack,
)
from mementic.context.ranking import rank_and_truncate
from mementic.models import Constraint, Decision

DEFAULT_EVOLUTION_MAX_TOKENS: int = 1500
_RATIONALE_MAX_CHARS: int = 200


def _compact_evolution_line(decision: Decision) -> str:
    """Format a decision with provenance for evolution traces."""
    return f"- [{decision.created_at}] {decision.title}: {decision.rationale} (#{decision.id})"


def format_constraint_line(constraint: Constraint) -> str:
    """Format a constraint with its bound entities on one line.

    Args:
        constraint: Constraint to render.

    Returns:
        Line of the form ``- <description> (#<id>, bound: <entities>)`` with
        ``none`` when the constraint binds no paths.
    """
    entities = ", ".join(constraint.paths) if constraint.paths else "none"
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


def format_context_pack_json(
    decisions: list[Decision],
    constraints: list[Constraint],
    max_constraint_tokens: int = CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
    max_decision_tokens: int = CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
    *,
    keywords: list[str] | None = None,
    path_exists: Callable[[str], bool] | None = None,
    base_dir: str | Path | None = None,
) -> dict:
    """Produce a JSON-serializable context pack.

    Args:
        decisions: Live decisions.
        constraints: Live constraints.
        max_constraint_tokens: Token budget for constraints.
        max_decision_tokens: Token budget for decisions.
        keywords: Optional query keywords.
        path_exists: Retained for signature compatibility; unused because JSON
            returns raw entity paths.
        base_dir: Retained for signature compatibility; unused because JSON
            returns raw entity paths.

    Returns:
        Dict with ``summary``, ``constraints``, and ``decisions`` keys.
    """
    result = build_context_pack(
        decisions,
        constraints,
        max_constraint_tokens,
        max_decision_tokens,
        keywords=keywords,
    )
    stats = result.stats

    constraint_label = f"{stats.shown_constraints} of {stats.matched_constraints}"
    decision_label = f"{stats.shown_decisions} of {stats.matched_decisions}"

    if keywords:
        keyword_summary = ", ".join(result.normalized_terms or keywords)
        summary = (
            f"{constraint_label} constraints, {decision_label} decisions "
            f"matched for [{keyword_summary}]"
        )
    else:
        summary = f"{stats.shown_constraints} constraints, {stats.shown_decisions} decisions"

    truncated = (
        stats.shown_constraints < stats.matched_constraints
        or stats.shown_decisions < stats.matched_decisions
    )
    if truncated:
        summary += " (token budget)"

    return {
        "summary": summary,
        "constraints": [
            {
                "id": constraint.id,
                "description": constraint.description,
                "entities": constraint.paths,
            }
            for constraint in result.constraints
        ],
        "decisions": [
            {
                "id": decision.id,
                "title": decision.title,
                "rationale": decision.rationale,
                "entities": decision.paths,
            }
            for decision in result.decisions
        ],
    }


def format_file_history_json(
    entity_path: str,
    decisions: list[tuple[Decision, int]],
    constraints: list[Constraint],
) -> dict:
    """Produce a JSON-serializable file-history view.

    Decisions and constraints are emitted in the order given, which for the
    CLI is the store's chronological order.

    Args:
        entity_path: Path being traced.
        decisions: ``(decision, overlap)`` tuples.
        constraints: Constraints bound to the path.

    Returns:
        Dict with ``summary``, ``file``, ``decisions``, and ``constraints``.
    """
    decisions_json: list[dict] = []
    for decision, _ in decisions:
        rationale = decision.rationale
        if len(rationale) > _RATIONALE_MAX_CHARS:
            rationale = rationale[:_RATIONALE_MAX_CHARS] + "..."
        decisions_json.append(
            {
                "id": decision.id,
                "title": decision.title,
                "rationale": rationale,
                "created_at": decision.created_at,
            }
        )

    constraints_json: list[dict] = [
        {
            "id": constraint.id,
            "description": constraint.description,
            "created_at": constraint.created_at,
        }
        for constraint in constraints
    ]

    summary = f"{len(decisions)} decisions, {len(constraints)} constraints affecting {entity_path}"

    return {
        "summary": summary,
        "file": entity_path,
        "decisions": decisions_json,
        "constraints": constraints_json,
    }
