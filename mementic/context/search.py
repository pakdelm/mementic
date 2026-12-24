"""Transient SQLite FTS5 BM25 retrieval engine for decisions and constraints."""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mementic.models import Constraint, Decision, Rule

if TYPE_CHECKING:
    from mementic.store import MementicStore

BM25_WEIGHT_TITLE: float = 3.0
BM25_WEIGHT_DESCRIPTION: float = 2.0
BM25_WEIGHT_RATIONALE: float = 1.0
BM25_WEIGHT_STATEMENT: float = 3.0
BM25_WEIGHT_ID: float = 2.0
BM25_WEIGHT_INSTEAD: float = 1.5
BM25_WEIGHT_WHY: float = 1.0
BM25_WEIGHT_SCOPE: float = 1.0
RELATIVE_SCORE_CUTOFF: float = 0.25

STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "are",
        "aren",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "couldn",
        "did",
        "didn",
        "do",
        "does",
        "doesn",
        "don",
        "for",
        "from",
        "had",
        "hadn",
        "has",
        "hasn",
        "have",
        "haven",
        "he",
        "her",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "isn",
        "it",
        "its",
        "ll",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "re",
        "she",
        "should",
        "shouldn",
        "so",
        "that",
        "the",
        "their",
        "them",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "us",
        "ve",
        "was",
        "wasn",
        "we",
        "were",
        "weren",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "won",
        "would",
        "wouldn",
        "you",
        "your",
    }
)

_TOKEN_PATTERN: re.Pattern[str] = re.compile(r"[^\W_]+", re.UNICODE)
_SCORE_TIE_DECIMALS: int = 9
_SNIPPET_MAX_TOKENS: int = 16


@dataclass(kw_only=True)
class DecisionMatch:
    """A single decision matched by FTS5 BM25 search.

    Attributes:
        entry: Matched decision.
        score: Positive BM25 relevance score (higher is more relevant).
        is_deprecated: Whether the decision is currently deprecated.
        snippet: Extracted FTS5 snippet around the matched terms.
    """

    entry: Decision
    score: float
    is_deprecated: bool = False
    snippet: str = ""


@dataclass(kw_only=True)
class ConstraintMatch:
    """A single constraint matched by FTS5 BM25 search.

    Attributes:
        entry: Matched constraint.
        score: Positive BM25 relevance score (higher is more relevant).
        is_deprecated: Whether the constraint is currently deprecated.
        snippet: Extracted FTS5 snippet around the matched terms.
    """

    entry: Constraint
    score: float
    is_deprecated: bool = False
    snippet: str = ""


@dataclass(kw_only=True)
class SearchResult:
    """Ranked search results across constraints and decisions.

    Attributes:
        constraints: Ranked constraint matches.
        decisions: Ranked decision matches.
        normalized_terms: Lowercased, stop-word-filtered, deduplicated query terms.
        all_stop_words: True when non-whitespace input produced zero searchable terms.
    """

    constraints: list[ConstraintMatch]
    decisions: list[DecisionMatch]
    normalized_terms: list[str]
    all_stop_words: bool = False


@dataclass(kw_only=True)
class StoreSearchResult:
    """Store-backed search result enriched with deprecation successor links.

    Attributes:
        search: Ranked FTS5 BM25 search result across constraints and decisions.
        decision_successors: Mapping from matched decision ID to ``(successor_id, label)`` pairs.
        constraint_successors: Mapping from matched constraint ID to ``(successor_id, label)`` pairs.
    """

    search: SearchResult
    decision_successors: dict[str, list[tuple[str, str]]]
    constraint_successors: dict[str, list[tuple[str, str]]]


@dataclass(kw_only=True)
class RuleMatch:
    """A single rule matched by FTS5 BM25 search.

    Attributes:
        entry: Matched rule.
        score: Positive BM25 relevance score (higher is more relevant).
        snippet: Extracted FTS5 snippet around the matched terms.
    """

    entry: Rule
    score: float
    snippet: str = ""


