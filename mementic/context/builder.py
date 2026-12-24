"""Context-pack construction and markdown section rendering."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

from mementic.context.ranking import (
    rank_and_truncate,
    truncate_ranked,
)
from mementic.context.render import (
    PathExists,
    _format_bound_paths,
    format_rule_line,
)
from mementic.context.search import _SCORE_TIE_DECIMALS, search_entries, search_rules
from mementic.models import Constraint, Decision, Rule
from mementic.text import estimate_tokens

EntryT = TypeVar("EntryT", Constraint, Decision)

CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS: int = 500
CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS: int = 500
CONTEXT_PACK_DEFAULT_MAX_TOKENS: int = 1000
MISSING_PATHS_RANK_FLOOR: float = 0.5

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


def _rule_liveness_factor(scope: Sequence[str], path_exists: PathExists | None) -> float:
    """Return a graduated scope-liveness multiplier in ``[MISSING_PATHS_RANK_FLOOR, 1.0]``."""
    if path_exists is None or not scope:
        return 1.0
    present = sum(1 for path in scope if path_exists(path))
    return MISSING_PATHS_RANK_FLOOR + (1.0 - MISSING_PATHS_RANK_FLOOR) * (present / len(scope))


def _rerank_by_path_liveness(
    ranked: Sequence[tuple[EntryT, float]],
    *,
    factor_fn: Callable[[Sequence[str], PathExists | None], float],
    path_exists: PathExists | None,
) -> list[tuple[EntryT, float]]:
    """Scale BM25 match scores by path liveness and re-sort deterministically."""
    if path_exists is None:
        return list(ranked)
    reranked = [(entry, score * factor_fn(entry.paths, path_exists)) for entry, score in ranked]
    reranked.sort(key=lambda pair: pair[0].id)
    reranked.sort(key=lambda pair: pair[0].created_at, reverse=True)
    reranked.sort(key=lambda pair: round(pair[1], _SCORE_TIE_DECIMALS), reverse=True)
    return reranked


def _rerank_rules_by_liveness(
    ranked: Sequence[tuple[Rule, float]],
    *,
    path_exists: PathExists | None,
) -> list[tuple[Rule, float]]:
    """Scale rule scores by graduated scope liveness and sort deterministically."""
    reranked = [
        (rule, score * _rule_liveness_factor(rule.scope, path_exists)) for rule, score in ranked
    ]
    reranked.sort(key=lambda pair: pair[0].id)
    reranked.sort(key=lambda pair: pair[0].created_at, reverse=True)
    reranked.sort(key=lambda pair: pair[0].archived)
    reranked.sort(key=lambda pair: round(pair[1], _SCORE_TIE_DECIMALS), reverse=True)
    return reranked


def _cached_path_exists(path_exists: PathExists | None) -> PathExists | None:
    """Wrap ``path_exists`` in a per-call cache to avoid repeated filesystem stats."""
    if path_exists is None:
        return None
    cache: dict[str, bool] = {}

    def cached(path: str) -> bool:
        result = cache.get(path)
        if result is None:
            result = path_exists(path)
            cache[path] = result
        return result

    return cached


def _truncate_ranked_rules(
    ranked: Sequence[tuple[Rule, float]],
    max_tokens: int,
    *,
    path_exists: PathExists | None = None,
) -> tuple[list[Rule], list[str]]:
    """Select ranked rules under a token budget with backfill, returning rules and lines."""
    selected: list[Rule] = []
    rendered_lines: list[str] = []
    tokens_used = 0
    for rule, _score in ranked:
        line = format_rule_line(rule, path_exists=path_exists)
        line_tokens = estimate_tokens(line)
        if tokens_used + line_tokens > max_tokens:
            continue
        selected.append(rule)
        rendered_lines.append(line)
        tokens_used += line_tokens
    return selected, rendered_lines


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


@dataclass(kw_only=True)
class RuleContextPackStats:
    """Shown-vs-matched accounting for one rendered rule context pack."""

    matched_rules: int = 0
    shown_rules: int = 0


@dataclass(kw_only=True)
class RuleContextPackResult:
    """Rendered rule context pack text plus its accounting and selected rules."""

    text: str
    stats: RuleContextPackStats
    rules: list[Rule] = field(default_factory=list)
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
    lines = [heading]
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

        if search_result.all_stop_words:
            return ContextPackResult(
                text=_ALL_STOP_WORDS_HINT,
                stats=stats,
                constraints=[],
                decisions=[],
                normalized_terms=normalized_terms,
                all_stop_words=True,
            )

        ranked_c = _rerank_by_path_liveness(
            [(m.entry, m.score) for m in search_result.constraints],
            factor_fn=_constraint_liveness_factor,
            path_exists=exists,
        )
        ranked_d = _rerank_by_path_liveness(
            [(m.entry, m.score) for m in search_result.decisions],
            factor_fn=_decision_liveness_factor,
            path_exists=exists,
        )
        selected_c = truncate_ranked(ranked_c, max_constraint_tokens, _compact_constraint_line)
        selected_d = truncate_ranked(ranked_d, max_decision_tokens, _compact_decision_line)

        stats.matched_constraints = len(ranked_c)
        stats.shown_constraints = len(selected_c)
        stats.matched_decisions = len(ranked_d)
        stats.shown_decisions = len(selected_d)

        lines = _render_keyword_section(
            "### Constraints (MUST follow)",
            len(constraints),
            stats.matched_constraints,
            [_compact_constraint_line(c, path_exists=exists) for c in selected_c],
            "constraints",
        )
        lines.append("")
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


def build_rule_context_pack(
    rules: Sequence[Rule],
    *,
    max_tokens: int = CONTEXT_PACK_DEFAULT_MAX_TOKENS,
    keywords: Sequence[str] | None = None,
    path_exists: PathExists | None = None,
    base_dir: str | Path | None = None,
) -> RuleContextPackResult:
    """Build a unified rule context pack with graduated scope-liveness ranking.

    Args:
        rules: Candidate rules to rank and render.
        max_tokens: Unified token budget for rendered rule lines.
        keywords: Optional query keywords routed through transient FTS5 BM25.
        path_exists: Optional predicate marking missing scope paths with `` (missing)``.
        base_dir: Optional base directory used to construct a ``path_exists`` predicate.

    Returns:
        A ``RuleContextPackResult`` with rendered Markdown, selected rules, and stats.
    """
    raw_exists = (
        path_exists
        if path_exists is not None
        else (_path_checker(base_dir) if base_dir is not None else None)
    )
    exists = _cached_path_exists(raw_exists)

    if keywords:
        search_result = search_rules(rules, keywords)
        normalized_terms = search_result.normalized_terms

        if search_result.all_stop_words:
            return RuleContextPackResult(
                text=_ALL_STOP_WORDS_HINT,
                stats=RuleContextPackStats(),
                rules=[],
                normalized_terms=normalized_terms,
                all_stop_words=True,
            )

        ranked = _rerank_rules_by_liveness(
            [(match.entry, match.score) for match in search_result.rules],
            path_exists=exists,
        )
        selected, rendered_lines = _truncate_ranked_rules(ranked, max_tokens, path_exists=exists)
        stats = RuleContextPackStats(matched_rules=len(ranked), shown_rules=len(selected))
        lines = _render_keyword_section(
            "### Rules",
            len(rules),
            stats.matched_rules,
            rendered_lines,
            "rules",
        )
        return RuleContextPackResult(
            text="\n".join(lines),
            stats=stats,
            rules=selected,
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    ranked = _rerank_rules_by_liveness([(rule, 1.0) for rule in rules], path_exists=exists)
    selected, rendered_lines = _truncate_ranked_rules(ranked, max_tokens, path_exists=exists)
    stats = RuleContextPackStats(matched_rules=len(ranked), shown_rules=len(selected))

    lines = ["## Architectural Context", "", "### Rules"]
    if not selected:
        if not rules:
            lines.append("_None_")
        else:
            lines.append(f"_... and {len(rules)} rules omitted (token budget)._")
    else:
        lines.extend(rendered_lines)
        if len(selected) < len(rules):
            omitted = len(rules) - len(selected)
            lines.append(f"... and {omitted} more rules omitted (token budget).")

    return RuleContextPackResult(
        text="\n".join(lines),
        stats=stats,
        rules=selected,
    )
