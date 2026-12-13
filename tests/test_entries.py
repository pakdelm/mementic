"""Tests for entry lifecycle operations."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Generator

import pytest

from mementic.entries import (
    MISSING_DECISION_MESSAGE,
    AddOutcome,
    DeprecateOutcome,
    EntryWriter,
    InvalidSuccessorError,
    MissingDecisionError,
    word_overlap,
)
from mementic.refs import AmbiguousRefError
from mementic.store import MementicStore


@pytest.fixture
def store() -> Generator[MementicStore, None, None]:
    """Fresh in-memory store."""
    s = MementicStore(db_path=":memory:")
    yield s
    s.close()


def _seed_decision(
    store: MementicStore,
    entry_id: str = "use-jwt-auth",
    title: str = "Use JWT Auth",
    rationale: str = "Token-based authentication for APIs",
) -> None:
    store.add_decision(
        entry_id=entry_id,
        title=title,
        rationale=rationale,
        created_at="2024-01-01T00:00:00+00:00",
    )


def test_word_overlap_identical_text() -> None:
    assert word_overlap("one two three", "one two three") == 1.0


def test_word_overlap_empty_texts() -> None:
    assert word_overlap("", "") == 1.0


def test_word_overlap_one_empty_text() -> None:
    assert word_overlap("one two", "") == 0.0


def test_word_overlap_partial_sets() -> None:
    assert word_overlap("one two three", "one two four") == pytest.approx(0.5)


def test_add_decision_creates_new_entry(store: MementicStore) -> None:
    result = EntryWriter(store).add_decision(
        title="Use JWT Auth",
        rationale="Token-based authentication for APIs",
        paths=["src/auth.py"],
    )

    assert result.outcome is AddOutcome.CREATED
    assert result.entry_id == "use-jwt-auth"
    stored = store.get_decision(result.entry_id)
    assert stored is not None
    assert stored.paths == ["src/auth.py"]


def test_add_decision_skips_duplicate(store: MementicStore) -> None:
    _seed_decision(store)

    result = EntryWriter(store).add_decision(
        title="Use JWT Auth",
        rationale="Token-based authentication for APIs",
        paths=[],
    )

    assert result.outcome is AddOutcome.DUPLICATE
    stored = store.get_decision("use-jwt-auth")
    assert stored is not None
    assert stored.created_at == "2024-01-01T00:00:00+00:00"


def test_add_decision_replaces_changed_content(store: MementicStore) -> None:
    _seed_decision(store)

    result = EntryWriter(store).add_decision(
        title="Use JWT Auth",
        rationale="Rotated keys replace tokens with signed certificates",
        paths=[],
    )

    assert result.outcome is AddOutcome.REPLACED
    assert result.tombstone_at is not None
    stored = store.get_decision("use-jwt-auth")
    assert stored is not None
    assert "certificates" in stored.rationale
    assert {entry.id for entry in store.get_live_decisions()} == {"use-jwt-auth"}


def test_add_decision_revives_deprecated_entry(store: MementicStore) -> None:
    _seed_decision(store)
    store.deprecate("decision", "use-jwt-auth", reason="old")

    result = EntryWriter(store).add_decision(
        title="Use JWT Auth",
        rationale="Token-based authentication for APIs",
        paths=[],
    )

    assert result.outcome is AddOutcome.REVIVED
    assert result.tombstone_at is not None
    assert {entry.id for entry in store.get_live_decisions()} == {"use-jwt-auth"}


def test_add_constraint_requires_existing_decision(store: MementicStore) -> None:
    with pytest.raises(MissingDecisionError) as excinfo:
        EntryWriter(store).add_constraint(
            description="Services must be stateless",
            paths=["src/services.py"],
            enforced_by="no-such-decision",
        )

    assert "does not exist" in str(excinfo.value)
    assert str(excinfo.value) == MISSING_DECISION_MESSAGE.format(decision_id="no-such-decision")


def test_missing_decision_does_not_deprecate_existing_constraint(
    store: MementicStore,
) -> None:
    store.add_constraint(
        entry_id="services-must-be-stateless",
        description="Services must be stateless",
        created_at="2024-01-01T00:00:00+00:00",
    )

    with pytest.raises(MissingDecisionError):
        EntryWriter(store).add_constraint(
            description="Services must remain stateless",
            paths=["src/services.py"],
            enforced_by="no-such-decision",
        )

    assert store.is_deprecated("constraint", "services-must-be-stateless") is False


def test_add_decision_rejects_empty_slug(store: MementicStore) -> None:
    with pytest.raises(ValueError, match="letter or digit"):
        EntryWriter(store).add_decision(title="!!!", rationale="x", paths=[])


def test_add_constraint_rejects_empty_slug(store: MementicStore) -> None:
    with pytest.raises(ValueError, match="letter or digit"):
        EntryWriter(store).add_constraint(description="!!!", paths=["src/a.py"])


def test_add_constraint_defaults_to_no_paths(store: MementicStore) -> None:
    result = EntryWriter(store).add_constraint(description="All handlers must be stateless")

    assert result.outcome is AddOutcome.CREATED
    stored = store.get_constraint(result.entry_id)
    assert stored is not None
    assert stored.paths == []
    assert store.stats()["paths"] == 0


@pytest.mark.parametrize("bad_path", [".", "./", "", "   "])
def test_add_constraint_rejects_dot_or_empty_path(store: MementicStore, bad_path: str) -> None:
    with pytest.raises(ValueError, match="omit --entity"):
        EntryWriter(store).add_constraint(
            description="All handlers must be stateless",
            paths=[bad_path],
        )

    assert store.get_live_constraints() == []
    assert store.stats()["paths"] == 0


@pytest.mark.parametrize("bad_path", [".", "./", ""])
def test_add_decision_rejects_dot_or_empty_path(store: MementicStore, bad_path: str) -> None:
    with pytest.raises(ValueError, match="omit --entity"):
        EntryWriter(store).add_decision(
            title="Use JWT Auth",
            rationale="Token-based authentication for APIs",
            paths=[bad_path],
        )

    assert store.get_live_decisions() == []
    assert store.stats()["paths"] == 0


def test_add_decision_rejects_existing_constraint_slug(store: MementicStore) -> None:
    store.add_constraint(
        entry_id="shared-id",
        description="Existing constraint",
        created_at="2024-01-01T00:00:00+00:00",
    )
    with pytest.raises(ValueError, match="already exists as a constraint"):
        EntryWriter(store).add_decision(title="Shared Id", rationale="Decision text", paths=[])


def test_failed_successor_write_rolls_back_tombstone(
    store: MementicStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_decision(store)

    def fail_add(**kwargs: object) -> str:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(store, "add_decision", fail_add)
    with pytest.raises(sqlite3.OperationalError):
        EntryWriter(store).add_decision(
            title="Use JWT Auth",
            rationale="Rotated keys replace tokens with signed certificates",
            paths=[],
        )

    assert store.is_deprecated("decision", "use-jwt-auth") is False
    stored = store.get_decision("use-jwt-auth")
    assert stored is not None
    assert "Token-based" in stored.rationale


def test_deprecate_many_reports_each_outcome(store: MementicStore) -> None:
    _seed_decision(store)
    store.add_constraint(
        entry_id="services-must-be-stateless",
        description="Services must be stateless",
        created_at="2024-01-01T00:00:00+00:00",
    )

    results = EntryWriter(store).deprecate_many(
        ["use-jwt-auth", "services-must-be-stateless", "no-such-id"],
        reason="cleanup",
    )

    assert [result.outcome for result in results] == [
        DeprecateOutcome.DEPRECATED,
        DeprecateOutcome.DEPRECATED,
        DeprecateOutcome.NOT_FOUND,
    ]
    assert "not found" in results[-1].message.lower()


def test_deprecate_many_rejects_missing_successor_before_writing(store: MementicStore) -> None:
    _seed_decision(store, "old-rule")
    _seed_decision(store, "other-rule")
    audit_before = store.count_audit_entries()

    with pytest.raises(InvalidSuccessorError) as excinfo:
        EntryWriter(store).deprecate_many(
            ["old-rule", "other-rule"], reason="cleanup", replaced_by="ghost"
        )

    assert excinfo.value.successor_id == "ghost"
    assert str(excinfo.value) == "successor 'ghost' not found"
    assert store.is_deprecated("decision", "old-rule") is False
    assert store.is_deprecated("decision", "other-rule") is False
    assert store.get_all_deprecations() == []
    assert store.count_audit_entries() == audit_before


def test_deprecate_many_rejects_self_successor(store: MementicStore) -> None:
    _seed_decision(store, "alpha-rule")
    _seed_decision(store, "beta-rule")
    audit_before = store.count_audit_entries()

    with pytest.raises(InvalidSuccessorError) as excinfo:
        EntryWriter(store).deprecate_many(["alpha-rule", "beta-rule"], replaced_by="beta-rule")

    assert excinfo.value.successor_id == "beta-rule"
    assert str(excinfo.value) == ("successor 'beta-rule' is being deprecated in the same command")
    assert store.is_deprecated("decision", "alpha-rule") is False
    assert store.is_deprecated("decision", "beta-rule") is False
    assert store.count_audit_entries() == audit_before


def test_deprecate_many_reports_successor_added_for_repeat(store: MementicStore) -> None:
    _seed_decision(store, "old-rule")
    _seed_decision(store, "new-rule")
    _seed_decision(store, "other-rule")
    writer = EntryWriter(store)

    first = writer.deprecate_many(["old-rule"], reason="first", replaced_by="new-rule")
    second = writer.deprecate_many(["old-rule"], reason="second", replaced_by="other-rule")

    assert [result.outcome for result in first] == [DeprecateOutcome.DEPRECATED]
    assert first[0].replaced_by == "new-rule"
    assert [result.outcome for result in second] == [DeprecateOutcome.SUCCESSOR_ADDED]
    assert second[0].replaced_by == "other-rule"
    assert "also superseded" in second[0].message


def test_deprecate_many_plain_path_unchanged(store: MementicStore) -> None:
    _seed_decision(store, "use-jwt-auth")
    _seed_decision(store, "use-sessions")

    results = EntryWriter(store).deprecate_many(
        ["use-jwt-auth", "use-sessions", "no-such-id"],
        reason="cleanup",
    )

    assert [result.outcome for result in results] == [
        DeprecateOutcome.DEPRECATED,
        DeprecateOutcome.DEPRECATED,
        DeprecateOutcome.NOT_FOUND,
    ]
    assert [result.replaced_by for result in results] == [None, None, None]
    assert results[-1].message == "Entity 'no-such-id' not found."


def test_deprecate_many_records_constraint_successor(store: MementicStore) -> None:
    store.add_constraint(
        entry_id="services-must-be-stateless",
        description="Services must be stateless",
        created_at="2024-01-01T00:00:00+00:00",
    )
    _seed_decision(store, "new-rule", title="New Rule")

    results = EntryWriter(store).deprecate_many(
        ["services-must-be-stateless"], reason="moved", replaced_by="new-rule"
    )

    assert [result.outcome for result in results] == [DeprecateOutcome.DEPRECATED]
    assert results[0].replaced_by == "new-rule"
    records = store.get_deprecations_for_entry("constraint", "services-must-be-stateless")
    assert len(records) == 1
    assert records[0]["replaced_by"] == "new-rule"
    latest = store.get_audit_entries(limit=1)[0]
    assert json.loads(latest["details"])["replaced_by"] == "new-rule"


def test_deprecate_many_resolves_unique_prefixes_and_successor(store: MementicStore) -> None:
    _seed_decision(store, "use-jwt-auth", title="Use JWT Auth")
    store.add_constraint(
        entry_id="services-must-be-stateless",
        description="Services must be stateless",
        created_at="2024-01-01T00:00:00+00:00",
    )
    _seed_decision(store, "use-signed-tokens", title="Use Signed Tokens")

    results = EntryWriter(store).deprecate_many(
        ["USE-JWT", "serv", "missing-id"],
        reason="superseded",
        replaced_by="USE-SIGNED",
    )

    assert [result.outcome for result in results] == [
        DeprecateOutcome.DEPRECATED,
        DeprecateOutcome.DEPRECATED,
        DeprecateOutcome.NOT_FOUND,
    ]
    assert [result.entry_id for result in results] == [
        "use-jwt-auth",
        "services-must-be-stateless",
        "missing-id",
    ]
    assert [result.replaced_by for result in results] == [
        "use-signed-tokens",
        "use-signed-tokens",
        None,
    ]
    assert store.is_deprecated("decision", "use-jwt-auth") is True
    assert store.is_deprecated("constraint", "services-must-be-stateless") is True
    assert store.is_deprecated("decision", "use-signed-tokens") is False


def test_deprecate_many_aborts_before_write_on_ambiguous_prefix(store: MementicStore) -> None:
    _seed_decision(store, "unique-old-rule", title="Unique Old Rule")
    _seed_decision(store, "use-sqlite", title="Use SQLite")
    _seed_decision(store, "use-sqlite-wal", title="Use SQLite WAL")
    _seed_decision(store, "live-successor", title="Live Successor")
    audit_before = store.count_audit_entries()

    with pytest.raises(AmbiguousRefError) as excinfo:
        EntryWriter(store).deprecate_many(
            ["unique-old", "use-sql"],
            reason="cleanup",
            replaced_by="live-suc",
        )

    assert [candidate.id for candidate in excinfo.value.candidates] == [
        "use-sqlite",
        "use-sqlite-wal",
    ]
    assert store.is_deprecated("decision", "unique-old-rule") is False
    assert store.get_all_deprecations() == []
    assert store.count_audit_entries() == audit_before


def test_deprecate_many_aborts_before_write_on_ambiguous_replaced_by(
    store: MementicStore,
) -> None:
    _seed_decision(store, "unique-old-rule", title="Unique Old Rule")
    _seed_decision(store, "use-sqlite", title="Use SQLite")
    _seed_decision(store, "use-sqlite-wal", title="Use SQLite WAL")
    audit_before = store.count_audit_entries()

    with pytest.raises(AmbiguousRefError) as excinfo:
        EntryWriter(store).deprecate_many(
            ["unique-old"],
            reason="cleanup",
            replaced_by="use-sql",
        )

    assert [candidate.id for candidate in excinfo.value.candidates] == [
        "use-sqlite",
        "use-sqlite-wal",
    ]
    assert store.is_deprecated("decision", "unique-old-rule") is False
    assert store.get_all_deprecations() == []
    assert store.count_audit_entries() == audit_before


def test_add_constraint_resolves_decision_prefix_and_rejects_ambiguous(
    store: MementicStore,
) -> None:
    _seed_decision(store, "alpha-only-decision", title="Alpha Only Decision")
    store.add_constraint(
        entry_id="alpha-only-constraint",
        description="Alpha Only Constraint",
        created_at="2024-01-01T00:00:00+00:00",
    )
    _seed_decision(store, "use-sqlite", title="Use SQLite")
    _seed_decision(store, "use-sqlite-wal", title="Use SQLite WAL")

    created = EntryWriter(store).add_constraint(
        description="Keep WAL enabled",
        enforced_by="ALPHA-ONLY",
    )

    assert created.outcome is AddOutcome.CREATED
    stored = store.get_constraint(created.entry_id)
    assert stored is not None
    assert stored.enforced_by == "alpha-only-decision"

    with pytest.raises(AmbiguousRefError) as excinfo:
        EntryWriter(store).add_constraint(
            description="Strict SQLite",
            enforced_by="use-sql",
        )

    assert [candidate.id for candidate in excinfo.value.candidates] == [
        "use-sqlite",
        "use-sqlite-wal",
    ]
    assert store.get_constraint("strict-sqlite") is None


def test_deprecate_many_rejects_self_successor_via_prefix(store: MementicStore) -> None:
    _seed_decision(store, "alpha-rule", title="Alpha Rule")

    with pytest.raises(InvalidSuccessorError) as excinfo:
        EntryWriter(store).deprecate_many(["alp"], replaced_by="ALPHA-R")

    assert excinfo.value.successor_id == "alpha-rule"
    assert str(excinfo.value) == "successor 'alpha-rule' is being deprecated in the same command"
    assert store.is_deprecated("decision", "alpha-rule") is False


def test_add_constraint_rejects_short_non_exact_decision_prefix(store: MementicStore) -> None:
    _seed_decision(store, "alpha-rule", title="Alpha Rule")

    with pytest.raises(MissingDecisionError) as excinfo:
        EntryWriter(store).add_constraint(
            description="Must stay strict",
            enforced_by="al",
        )

    assert excinfo.value.decision_id == "al"
