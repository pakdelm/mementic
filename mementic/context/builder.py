"""Context-pack construction and markdown section rendering."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, TypeVar

from mementic.context.ranking import (
    rank_and_truncate,
    truncate_ranked,
)
from mementic.context.search import _SCORE_TIE_DECIMALS, search_entries
from mementic.models import Constraint, Decision
from mementic.text import MAX_ENTITY_LIST_CHARS, truncate_entity_list

PathExists = Callable[[str], bool]
EntryT_co = TypeVar("EntryT_co", bound="Constraint | Decision", covariant=True)

CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS: int = 500
CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS: int = 500
MISSING_PATHS_RANK_FLOOR: float = 0.5

_MISSING_SUFFIX: str = " (missing)"
_TRUNCATION_HINT: str = "refine keywords"
_ALL_STOP_WORDS_HINT: str = (
    "_No searchable terms left after removing common stop words. Try specific topic keywords._"
)


def _path_checker(base_dir: str | Path) -> PathExists:
    """Return a path-liveness predicate anchored at ``base_dir``."""
    base = Path(base_dir)

    def exists(path: str) -> bool:
        return (base / path).exists()

    return exists


class _RankedMatch(Protocol[EntryT_co]):
    """Structural interface for BM25 match objects carrying an entry and score."""

    @property
    def entry(self) -> EntryT_co: ...

    @property
    def score(self) -> float: ...


def _decision_liveness_factor(paths: Sequence[str], path_exists: PathExists | None) -> float:
    """Return a graduated path-liveness multiplier in ``[MISSING_PATHS_RANK_FLOOR, 1.0]``."""
    if path_exists is None or not paths:
        return 1.0
    present = sum(1 for path in paths if path_exists(path))
    return MISSING_PATHS_RANK_FLOOR + (1.0 - MISSING_PATHS_RANK_FLOOR) * (present / len(paths))


def _constraint_liveness_factor(paths: Sequence[str], path_exists: PathExists | None) -> float:
    """Return ``MISSING_PATHS_RANK_FLOOR`` only when all bound paths are missing."""
    if path_exists is None or not paths or any(path_exists(path) for path in paths):
        return 1.0
    return MISSING_PATHS_RANK_FLOOR


def _rerank_by_path_liveness(
    matches: Sequence[_RankedMatch[EntryT_co]],
    *,
    factor_fn: Callable[[Sequence[str], PathExists | None], float],
    path_exists: PathExists | None,
) -> list[tuple[EntryT_co, float]]:
    """Scale BM25 match scores by path liveness and re-sort deterministically."""
    if path_exists is None:
        return [(match.entry, match.score) for match in matches]
    reranked = [
        (match.entry, match.score * factor_fn(match.entry.paths, path_exists)) for match in matches
    ]
    reranked.sort(key=lambda pair: pair[0].id)
    reranked.sort(key=lambda pair: pair[0].created_at, reverse=True)
    reranked.sort(key=lambda pair: round(pair[1], _SCORE_TIE_DECIMALS), reverse=True)
    return reranked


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


def _compact_constraint_line(
    constraint: Constraint,
    *,
    path_exists: PathExists | None = None,
) -> str:
    """Format a constraint as a compact single-line marker."""
    bound_suffix = ""
    if constraint.paths:
        entities = _format_bound_paths(constraint.paths, path_exists=path_exists)
        bound_suffix = f", bound: {entities}"
    return f"- {constraint.description} (#{constraint.id}{bound_suffix})"


def _format_decision_date(created_at: str) -> str:
    """Return a ``[YYYY-MM-DD] `` UTC date prefix or ``""`` when unparseable."""
    raw = created_at.strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return f"[{dt.date().isoformat()}] "


def _compact_decision_line(
    decision: Decision,
    *,
    path_exists: PathExists | None = None,
) -> str:
    """Format a decision as a compact single-line marker."""
    affects_suffix = ""
    if decision.paths:
        entities = _format_bound_paths(decision.paths, path_exists=path_exists)
        affects_suffix = f", affects: {entities}"
    date_prefix = _format_decision_date(decision.created_at)
    if decision.title.strip():
        return (
            f"- {date_prefix}{decision.title}: {decision.rationale}"
            f" (#{decision.id}{affects_suffix})"
        )
    return f"- {date_prefix}{decision.rationale} (#{decision.id}{affects_suffix})"


@dataclass(kw_only=True)
class ContextPackStats:
    """Shown-vs-matched accounting for one rendered context pack."""

    matched_constraints: int = 0
    shown_constraints: int = 0
    matched_decisions: int = 0
    shown_decisions: int = 0


@dataclass(kw_only=True)
class ContextPackResult:
    """Rendered context pack text plus its accounting and selected items."""

    text: str
    stats: ContextPackStats
    constraints: list[Constraint] = field(default_factory=list)
    decisions: list[Decision] = field(default_factory=list)
    normalized_terms: list[str] = field(default_factory=list)
    all_stop_words: bool = False


def _render_keyword_section(
    heading: str,
    total_in: int,
    matched: int,
    rendered_lines: Sequence[str],
    noun: str,
) -> list[str]:
    """Render one keyword-path section with honest accounting markers."""
    lines = ["", heading]
    if matched == 0:
        if total_in == 0:
            lines.append("_None_")
        else:
            lines.append(f"_0 of {total_in} {noun} matched your keywords._")
        return lines
    if not rendered_lines:
        lines.append(f"+{matched} more below threshold - {_TRUNCATION_HINT}")
        return lines
    lines.extend(rendered_lines)
    if len(rendered_lines) < matched:
        lines.append(f"+{matched - len(rendered_lines)} more below threshold - {_TRUNCATION_HINT}")
    return lines


def _render_recency_fallback(
    decisions: list[Decision],
    constraints: list[Constraint],
    max_constraint_tokens: int,
    max_decision_tokens: int,
    *,
    path_exists: PathExists | None = None,
) -> ContextPackResult:
    """Render the no-keywords pack: recency ranking with budget caps."""
    stats = ContextPackStats()

    constraint_tuples = [(constraint, 0) for constraint in constraints]
    selected_c, shown_c, _ = rank_and_truncate(
        constraint_tuples,
        max_constraint_tokens,
        line_formatter=_compact_constraint_line,
    )

    decision_tuples = [(decision, 0) for decision in decisions]
    selected_d, shown_d, _ = rank_and_truncate(
        decision_tuples,
        max_decision_tokens,
        line_formatter=_compact_decision_line,
    )

    stats.matched_constraints = len(constraints)
    stats.shown_constraints = shown_c
    stats.matched_decisions = len(decisions)
    stats.shown_decisions = shown_d

    lines = ["## Architectural Context"]
    lines.append("")
    lines.append("### Constraints (MUST follow)")
    if shown_c == 0:
        if len(constraints) == 0:
            lines.append("_None_")
        else:
            lines.append(f"_... and {len(constraints)} constraints omitted (token budget)._")
    else:
        for constraint in selected_c:
            lines.append(_compact_constraint_line(constraint, path_exists=path_exists))
        if shown_c < len(constraints):
            omitted = len(constraints) - shown_c
            lines.append(f"... and {omitted} more constraints omitted (token budget).")

    lines.append("")
    lines.append("### Relevant Decisions")
    if shown_d == 0:
        if len(decisions) == 0:
            lines.append("_None_")
        else:
            lines.append(f"_... and {len(decisions)} decisions omitted (token budget)._")
    else:
        for decision in selected_d:
            lines.append(_compact_decision_line(decision, path_exists=path_exists))
        if shown_d < len(decisions):
            omitted = len(decisions) - shown_d
            lines.append(f"... and {omitted} more decisions omitted (token budget).")

    return ContextPackResult(
        text="\n".join(lines),
        stats=stats,
        constraints=selected_c,
        decisions=selected_d,
    )


def build_context_pack(
    decisions: list[Decision],
    constraints: list[Constraint],
    max_constraint_tokens: int,
    max_decision_tokens: int,
    *,
    keywords: list[str] | None = None,
    path_exists: PathExists | None = None,
    base_dir: str | Path | None = None,
) -> ContextPackResult:
    """Build the context pack body plus shown/matched statistics.

    All caller-supplied live entries participate in ranking and rendering;
    when ``path_exists`` or ``base_dir`` is provided, displayed missing
    paths are suffixed with `` (missing)``.
    """
    stats = ContextPackStats()
    exists = (
        path_exists
        if path_exists is not None
        else (_path_checker(base_dir) if base_dir is not None else None)
    )

    if keywords:
        search_result = search_entries(decisions, constraints, keywords)
        normalized_terms = search_result.normalized_terms
        display_terms = normalized_terms or keywords
        kw_summary = ", ".join(display_terms)

        if search_result.all_stop_words:
            header = f"## Architectural Context for: [{kw_summary}] - shown 0 of 0 matched"
            return ContextPackResult(
                text="\n".join([header, "", _ALL_STOP_WORDS_HINT]),
                stats=stats,
                constraints=[],
                decisions=[],
                normalized_terms=normalized_terms,
                all_stop_words=True,
            )

        ranked_c = _rerank_by_path_liveness(
            search_result.constraints,
            factor_fn=_constraint_liveness_factor,
            path_exists=exists,
        )
        ranked_d = _rerank_by_path_liveness(
            search_result.decisions,
            factor_fn=_decision_liveness_factor,
            path_exists=exists,
        )
        selected_c = truncate_ranked(ranked_c, max_constraint_tokens, _compact_constraint_line)
        selected_d = truncate_ranked(ranked_d, max_decision_tokens, _compact_decision_line)

        stats.matched_constraints = len(ranked_c)
        stats.shown_constraints = len(selected_c)
        stats.matched_decisions = len(ranked_d)
        stats.shown_decisions = len(selected_d)

        header = f"## Architectural Context for: [{kw_summary}]"
        total_shown = stats.shown_constraints + stats.shown_decisions
        total_matched = stats.matched_constraints + stats.matched_decisions
        header += f" - shown {total_shown} of {total_matched} matched"

        lines = [header]
        lines.extend(
            _render_keyword_section(
                "### Constraints (MUST follow)",
                len(constraints),
                stats.matched_constraints,
                [_compact_constraint_line(c, path_exists=exists) for c in selected_c],
                "constraints",
            )
        )
        lines.extend(
            _render_keyword_section(
                "### Relevant Decisions",
                len(decisions),
                stats.matched_decisions,
                [_compact_decision_line(d, path_exists=exists) for d in selected_d],
                "decisions",
            )
        )
        return ContextPackResult(
            text="\n".join(lines),
            stats=stats,
            constraints=selected_c,
            decisions=selected_d,
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    return _render_recency_fallback(
        decisions,
        constraints,
        max_constraint_tokens,
        max_decision_tokens,
        path_exists=exists,
    )
