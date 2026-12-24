"""Transient SQLite FTS5 BM25 retrieval engine for rules."""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from mementic.models import Rule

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


def _build_fts_query(normalized_terms: Sequence[str]) -> str:
    """Build an OR-joined FTS5 MATCH expression (exact for 2-char terms, prefix for 3+)."""
    return " OR ".join(f'"{term}"' if len(term) < 3 else f'"{term}"*' for term in normalized_terms)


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
            raw_rows: list[tuple[int, float, str | None]] = conn.execute(
                f"""
                SELECT
                    rowid,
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
    matched_rules: list[RuleMatch] = []

    for rowid, score, snippet in positive_rows:
        if score < min_score:
            continue
        if 1 <= rowid <= len(rules):
            matched_rules.append(
                RuleMatch(entry=rules[rowid - 1], score=score, snippet=snippet or "")
            )

    _sort_rule_matches(matched_rules)
    return RuleSearchResult(
        rules=matched_rules,
        normalized_terms=normalized_terms,
        all_stop_words=False,
    )
