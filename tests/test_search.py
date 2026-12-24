"""Tests for the transient SQLite FTS5 BM25 rule search engine."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from mementic.context.search import (
    STOP_WORDS,
    RuleMatch,
    RuleSearchResult,
    normalize_query_terms,
    search_rules,
)
from mementic.models import Rule


def test_normalize_query_terms_deduplicates_preserving_order() -> None:
    assert normalize_query_terms(["SQLite", "cache", "sqlite", "the", "CACHE"]) == [
        "sqlite",
        "cache",
    ]
    assert "what" in STOP_WORDS


def test_normalize_drops_single_char_tokens_and_contraction_fragments() -> None:
    assert normalize_query_terms(["what's the CLI's x"]) == ["cli"]
    assert normalize_query_terms(["don't we've they're you'll shouldn't"]) == []


def test_in_memory_fts5_ranks_markdown_rules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect_targets: list[str] = []
    real_connect = sqlite3.connect

    def _spy_connect(database: str, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        connect_targets.append(str(database))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr("mementic.context.search.sqlite3.connect", _spy_connect)
    monkeypatch.chdir(tmp_path)

    filler = [
        Rule(
            id=f"filler-rule-{i}",
            statement=f"Unrelated architectural guideline {i}",
            why=f"General project rationale {i}.",
            created_at="2026-01-01",
        )
        for i in range(10)
    ]
    stmt_rule = Rule(
        id="stmt-rule",
        statement="Enable response caching for queries",
        why="Reduces repeated work.",
        created_at="2026-02-01",
    )
    why_rule = Rule(
        id="why-rule",
        statement="Keep storage stateless",
        why="Avoids stale response caching bugs.",
        created_at="2026-02-01",
    )
    instead_rule = Rule(
        id="instead-rule",
        kind="rejected",
        statement="Add global disk index",
        why="Adds sync complexity.",
        instead="Use explicit in-memory caching per call.",
        created_at="2026-02-01",
    )
    scope_rule = Rule(
        id="scope-rule",
        statement="Keep CLI helpers isolated",
        why="Fast startup.",
        scope=["mementic/cache/loader.py"],
        created_at="2026-02-01",
    )
    id_rule = Rule(
        id="explicit-cache-policy",
        statement="Follow lifecycle conventions",
        why="Predictable teardown.",
        created_at="2026-02-01",
    )

    all_rules = [*filler, why_rule, instead_rule, scope_rule, id_rule, stmt_rule]

    # Porter stemming: "cache" matches "caching" across statement, why, instead, id, and scope.
    result = search_rules(all_rules, ["cache"], relative_cutoff=0.0)
    assert isinstance(result, RuleSearchResult)
    assert result.normalized_terms == ["cache"]
    assert result.all_stop_words is False
    assert all(isinstance(match, RuleMatch) for match in result.rules)

    matched_ids = [match.entry.id for match in result.rules]
    assert matched_ids[0] == "stmt-rule"
    assert set(matched_ids) == {
        "stmt-rule",
        "why-rule",
        "instead-rule",
        "scope-rule",
        "explicit-cache-policy",
    }

    # Transient :memory: connection only; zero bytes written to disk.
    assert connect_targets == [":memory:"]
    assert list(tmp_path.iterdir()) == []

    # Stop-word and empty query edge cases.
    stop_res = search_rules(all_rules, ["what is the"])
    assert stop_res == RuleSearchResult(rules=[], normalized_terms=[], all_stop_words=True)

    empty_res = search_rules(all_rules, ["   "])
    assert empty_res == RuleSearchResult(rules=[], normalized_terms=[], all_stop_words=False)

    # Keyword-only dataclasses.
    with pytest.raises(TypeError):
        RuleMatch(stmt_rule, 1.0)  # type: ignore[misc]
    with pytest.raises(TypeError):
        RuleSearchResult([], [])  # type: ignore[misc]

    # Missing FTS5 module raises a clear RuntimeError; other operational errors re-raise.
    class _NoFts5Conn:
        def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise sqlite3.OperationalError("no such module: fts5")

        def close(self) -> None:
            pass

    monkeypatch.setattr("mementic.context.search.sqlite3.connect", lambda _dsn: _NoFts5Conn())
    with pytest.raises(RuntimeError, match="FTS5"):
        search_rules([stmt_rule], ["cache"])

    class _LockedConn:
        def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise sqlite3.OperationalError("database is locked")

        def close(self) -> None:
            pass

    monkeypatch.setattr("mementic.context.search.sqlite3.connect", lambda _dsn: _LockedConn())
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        search_rules([stmt_rule], ["cache"])


def test_search_rules_preserves_active_and_archived_with_same_id() -> None:
    """When active and archived rules share an id, rowid lookup preserves both distinct rules."""
    active_rule = Rule(
        id="jwt-policy",
        statement="Validate JWT tokens with strict audience checks.",
        why="Prevents cross-service token replay.",
        created_at="2026-12-24",
        archived=False,
    )
    archived_rule = Rule(
        id="jwt-policy",
        statement="Validate JWT tokens using legacy HS256 secret.",
        why="Old policy before key rotation.",
        created_at="2026-01-01",
        archived=True,
        deprecated_at="2026-06-01",
    )

    result = search_rules([active_rule, archived_rule], ["jwt", "tokens"], relative_cutoff=0.0)
    assert len(result.rules) == 2
    assert [match.entry.archived for match in result.rules] == [False, True]
    assert result.rules[0].entry is active_rule
    assert result.rules[1].entry is archived_rule