@dataclass(kw_only=True)
class RuleSearchResult:
    """Ranked search results across unified rules.

    Attributes:
        rules: Ranked rule matches.
        normalized_terms: Lowercased, stop-word-filtered, deduplicated query terms.
        all_stop_words: True when non-whitespace input produced zero searchable terms.
    """

    rules: list[RuleMatch]
    normalized_terms: list[str]
    all_stop_words: bool = False


def normalize_query_terms(raw_terms: Sequence[str]) -> list[str]:
    """Tokenize, lowercase, drop single-char tokens and stop words, and deduplicate.

    Args:
        raw_terms: Raw query strings or CLI tokens.

    Returns:
        Deduplicated searchable tokens in first-seen order.
    """
    tokens = _TOKEN_PATTERN.findall(" ".join(raw_terms).lower())
    return list(
        dict.fromkeys(token for token in tokens if len(token) >= 2 and token not in STOP_WORDS)
    )


def _sort_matches(matches: list[DecisionMatch] | list[ConstraintMatch]) -> None:
    """Sort matches in place by relevance desc, liveness, recency desc, and entry ID asc."""
    matches.sort(key=lambda match: match.entry.id)
    matches.sort(key=lambda match: match.entry.created_at, reverse=True)
    matches.sort(key=lambda match: match.is_deprecated)
    matches.sort(key=lambda match: round(match.score, _SCORE_TIE_DECIMALS), reverse=True)


def _build_fts_query(normalized_terms: Sequence[str]) -> str:
    """Build an OR-joined FTS5 MATCH expression (exact for 2-char terms, prefix for 3+)."""
    return " OR ".join(f'"{term}"' if len(term) < 3 else f'"{term}"*' for term in normalized_terms)


