"""Unit and performance tests for the FTS5 BM25 retrieval engine."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

from mementic.context import (
    RELATIVE_SCORE_CUTOFF,
    STOP_WORDS,
    ConstraintMatch,
    DecisionMatch,
    RuleMatch,
    RuleSearchResult,
    SearchResult,
    StoreSearchResult,
    normalize_query_terms,
    search_entries,
    search_rules,
    search_store,
)
from mementic.models import Constraint, Decision, Rule
from mementic.store import MementicStore


def _decision(
    entry_id: str,
    title: str,
    rationale: str = "",
    created_at: str = "2026-01-01T00:00:00+00:00",
) -> Decision:
    return Decision(
        id=entry_id,
        title=title,
        rationale=rationale,
        created_at=created_at,
    )


def _constraint(
    entry_id: str,
    description: str,
    created_at: str = "2026-01-01T00:00:00+00:00",
) -> Constraint:
    return Constraint(
        id=entry_id,
        description=description,
        created_at=created_at,
    )


def test_porter_stemming_matches_morphological_variants() -> None:
    decisions = [
        _decision("d-cache", "Enable response caching", "Reduces repeated disk reads."),
        _decision("d-decide", "Team decided on flat tables", "Simplifies storage."),
        _decision("d-decisions", "Record architectural decisions", "Keeps history auditable."),
        _decision("d-other", "Use ruff for linting", "Fast Python linter."),
    ]

    cache_result = search_entries(decisions, [], ["cache"])
    assert [m.entry.id for m in cache_result.decisions] == ["d-cache"]

    decide_result = search_entries(decisions, [], ["decide"])
    assert [m.entry.id for m in decide_result.decisions] == ["d-decide"]

    decision_result = search_entries(decisions, [], ["decision"])
    assert [m.entry.id for m in decision_result.decisions] == ["d-decisions"]


def test_bm25_column_weights_title_over_description_over_rationale() -> None:
    filler = [
        _decision(f"d-filler-{i}", f"Unrelated topic {i}", f"Background details {i}")
        for i in range(10)
    ]
    decisions = [
        *filler,
        _decision("d-title", "walmode storage", "alpha beta"),
        _decision("d-rationale", "alpha beta", "walmode storage"),
    ]
    constraints = [
        _constraint("c-desc", "walmode storage alpha beta"),
    ]

    result = search_entries(decisions, constraints, ["walmode"])

    scores = {
        **{m.entry.id: m.score for m in result.decisions},
        **{m.entry.id: m.score for m in result.constraints},
    }
    assert scores["d-title"] > scores["c-desc"] > scores["d-rationale"]
    assert [m.entry.id for m in result.decisions] == ["d-title", "d-rationale"]


def test_stop_words_stripped_from_natural_question() -> None:
    normalized = normalize_query_terms(["what did we decide on sqlite"])
    assert normalized == ["decide", "sqlite"]

    decisions = [
        _decision("d-sqlite", "Use SQLite for local storage", "Zero external daemon required."),
        _decision("d-other", "Use ruff for formatting", "Consistent style."),
    ]
    result = search_entries(decisions, [], ["what did we decide on sqlite"])

    assert result.normalized_terms == ["decide", "sqlite"]
    assert result.all_stop_words is False
    assert [m.entry.id for m in result.decisions] == ["d-sqlite"]


def test_all_stop_words_returns_clean_empty_with_flag() -> None:
    decisions = [
        _decision("d-1", "What did we do on the database", "Some rationale."),
    ]
    constraints = [
        _constraint("c-1", "Never mutate graph on read."),
    ]

    result = search_entries(decisions, constraints, ["what did we do on the"])

    assert result.decisions == []
    assert result.constraints == []
    assert result.normalized_terms == []
    assert result.all_stop_words is True


def test_empty_or_whitespace_query_returns_empty_without_stop_word_flag() -> None:
    decisions = [_decision("d-1", "Use SQLite", "Embedded store.")]

    empty_result = search_entries(decisions, [], [])
    assert empty_result == SearchResult(
        constraints=[],
        decisions=[],
        normalized_terms=[],
        all_stop_words=False,
    )

    whitespace_result = search_entries(decisions, [], ["   ", "\t"])
    assert whitespace_result == SearchResult(
        constraints=[],
        decisions=[],
        normalized_terms=[],
        all_stop_words=False,
    )


def test_relative_cutoff_drops_weak_tail_noise() -> None:
    strong = _decision(
        "d-strong",
        "SQLite walmode storage",
        "Enable walmode for concurrent SQLite storage readers.",
    )
    weak_noise = [
        _decision(f"d-noise-{i}", f"General storage note {i}", f"Routine storage detail {i}.")
        for i in range(15)
    ]

    result = search_entries(
        [strong, *weak_noise],
        [],
        ["sqlite", "walmode", "storage"],
        relative_cutoff=RELATIVE_SCORE_CUTOFF,
    )

    assert [m.entry.id for m in result.decisions] == ["d-strong"]


def test_live_outranks_deprecated_at_equal_relevance() -> None:
    live = _decision(
        "d-live",
        "Use SQLite FTS5",
        "Fast stdlib full-text retrieval.",
        created_at="2026-01-01T00:00:00+00:00",
    )
    deprecated_newer = _decision(
        "d-deprecated",
        "Use SQLite FTS5",
        "Fast stdlib full-text retrieval.",
        created_at="2026-06-01T00:00:00+00:00",
    )

    result = search_entries(
        [deprecated_newer, live],
        [],
        ["sqlite", "fts5"],
        deprecated_decision_ids={"d-deprecated"},
    )

    assert [m.entry.id for m in result.decisions] == ["d-live", "d-deprecated"]
    assert result.decisions[0].is_deprecated is False
    assert result.decisions[1].is_deprecated is True


def test_deterministic_tie_break_recency_then_id() -> None:
    older = _decision(
        "d-a-older",
        "Use SQLite FTS5",
        "Identical text.",
        created_at="2026-01-01T00:00:00+00:00",
    )
    newer_b = _decision(
        "d-b-newer",
        "Use SQLite FTS5",
        "Identical text.",
        created_at="2026-03-01T00:00:00+00:00",
    )
    newer_a = _decision(
        "d-a-newer",
        "Use SQLite FTS5",
        "Identical text.",
        created_at="2026-03-01T00:00:00+00:00",
    )

    result = search_entries([older, newer_b, newer_a], [], ["sqlite", "fts5"])

    assert [m.entry.id for m in result.decisions] == [
        "d-a-newer",
        "d-b-newer",
        "d-a-older",
    ]


@pytest.mark.parametrize(
    "raw_query",
    [
        ["sqlite?"],
        ['"sqlite"'],
        ["fts5-bm25"],
        ["mementic/context/search.py"],
        ["NOT sqlite"],
        ["sqlite NEAR fts5"],
        ["sqlite*"],
        ["title:sqlite"],
        ["?\"'-/*:"],
    ],
)
def test_fts5_special_characters_do_not_raise(raw_query: list[str]) -> None:
    decisions = [
        _decision("d-1", "Use SQLite FTS5 BM25", "Lives in mementic/context/search.py."),
    ]
    result = search_entries(decisions, [], raw_query)
    assert isinstance(result, SearchResult)


def test_2000_entries_under_300ms() -> None:
    # Spec 51 targets < 300ms locally; default to 0.5s to avoid flakiness on slow CI/Windows
    # runners, while allowing callers to tighten or relax via MEMENTIC_SEARCH_BUDGET_S.
    budget_s = float(os.environ.get("MEMENTIC_SEARCH_BUDGET_S", "0.5"))
    decisions = [
        _decision(
            f"d-{i:04d}",
            f"Architectural decision {i} on storage and indexing",
            f"Rationale {i} discussing sqlite fts5 performance and schema stability.",
            created_at=f"2026-01-{(i % 28) + 1:02d}T00:00:00+00:00",
        )
        for i in range(1000)
    ]
    constraints = [
        _constraint(
            f"c-{i:04d}",
            f"Constraint {i} enforcing deterministic retrieval for module_{i % 20}.py",
            created_at=f"2026-01-{(i % 28) + 1:02d}T00:00:00+00:00",
        )
        for i in range(1000)
    ]

    start = time.perf_counter()
    result = search_entries(
        decisions,
        constraints,
        ["sqlite", "fts5", "deterministic", "retrieval"],
    )
    elapsed = time.perf_counter() - start

    assert elapsed < budget_s, f"2,000-entry search took {elapsed:.3f}s (budget < {budget_s:.3f}s)"
    assert result.decisions
    assert result.constraints


def test_normalize_query_terms_deduplicates_preserving_order() -> None:
    assert normalize_query_terms(["SQLite", "cache", "sqlite", "the", "CACHE"]) == [
        "sqlite",
        "cache",
    ]
    assert "what" in STOP_WORDS


def test_search_dataclasses_are_keyword_only() -> None:
    decision = _decision("d-1", "Title", "Rationale")
    constraint = _constraint("c-1", "Description")
    with pytest.raises(TypeError):
        DecisionMatch(decision, 1.0)  # type: ignore[misc]
    with pytest.raises(TypeError):
        ConstraintMatch(constraint, 1.0)  # type: ignore[misc]
    with pytest.raises(TypeError):
        SearchResult([], [], [])  # type: ignore[misc]
    with pytest.raises(TypeError):
        StoreSearchResult(SearchResult(constraints=[], decisions=[], normalized_terms=[]), {}, {})  # type: ignore[misc]


def test_search_store_returns_ranked_matches_and_successors(tmp_path: Path) -> None:
    with MementicStore(tmp_path / "graph.db") as store:
        store.add_decision(
            entry_id="d-old",
            title="Use SQLite rollback journal",
            rationale="Legacy mode.",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_decision(
            entry_id="d-new",
            title="Use SQLite WAL mode",
            rationale="Better concurrency.",
            created_at="2026-02-01T00:00:00+00:00",
        )
        store.deprecate(
            "decision",
            "d-old",
            reason="Switched to WAL",
            replaced_by="d-new",
        )

        result = search_store(store, ["sqlite"])

    assert [m.entry.id for m in result.search.decisions] == ["d-new", "d-old"]
    assert result.search.decisions[1].is_deprecated is True
    assert result.decision_successors == {"d-old": [("d-new", "Use SQLite WAL mode")]}
    assert result.constraint_successors == {}


def test_normalize_drops_single_char_tokens_and_contraction_fragments() -> None:
    assert normalize_query_terms(["what's the CLI's x"]) == ["cli"]
    assert normalize_query_terms(["don't we've they're you'll shouldn't"]) == []


def test_single_letter_token_and_contraction_stop_words_do_not_match_graph() -> None:
    decisions = [
        _decision("d-1", "SQLite storage", "Stores architectural rules safely."),
        _decision("d-2", "System schema", "Structured tables."),
    ]
    constraints = [
        _constraint("c-1", "Strict schema validation required."),
    ]

    no_match = search_entries(decisions, constraints, ["s zzzqqq"])
    assert no_match.decisions == []
    assert no_match.constraints == []
    assert no_match.normalized_terms == ["zzzqqq"]
    assert no_match.all_stop_words is False

    contraction_only = search_entries(decisions, constraints, ["what's it"])
    assert contraction_only.decisions == []
    assert contraction_only.constraints == []
    assert contraction_only.normalized_terms == []
    assert contraction_only.all_stop_words is True


def test_two_char_token_uses_exact_match_not_prefix() -> None:
    decisions = [
        _decision("d-exact", "Use stable id values", "Every entry has an id."),
        _decision("d-identifier", "Generate identifier slugs", "Readable identifiers."),
        _decision("d-idle", "Close idle connections", "Avoid holding locks while idle."),
    ]

    result = search_entries(decisions, [], ["id"])

    assert [m.entry.id for m in result.decisions] == ["d-exact"]


def test_relative_cutoff_is_computed_per_section() -> None:
    strong_decision = _decision(
        "d-strong",
        "alpharare deltarare epsilonrare",
        "alpharare deltarare epsilonrare details for primary decision.",
    )
    filler_decisions = [
        _decision(
            f"d-fill-{i}",
            f"gammacommon {'betamid ' if i < 6 else ''}note {i}",
            f"gammacommon detail {i}.",
        )
        for i in range(25)
    ]
    relevant_constraint = _constraint(
        "c-relevant",
        "betamid rule enforced on storage",
    )
    weak_noise_constraints = [
        _constraint(f"c-noise-{i}", f"gammacommon routine check {i}") for i in range(15)
    ]

    result = search_entries(
        [strong_decision, *filler_decisions],
        [relevant_constraint, *weak_noise_constraints],
        ["alpharare", "deltarare", "epsilonrare", "betamid", "gammacommon"],
        relative_cutoff=RELATIVE_SCORE_CUTOFF,
    )

    assert [m.entry.id for m in result.decisions] == ["d-strong"]
    assert [m.entry.id for m in result.constraints] == ["c-relevant"]
    assert result.constraints[0].score < result.decisions[0].score * RELATIVE_SCORE_CUTOFF


def test_missing_fts5_module_raises_clear_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class _NoFts5Conn:
        def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise sqlite3.OperationalError("no such module: fts5")

        def close(self) -> None:
            pass

    monkeypatch.setattr("mementic.context.search.sqlite3.connect", lambda _dsn: _NoFts5Conn())

    with pytest.raises(RuntimeError, match="FTS5"):
        search_entries([_decision("d-1", "SQLite", "Embedded.")], [], ["sqlite"])


def test_non_fts5_operational_error_is_reraised(monkeypatch: pytest.MonkeyPatch) -> None:
    class _BrokenConn:
        def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise sqlite3.OperationalError("database is locked")

        def close(self) -> None:
            pass

    monkeypatch.setattr("mementic.context.search.sqlite3.connect", lambda _dsn: _BrokenConn())

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        search_entries([_decision("d-1", "SQLite", "Embedded.")], [], ["sqlite"])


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
