"""Tests for pure slug-prefix resolution helpers."""

from __future__ import annotations

import ast
from collections.abc import Generator
from pathlib import Path

import pytest

import mementic.refs as refs_mod
from mementic.models import Rule
from mementic.refs import (
    DEFAULT_REF_KINDS,
    MIN_PREFIX_LENGTH,
    AmbiguousRefError,
    RefCandidate,
    resolve_rule_ref,
    resolve_rule_refs,
    resolve_slug_ref,
    resolve_store_ref,
    resolve_store_refs,
)
from mementic.store import MementicStore, RuleStore


@pytest.fixture
def store() -> Generator[MementicStore, None, None]:
    """Fresh in-memory store per test."""
    s = MementicStore(db_path=":memory:")
    yield s
    s.close()


@pytest.mark.parametrize(
    ("ref", "expected_id"),
    [
        ("x", "x"),
        ("d1", "d1"),
        ("use-sqlite", "use-sqlite"),
        ("use-sqlite-wal", "use-sqlite-wal"),
    ],
)
def test_resolve_slug_ref_exact_wins_over_prefix_and_short_ids(
    ref: str,
    expected_id: str,
) -> None:
    """Exact matches win immediately, even for <3-char IDs or prefix-overlapping slugs."""
    candidates = [
        RefCandidate(kind="decision", id="x", title="Short X"),
        RefCandidate(kind="decision", id="x-extra", title="Longer X"),
        RefCandidate(kind="decision", id="d1", title="Decision 1"),
        RefCandidate(kind="decision", id="d10", title="Decision 10"),
        RefCandidate(kind="decision", id="use-sqlite", title="Use SQLite"),
        RefCandidate(kind="decision", id="use-sqlite-wal", title="Use SQLite WAL"),
    ]
    resolved = resolve_slug_ref(ref, candidates)
    assert resolved is not None
    assert resolved.id == expected_id


@pytest.mark.parametrize(
    ("ref", "expected_id"),
    [
        ("USE-SQLITE", "use-sqlite"),
        ("D1", "d1"),
        ("use-sql", "use-sqlite"),
        ("USE-SQL", "use-sqlite"),
        ("No-Rich", "no-rich-imports"),
    ],
)
def test_resolve_slug_ref_case_insensitive_unique_prefix(
    ref: str,
    expected_id: str,
) -> None:
    """Case-insensitive exact and unique >=3-char prefix matches resolve unambiguously."""
    candidates = [
        RefCandidate(kind="decision", id="d1", title="Decision 1"),
        RefCandidate(kind="decision", id="use-sqlite", title="Use SQLite"),
        RefCandidate(kind="constraint", id="no-rich-imports", title="No Rich"),
    ]
    resolved = resolve_slug_ref(ref, candidates)
    assert resolved is not None
    assert resolved.id == expected_id


@pytest.mark.parametrize("ref", ["", "u", "us", "D", "no"])
def test_resolve_slug_ref_rejects_short_non_exact_prefixes(ref: str) -> None:
    """Non-exact references shorter than min_prefix_length return None."""
    candidates = [
        RefCandidate(kind="decision", id="use-sqlite", title="Use SQLite"),
        RefCandidate(kind="decision", id="d1", title="Decision 1"),
        RefCandidate(kind="constraint", id="no-rich", title="No Rich"),
    ]
    assert resolve_slug_ref(ref, candidates) is None


def test_resolve_slug_ref_returns_none_for_unmatched_prefix() -> None:
    """Unknown prefixes return None instead of raising."""
    candidates = [RefCandidate(kind="decision", id="use-sqlite", title="Use SQLite")]
    assert resolve_slug_ref("missing", candidates) is None


def test_resolve_slug_ref_respects_min_prefix_length_override() -> None:
    """Custom min_prefix_length overrides MIN_PREFIX_LENGTH."""
    candidates = [RefCandidate(kind="decision", id="use-sqlite", title="Use SQLite")]
    assert resolve_slug_ref("us", candidates, min_prefix_length=2) == candidates[0]
    assert resolve_slug_ref("use", candidates, min_prefix_length=4) is None


def test_resolve_slug_ref_ambiguous_lists_all_candidates() -> None:
    """Ambiguous prefixes raise AmbiguousRefError with sorted sanitized candidates."""
    candidates = [
        RefCandidate(kind="decision", id="use-sqlite-wal", title="Use SQLite \u2014 WAL"),
        RefCandidate(kind="constraint", id="use-sqlite", title="[tag] SQLite only"),
        RefCandidate(kind="decision", id="other-entry", title="Unrelated"),
    ]
    with pytest.raises(AmbiguousRefError) as exc_info:
        resolve_slug_ref("use-sql", candidates)

    exc = exc_info.value
    assert exc.ref == "use-sql"
    assert [c.id for c in exc.candidates] == ["use-sqlite", "use-sqlite-wal"]
    assert str(exc) == (
        "ambiguous ID prefix 'use-sql' matches 2 entries:\n"
        "  constraint  use-sqlite  [tag] SQLite only\n"
        "  decision  use-sqlite-wal  Use SQLite -- WAL"
    )


def test_resolve_slug_ref_exact_id_collision_raises_ambiguous() -> None:
    """Multiple candidates with the exact same ID raise AmbiguousRefError."""
    candidates = [
        RefCandidate(kind="decision", id="shared-slug", title="Shared Decision"),
        RefCandidate(kind="constraint", id="shared-slug", title="Shared Constraint"),
    ]
    with pytest.raises(AmbiguousRefError) as exc_info:
        resolve_slug_ref("shared-slug", candidates)

    assert [(c.kind, c.id) for c in exc_info.value.candidates] == [
        ("constraint", "shared-slug"),
        ("decision", "shared-slug"),
    ]