def search_entries(
    decisions: Sequence[Decision],
    constraints: Sequence[Constraint],
    query_terms: Sequence[str],
    *,
    deprecated_decision_ids: Collection[str] = (),
    deprecated_constraint_ids: Collection[str] = (),
    relative_cutoff: float = RELATIVE_SCORE_CUTOFF,
) -> SearchResult:
    """Rank decisions and constraints with a transient in-memory SQLite FTS5 BM25 index.

    Args:
        decisions: Candidate decisions to index and search.
        constraints: Candidate constraints to index and search.
        query_terms: Raw query strings or keywords.
        deprecated_decision_ids: IDs of deprecated decisions.
        deprecated_constraint_ids: IDs of deprecated constraints.
        relative_cutoff: Minimum score fraction relative to the top match within each section.

    Returns:
        A ``SearchResult`` with deterministically ranked constraint and decision matches.
    """
    has_non_whitespace = any(term.strip() for term in query_terms)
    if not has_non_whitespace:
        return SearchResult(
            constraints=[],
            decisions=[],
            normalized_terms=[],
            all_stop_words=False,
        )

    normalized_terms = normalize_query_terms(query_terms)
    if not normalized_terms:
        return SearchResult(
            constraints=[],
            decisions=[],
            normalized_terms=[],
            all_stop_words=True,
        )

    if not decisions and not constraints:
        return SearchResult(
            constraints=[],
            decisions=[],
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    fts_query = _build_fts_query(normalized_terms)
    rows_to_insert: list[tuple[str, str, str, str, str]] = [
        (d.id, "decision", d.title, "", d.rationale) for d in decisions
    ]
    rows_to_insert.extend((c.id, "constraint", "", c.description, "") for c in constraints)

    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE entries_fts USING fts5(
                    entry_id UNINDEXED,
                    entry_type UNINDEXED,
                    title,
                    description,
                    rationale,
                    tokenize='porter unicode61'
                )
                """
            )
            conn.executemany(
                """
                INSERT INTO entries_fts (entry_id, entry_type, title, description, rationale)
                VALUES (?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
            raw_rows: list[tuple[str, str, float, str | None]] = conn.execute(
                f"""
                SELECT
                    entry_id,
                    entry_type,
                    -bm25(entries_fts, 0.0, 0.0, ?, ?, ?) AS score,
                    snippet(entries_fts, -1, '', '', '...', {_SNIPPET_MAX_TOKENS}) AS snippet
                FROM entries_fts
                WHERE entries_fts MATCH ?
                """,
                (
                    BM25_WEIGHT_TITLE,
                    BM25_WEIGHT_DESCRIPTION,
                    BM25_WEIGHT_RATIONALE,
                    fts_query,
                ),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "fts5" in str(exc).lower():
                msg = (
                    "SQLite FTS5 support is required for mementic search, "
                    "but this Python build's sqlite3 lacks the fts5 module."
                )
                raise RuntimeError(msg) from exc
            raise

    positive_rows = [row for row in raw_rows if row[2] > 0.0]
    if not positive_rows:
        return SearchResult(
            constraints=[],
            decisions=[],
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    # Relative cutoff per section avoids dropping matches when SQLite FTS5 clamps IDF to 1e-6
    # (df >= N/2) and prevents a strong decision match from suppressing relevant constraints.
    decision_rows = [row for row in positive_rows if row[1] == "decision"]
    constraint_rows = [row for row in positive_rows if row[1] == "constraint"]
    decision_min_score = (
        max(row[2] for row in decision_rows) * relative_cutoff if decision_rows else 0.0
    )
    constraint_min_score = (
        max(row[2] for row in constraint_rows) * relative_cutoff if constraint_rows else 0.0
    )

    decision_by_id = {d.id: d for d in decisions}
    constraint_by_id = {c.id: c for c in constraints}
    deprecated_decisions = set(deprecated_decision_ids)
    deprecated_constraints = set(deprecated_constraint_ids)

    matched_decisions: list[DecisionMatch] = []
    matched_constraints: list[ConstraintMatch] = []

    for entry_id, _entry_type, score, snippet in decision_rows:
        if score < decision_min_score:
            continue
        decision = decision_by_id.get(entry_id)
        if decision is not None:
            matched_decisions.append(
                DecisionMatch(
                    entry=decision,
                    score=score,
                    is_deprecated=entry_id in deprecated_decisions,
                    snippet=snippet or "",
                )
            )

    for entry_id, _entry_type, score, snippet in constraint_rows:
        if score < constraint_min_score:
            continue
        constraint = constraint_by_id.get(entry_id)
        if constraint is not None:
            matched_constraints.append(
                ConstraintMatch(
                    entry=constraint,
                    score=score,
                    is_deprecated=entry_id in deprecated_constraints,
                    snippet=snippet or "",
                )
            )

    _sort_matches(matched_constraints)
    _sort_matches(matched_decisions)
    return SearchResult(
        constraints=matched_constraints,
        decisions=matched_decisions,
        normalized_terms=normalized_terms,
        all_stop_words=False,
    )


def search_store(
    store: MementicStore,
    query_terms: Sequence[str],
    *,
    relative_cutoff: float = RELATIVE_SCORE_CUTOFF,
) -> StoreSearchResult:
    """Load entries and liveness from ``store``, rank matches, and resolve successors.

    Args:
        store: Open mementic store to query.
        query_terms: Raw query strings or keywords.
        relative_cutoff: Minimum score fraction relative to the top match within each section.

    Returns:
        A ``StoreSearchResult`` containing ranked matches and successor maps.
    """
    decisions_with_liveness = store.get_decisions_with_liveness()
    constraints_with_liveness = store.get_constraints_with_liveness()
    all_decisions = [decision for decision, _ in decisions_with_liveness]
    all_constraints = [constraint for constraint, _ in constraints_with_liveness]
    deprecated_decision_ids = {
        decision.id for decision, status in decisions_with_liveness if status is not None
    }
    deprecated_constraint_ids = {
        constraint.id for constraint, status in constraints_with_liveness if status is not None
    }
    search_result = search_entries(
        all_decisions,
        all_constraints,
        query_terms,
        deprecated_decision_ids=deprecated_decision_ids,
        deprecated_constraint_ids=deprecated_constraint_ids,
        relative_cutoff=relative_cutoff,
    )
    decision_successors = store.get_successor_map(
        "decision", [match.entry.id for match in search_result.decisions]
    )
    constraint_successors = store.get_successor_map(
        "constraint", [match.entry.id for match in search_result.constraints]
    )
    return StoreSearchResult(
        search=search_result,
        decision_successors=decision_successors,
        constraint_successors=constraint_successors,
    )


def _sort_rule_matches(matches: list[RuleMatch]) -> None:
    """Sort rule matches by relevance desc, active first, recency desc, and ID asc."""
    matches.sort(key=lambda match: match.entry.id)
    matches.sort(key=lambda match: match.entry.created_at, reverse=True)
    matches.sort(key=lambda match: match.entry.archived)
    matches.sort(key=lambda match: round(match.score, _SCORE_TIE_DECIMALS), reverse=True)


def search_rules(
    rules: Sequence[Rule],
    query_terms: Sequence[str],
    *,
    relative_cutoff: float = RELATIVE_SCORE_CUTOFF,
) -> RuleSearchResult:
    """Rank rules with a transient in-memory SQLite FTS5 BM25 index.

    Args:
        rules: Candidate rules to index and search.
        query_terms: Raw query strings or keywords.
        relative_cutoff: Minimum score fraction relative to the top match.

    Returns:
        A ``RuleSearchResult`` with deterministically ranked rule matches.

    Raises:
        RuntimeError: When the Python build's ``sqlite3`` lacks FTS5 support.
    """
    has_non_whitespace = any(term.strip() for term in query_terms)
    if not has_non_whitespace:
        return RuleSearchResult(rules=[], normalized_terms=[], all_stop_words=False)

    normalized_terms = normalize_query_terms(query_terms)
    if not normalized_terms:
        return RuleSearchResult(rules=[], normalized_terms=[], all_stop_words=True)

    if not rules:
        return RuleSearchResult(
            rules=[],
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    fts_query = _build_fts_query(normalized_terms)
    rows_to_insert: list[tuple[str, str, str, str, str]] = [
        (rule.id, rule.statement, rule.why, rule.instead, " ".join(rule.scope)) for rule in rules
    ]

    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE rules_fts USING fts5(
                    rule_id,
                    statement,
                    why,
                    instead,
                    scope,
                    tokenize='porter unicode61'
                )
                """
            )
            conn.executemany(
                """
                INSERT INTO rules_fts (rule_id, statement, why, instead, scope)
                VALUES (?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
            raw_rows: list[tuple[str, float, str | None]] = conn.execute(
                f"""
                SELECT
                    rule_id,
                    -bm25(rules_fts, ?, ?, ?, ?, ?) AS score,
                    snippet(rules_fts, -1, '', '', '...', {_SNIPPET_MAX_TOKENS}) AS snippet
                FROM rules_fts
                WHERE rules_fts MATCH ?
                """,
                (
                    BM25_WEIGHT_ID,
                    BM25_WEIGHT_STATEMENT,
                    BM25_WEIGHT_WHY,
                    BM25_WEIGHT_INSTEAD,
                    BM25_WEIGHT_SCOPE,
                    fts_query,
                ),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "fts5" in str(exc).lower():
                msg = (
                    "SQLite FTS5 support is required for mementic search, "
                    "but this Python build's sqlite3 lacks the fts5 module."
                )
                raise RuntimeError(msg) from exc
            raise

    positive_rows = [row for row in raw_rows if row[1] > 0.0]
    if not positive_rows:
        return RuleSearchResult(
            rules=[],
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    min_score = max(row[1] for row in positive_rows) * relative_cutoff
    rule_by_id = {rule.id: rule for rule in rules}
    matched_rules: list[RuleMatch] = []

    for rule_id, score, snippet in positive_rows:
        if score < min_score:
            continue
        rule = rule_by_id.get(rule_id)
        if rule is not None:
            matched_rules.append(RuleMatch(entry=rule, score=score, snippet=snippet or ""))

    _sort_rule_matches(matched_rules)
    return RuleSearchResult(
        rules=matched_rules,
        normalized_terms=normalized_terms,
        all_stop_words=False,
    )
