"""Context-pack construction and markdown section rendering for rules."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from mementic.context.render import (
    PathExists,
    format_rule_line,
)
from mementic.context.search import _SCORE_TIE_DECIMALS, search_rules
from mementic.models import Rule
from mementic.text import estimate_tokens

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


def _rule_liveness_factor(scope: Sequence[str], path_exists: PathExists | None) -> float:
    """Return a graduated scope-liveness multiplier in ``[MISSING_PATHS_RANK_FLOOR, 1.0]``."""
    if path_exists is None or not scope:
        return 1.0
    present = sum(1 for path in scope if path_exists(path))
    return MISSING_PATHS_RANK_FLOOR + (1.0 - MISSING_PATHS_RANK_FLOOR) * (present / len(scope))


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