def test_ambiguous_ref_error_flattens_multiline_and_tabbed_titles() -> None:
    """AmbiguousRefError renders multi-line and tabbed candidate titles on one line each."""
    candidates = [
        RefCandidate(
            kind="constraint",
            id="rule-alpha",
            title="Line one\nLine two\r\n\tLine three\n",
        ),
        RefCandidate(
            kind="decision",
            id="rule-beta",
            title="First\t\tSecond",
        ),
    ]
    err = AmbiguousRefError("rule-\n", candidates)

    assert str(err) == (
        "ambiguous ID prefix 'rule-' matches 2 entries:\n"
        "  constraint  rule-alpha  Line one Line two Line three\n"
        "  decision  rule-beta  First Second"
    )


def test_resolve_slug_ref_case_insensitive_exact_collision_raises_ambiguous() -> None:
    """Multiple case-insensitive exact matches raise AmbiguousRefError."""
    candidates = [
        RefCandidate(kind="constraint", id="Use-Alpha", title="Rule Alpha"),
        RefCandidate(kind="decision", id="use-alpha", title="Decision Alpha"),
    ]
    with pytest.raises(AmbiguousRefError) as exc_info:
        resolve_slug_ref("USE-ALPHA", candidates)

    assert [c.id for c in exc_info.value.candidates] == ["Use-Alpha", "use-alpha"]


def test_resolve_store_ref_scopes_by_kind(store: MementicStore) -> None:
    """resolve_store_ref filters candidate scope by kinds."""
    store.add_decision(
        entry_id="use-sqlite",
        title="Use SQLite",
        rationale="Simple",
        created_at="2024-01-01T00:00:00Z",
    )
    store.add_constraint(
        entry_id="use-strict-types",
        description="Use strict types",
        created_at="2024-01-01T00:00:00Z",
    )

    assert resolve_store_ref(store, "use-", kinds=("decision",)) == RefCandidate(
        kind="decision",
        id="use-sqlite",
        title="Use SQLite",
    )
    with pytest.raises(AmbiguousRefError):
        resolve_store_ref(store, "use-", kinds=DEFAULT_REF_KINDS)


def test_resolve_store_refs_queries_store_once_per_batch(store: MementicStore) -> None:
    """resolve_store_refs fetches candidate rows once for the entire batch."""
    store.add_decision(
        entry_id="alpha-one",
        title="Alpha One",
        rationale="A",
        created_at="2024-01-01T00:00:00Z",
    )
    store.add_constraint(
        entry_id="beta-two",
        description="Beta Two",
        created_at="2024-01-01T00:00:00Z",
    )
    assert store._conn is not None

    statements: list[str] = []
    store._conn.set_trace_callback(statements.append)
    try:
        resolved = resolve_store_refs(store, ["alpha", "beta", "missing"])
    finally:
        store._conn.set_trace_callback(None)

    assert len(statements) == 1
    assert resolved == [
        RefCandidate(kind="decision", id="alpha-one", title="Alpha One"),
        RefCandidate(kind="constraint", id="beta-two", title="Beta Two"),
        None,
    ]


def test_refs_module_has_no_rich_or_cli_imports() -> None:
    """mementic.refs stays pure with zero Rich or CLI imports."""
    assert MIN_PREFIX_LENGTH == 3
    source_path = Path(refs_mod.__file__ or "")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.append(node.module)
    assert not any(
        name.startswith(("rich", "typer", "mementic.cli", "mementic.console")) for name in imported
    )


def test_resolve_rule_ref_active_and_archived(tmp_path: Path) -> None:
    """resolve_rule_ref and resolve_rule_refs resolve active/archived rules and reject bad refs."""
    store = RuleStore(tmp_path / ".mementic" / "rules", tmp_path / ".mementic" / "archive")
    store.write_rule(
        Rule(
            id="use-plain-text",
            kind="rule",
            statement="Store rules in Markdown.",
            why="Git-native.",
            created_at="2026-12-23",
        )
    )
    store.write_rule(
        Rule(
            id="use-plain-yaml",
            kind="rejected",
            statement="Store rules in raw YAML.",
            why="Harder to read.",
            created_at="2026-12-23",
        )
    )
    store.write_rule(
        Rule(
            id="legacy-sqlite",
            kind="rule",
            statement="Use SQLite.",
            why="Legacy.",
            created_at="2026-12-01",
        )
    )
    store.archive_rule("legacy-sqlite", deprecated_at="2026-12-23", reason="replaced")

    assert resolve_rule_ref(store, "USE-PLAIN-TEXT").id == "use-plain-text"
    assert resolve_rule_ref(store, "use-plain-t").id == "use-plain-text"

    with pytest.raises(ValueError, match="not found"):
        resolve_rule_ref(store, "legacy-sql")

    archived = resolve_rule_ref(store, "LEG", include_archived=True)
    assert archived.id == "legacy-sqlite"
    assert archived.archived is True

    batch = resolve_rule_refs(store, ["use-plain-y", "legacy-"], include_archived=True)
    assert [rule.id for rule in batch] == ["use-plain-yaml", "legacy-sqlite"]

    with pytest.raises(ValueError, match="at least 3"):
        resolve_rule_ref(store, "us")

    with pytest.raises(AmbiguousRefError) as exc_info:
        resolve_rule_ref(store, "use-plain")
    assert [c.id for c in exc_info.value.candidates] == ["use-plain-text", "use-plain-yaml"]

    with pytest.raises(ValueError, match="not found"):
        resolve_rule_ref(store, "does-not-exist", include_archived=True)
