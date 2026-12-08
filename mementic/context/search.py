"""Transient SQLite FTS5 BM25 retrieval engine for decisions and constraints."""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar

from mementic.models import Constraint, Decision

BM25_WEIGHT_TITLE: float = 3.0
BM25_WEIGHT_DESCRIPTION: float = 2.0
BM25_WEIGHT_RATIONALE: float = 1.0
RELATIVE_SCORE_CUTOFF: float = 0.25

STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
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
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "she",
        "should",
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
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

_TOKEN_PATTERN: re.Pattern[str] = re.compile(r"[^\W_]+", re.UNICODE)
_SCORE_TIE_DECIMALS: int = 9
_SNIPPET_MAX_TOKENS: int = 16

EntryT = TypeVar("EntryT", bound="Constraint | Decision")


@dataclass(kw_only=True)
class SearchMatch(Generic[EntryT]):
    """A single entry matched by FTS5 BM25 search.

    Attributes:
        entry: Matched decision or constraint.
        score: Positive BM25 relevance score (higher is more relevant).
        is_deprecated: Whether the entry is currently deprecated.
        snippet: Extracted FTS5 snippet around the matched terms.
    """

    entry: EntryT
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

    constraints: list[SearchMatch[Constraint]]
    decisions: list[SearchMatch[Decision]]
    normalized_terms: list[str]
    all_stop_words: bool = False


def normalize_query_terms(raw_terms: Sequence[str]) -> list[str]:
    """Tokenize, lowercase, strip stop words, and deduplicate query terms.

    Args:
        raw_terms: Raw query strings or CLI tokens.

    Returns:
        Deduplicated searchable tokens in first-seen order.
    """
    tokens = _TOKEN_PATTERN.findall(" ".join(raw_terms).lower())
    return list(dict.fromkeys(token for token in tokens if token not in STOP_WORDS))


def _sort_matches(matches: list[SearchMatch[EntryT]]) -> list[SearchMatch[EntryT]]:
    """Sort matches by relevance desc, liveness, recency desc, and entry ID asc."""
    matches.sort(key=lambda match: match.entry.id)
    matches.sort(key=lambda match: match.entry.created_at, reverse=True)
    matches.sort(key=lambda match: match.is_deprecated)
    matches.sort(key=lambda match: round(match.score, _SCORE_TIE_DECIMALS), reverse=True)
    return matches


def _build_fts_query(normalized_terms: Sequence[str]) -> str:
    """Build an OR-joined FTS5 prefix MATCH expression from normalized tokens."""
    return " OR ".join(f'"{term}"*' for term in normalized_terms)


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
        relative_cutoff: Minimum score fraction relative to the top match across sections.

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

    positive_rows = [row for row in raw_rows if row[2] > 0.0]
    if not positive_rows:
        return SearchResult(
            constraints=[],
            decisions=[],
            normalized_terms=normalized_terms,
            all_stop_words=False,
        )

    # Relative cutoff avoids dropping matches when SQLite FTS5 clamps IDF to 1e-6 (df >= N/2).
    top_score = max(row[2] for row in positive_rows)
    min_score = top_score * relative_cutoff

    decision_by_id = {d.id: d for d in decisions}
    constraint_by_id = {c.id: c for c in constraints}
    deprecated_decisions = set(deprecated_decision_ids)
    deprecated_constraints = set(deprecated_constraint_ids)

    matched_decisions: list[SearchMatch[Decision]] = []
    matched_constraints: list[SearchMatch[Constraint]] = []

    for entry_id, entry_type, score, snippet in positive_rows:
        if score < min_score:
            continue
        snippet_text = snippet or ""
        if entry_type == "decision":
            decision = decision_by_id.get(entry_id)
            if decision is not None:
                matched_decisions.append(
                    SearchMatch(
                        entry=decision,
                        score=score,
                        is_deprecated=entry_id in deprecated_decisions,
                        snippet=snippet_text,
                    )
                )
        elif entry_type == "constraint":
            constraint = constraint_by_id.get(entry_id)
            if constraint is not None:
                matched_constraints.append(
                    SearchMatch(
                        entry=constraint,
                        score=score,
                        is_deprecated=entry_id in deprecated_constraints,
                        snippet=snippet_text,
                    )
                )

    return SearchResult(
        constraints=_sort_matches(matched_constraints),
        decisions=_sort_matches(matched_decisions),
        normalized_terms=normalized_terms,
        all_stop_words=False,
    )
