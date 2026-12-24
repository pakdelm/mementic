"""Tests for the relational memory store."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import warnings
from collections.abc import Generator
from pathlib import Path

import pytest

from mementic.models import RULE_FORMAT_VERSION, Rule
from mementic.paths import (
    ARCHIVE_DIR_NAME,
    RULES_DIR_NAME,
    ProjectPaths,
    archive_dir,
    rules_dir,
)
from mementic.schema import SCHEMA_VERSION, successor_timestamp, utc_now
from mementic.store import MementicStore, RuleFormatError, RuleStore


@pytest.fixture
def store() -> Generator[MementicStore, None, None]:
    """Fresh in-memory store per test."""
    s = MementicStore(db_path=":memory:")
    yield s
    s.close()


def _add_decision(
    store: MementicStore,
    entry_id: str = "d1",
    rationale: str = "Better performance",
    created_at: str = "2024-01-01T00:00:00Z",
    paths: list[str] | None = None,
) -> None:
    """Seed one decision with sane defaults."""
    store.add_decision(
        entry_id=entry_id,
        title=f"Title {entry_id}",
        rationale=rationale,
        created_at=created_at,
        paths=paths or [],
    )


def _add_constraint(
    store: MementicStore,
    entry_id: str = "c1",
    description: str = "All I/O must be async",
    enforced_by: str = "",
    created_at: str = "2024-01-01T00:00:00Z",
    paths: list[str] | None = None,
) -> None:
    """Seed one constraint with sane defaults."""
    store.add_constraint(
        entry_id=entry_id,
        description=description,
        enforced_by=enforced_by,
        created_at=created_at,
        paths=paths or [],
    )


def test_bulk_load_reads_entry_paths_once_per_type(store: MementicStore) -> None:
    """Bulk entry loads batch entry_paths instead of querying per entry."""
    _add_decision(store, entry_id="d1", paths=["a.py", "b.py"])
    _add_constraint(store, entry_id="c1", paths=["c.py"])
    assert store._conn is not None

    statements: list[str] = []
    store._conn.set_trace_callback(statements.append)
    try:
        store.get_live_decisions()
        store.get_live_constraints()
    finally:
        store._conn.set_trace_callback(None)

    path_selects = [sql for sql in statements if "FROM entry_paths" in sql]
    assert len(path_selects) == 2


class TestReadOnlyStore:
    def test_read_only_store_reads_file_database(self, tmp_path: Path) -> None:
        db = tmp_path / "graph.db"
        writer = MementicStore(db_path=db)
        _add_decision(writer, entry_id="d1")
        _add_constraint(writer, entry_id="c1")
        writer.close()

        reader = MementicStore(db_path=db, read_only=True)
        try:
            assert [d.id for d in reader.get_live_decisions()] == ["d1"]
            assert [c.id for c in reader.get_live_constraints()] == ["c1"]
        finally:
            reader.close()

    def test_read_only_write_raises(self, tmp_path: Path) -> None:
        """mode=ro is structural: even the driver refuses writes."""
        db = tmp_path / "graph.db"
        writer = MementicStore(db_path=db)
        writer.close()

        reader = MementicStore(db_path=db, read_only=True)
        try:
            with pytest.raises(sqlite3.OperationalError):
                reader.add_decision(
                    entry_id="d2",
                    title="T",
                    rationale="r",
                    created_at="2024-01-02T00:00:00Z",
                )
        finally:
            reader.close()

    def test_read_only_missing_file_does_not_create_it(self, tmp_path: Path) -> None:
        db = tmp_path / "missing" / "graph.db"
        with pytest.raises(sqlite3.OperationalError):
            MementicStore(db_path=db, read_only=True)
        assert not (tmp_path / "missing").exists()

    def test_read_only_rejects_uninitialized_database(
        self,
        tmp_path: Path,
    ) -> None:
        db = tmp_path / "graph.db"
        db.write_bytes(b"")  # exists but user_version=0, no schema
        with pytest.raises(RuntimeError, match="Read-only open refused"):
            MementicStore(db_path=db, read_only=True)

    def test_read_only_memory_database_rejected(self) -> None:
        with pytest.raises(ValueError, match="file-backed"):
            MementicStore(db_path=":memory:", read_only=True)


def _raw_conn(store: MementicStore) -> sqlite3.Connection:
    """Return the store's connection for schema-level assertions."""
    conn = store._conn
    assert conn is not None
    return conn


class TestSchema:
    def test_fresh_database_gets_schema_v5(self, tmp_path: Path) -> None:
        db = tmp_path / "graph.db"
        with MementicStore(db_path=db) as store:
            version = _raw_conn(store).execute("PRAGMA user_version").fetchone()[0]
            assert version == SCHEMA_VERSION == 5
            tables = {
                r["name"]
                for r in _raw_conn(store).execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            assert {
                "decisions",
                "constraints",
                "entry_paths",
                "deprecations",
                "audit_log",
            }.issubset(tables)
            # Legacy v4 tables are gone.
            assert "entities" not in tables and "edges" not in tables

    def test_no_status_column_anywhere(self, store: MementicStore) -> None:
        for table in ("decisions", "constraints"):
            cols = {r["name"] for r in _raw_conn(store).execute(f"PRAGMA table_info({table})")}
            assert "status" not in cols

    def test_foreign_keys_pragma_enabled(self, store: MementicStore) -> None:
        fk = _raw_conn(store).execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1

    def test_file_database_uses_wal_journal(self, tmp_path: Path) -> None:
        """WAL is required for writes on sbx virtiofs workspaces."""
        with MementicStore(db_path=tmp_path / "graph.db") as store:
            mode = _raw_conn(store).execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal"

    def test_opening_v4_database_raises_with_migration_hint(
        self,
        tmp_path: Path,
    ) -> None:
        db = tmp_path / "old.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE decisions (id TEXT PRIMARY KEY)")
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
        conn.close()
        with pytest.raises(RuntimeError, match="not auto-upgraded"):
            MementicStore(db_path=db)


class TestConnectionLifecycle:
    def test_context_manager_closes_connection(self, tmp_path: Path) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with MementicStore(db_path=tmp_path / "graph.db") as store:
                assert store._conn is not None
        assert store._conn is None
        assert [w for w in caught if issubclass(w.category, ResourceWarning)] == []

    def test_context_manager_closes_on_exception(self, tmp_path: Path) -> None:
        store = MementicStore(db_path=tmp_path / "graph.db")
        with pytest.raises(RuntimeError, match="boom"):
            with store:
                raise RuntimeError("boom")
        assert store._conn is None

    def test_failed_open_closes_connection(self, tmp_path: Path) -> None:
        db = tmp_path / "old.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE decisions (id TEXT PRIMARY KEY)")
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
        conn.close()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with pytest.raises(RuntimeError, match="not auto-upgraded"):
                MementicStore(db_path=db)
        assert [w for w in caught if issubclass(w.category, ResourceWarning)] == []


class TestEntryCrud:
    def test_add_and_get_roundtrip(self, store: MementicStore) -> None:
        _add_decision(store, "d1", paths=["src/a.py", "src/b.py"])
        _add_constraint(store, "c1", enforced_by="d1", paths=["src/a.py"])
        d = store.get_decision("d1")
        assert d is not None
        assert d.title == "Title d1"
        assert d.paths == ["src/a.py", "src/b.py"]
        c = store.get_constraint("c1")
        assert c is not None
        assert c.enforced_by == "d1"
        assert c.paths == ["src/a.py"]

    def test_get_unknown_entry_returns_none(self, store: MementicStore) -> None:
        assert store.get_decision("nope") is None
        assert store.get_constraint("nope") is None

    def test_get_entry_type(self, store: MementicStore) -> None:
        _add_decision(store, "d1")
        _add_constraint(store, "c1")
        assert store.get_entry_type("d1") == "decision"
        assert store.get_entry_type("c1") == "constraint"
        assert store.get_entry_type("zz") is None

    def test_re_add_overwrites_and_reports_modify(
        self,
        store: MementicStore,
    ) -> None:
        first_action = store.add_decision(
            entry_id="d1",
            title="T",
            rationale="r",
            created_at="2024-01-01T00:00:00Z",
        )
        assert first_action == "add"
        action = store.add_decision(
            entry_id="d1",
            title="T2",
            rationale="r2",
            created_at="2024-01-02T00:00:00Z",
        )
        assert action == "modify"
        d = store.get_decision("d1")
        assert d is not None and d.rationale == "r2"

    def test_replace_paths_on_re_add(self, store: MementicStore) -> None:
        _add_decision(store, "d1", paths=["src/old.py"])
        store.add_decision(
            entry_id="d1",
            title="T",
            rationale="r",
            created_at="2024-01-02T00:00:00Z",
            paths=["src/new.py"],
        )
        d = store.get_decision("d1")
        assert d is not None
        assert d.paths == ["src/new.py"]

    def test_duplicate_paths_deduplicated_in_order(
        self,
        store: MementicStore,
    ) -> None:
        store.add_decision(
            entry_id="d1",
            title="T",
            rationale="r",
            created_at="2024-01-01T00:00:00Z",
            paths=["src/a.py", "src/b.py", "src/a.py"],
        )
        d = store.get_decision("d1")
        assert d is not None
        assert d.paths == ["src/a.py", "src/b.py"]

    def test_cross_type_collision_raises_value_error(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "shared-id")
        with pytest.raises(ValueError, match="already exists as a decision"):
            _add_constraint(store, "shared-id")
        _add_constraint(store, "other")
        with pytest.raises(ValueError, match="already exists as a constraint"):
            _add_decision(store, "other")


class TestForeignKeyEnforcement:
    def test_dangling_enforced_by_raises_integrity_error(
        self,
        store: MementicStore,
    ) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            _add_constraint(store, "c1", enforced_by="missing-decision")

    def test_valid_enforced_by_accepted(self, store: MementicStore) -> None:
        _add_decision(store, "d1")
        _add_constraint(store, "c1", enforced_by="d1")  # no raise
        c = store.get_constraint("c1")
        assert c is not None and c.enforced_by == "d1"

    def test_standalone_constraint_stored_as_null_enforced_by(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "solo", enforced_by="")
        row = (
            _raw_conn(store)
            .execute("SELECT enforced_by FROM constraints WHERE id = 'solo'")
            .fetchone()
        )
        assert row["enforced_by"] is None  # NULL storage...
        c = store.get_constraint("solo")
        assert c is not None and c.enforced_by == ""  # ..."" at read time


class TestUpsertPreservesChildren:
    def test_re_add_decision_with_dependent_constraint_succeeds(
        self,
        store: MementicStore,
    ) -> None:
        """Re-adding a decision that constraints point at must not die.

        INSERT OR REPLACE deletes+reinserts the row, tripping the
        enforced_by foreign key; the UPSERT updates in place instead.
        """
        _add_decision(store, "d1", rationale="v1")
        _add_constraint(store, "c1", enforced_by="d1", paths=["src/a.py"])
        action = store.add_decision(
            entry_id="d1",
            title="Title d1",
            rationale="v2",
            created_at="2024-01-02T00:00:00Z",
        )
        assert action == "modify"
        d = store.get_decision("d1")
        assert d is not None and d.rationale == "v2"
        # The dependent constraint survived and still resolves.
        c = store.get_constraint("c1")
        assert c is not None and c.enforced_by == "d1"
        assert [x.id for x in store.get_live_constraints()] == ["c1"]

    def test_overwrite_constraint_with_paths_succeeds(
        self,
        store: MementicStore,
    ) -> None:
        """Overwriting a constraint while paths exist must not raise."""
        _add_decision(store, "d1")
        _add_constraint(store, "c1", description="v1", paths=["src/a.py"])
        action = store.add_constraint(
            entry_id="c1",
            description="v2",
            enforced_by="d1",
            created_at="2024-01-02T00:00:00Z",
            paths=["src/b.py"],
        )
        assert action == "modify"
        c = store.get_constraint("c1")
        assert c is not None
        assert c.description == "v2"
        assert c.paths == ["src/b.py"]


class TestDerivedLiveness:
    def test_deprecated_entry_excluded_from_live_queries(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        _add_constraint(store, "c1")
        result = store.deprecate("decision", "d1", reason="obsolete")
        assert result["status"] == "deprecated"
        assert [d.id for d in store.get_live_decisions()] == []
        assert [d.id for d in store.get_all_decisions()] == ["d1"]
        assert [c.id for c in store.get_live_constraints()] == ["c1"]
        assert store.is_deprecated("decision", "d1") is True
        assert store.is_deprecated("constraint", "c1") is False

    def test_deprecate_twice_reports_already_deprecated(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        store.deprecate("decision", "d1")
        result = store.deprecate("decision", "d1")
        assert result["status"] == "already_deprecated"

    def test_deprecate_missing_entry_reports_not_found(
        self,
        store: MementicStore,
    ) -> None:
        result = store.deprecate("decision", "ghost")
        assert result["status"] == "not_found"

    def test_readded_incarnation_derives_live_again(
        self,
        store: MementicStore,
    ) -> None:
        """Liveness correlates tombstone time against created_at.

        A deprecations row only kills incarnations it postdates; re-adding
        a slug creates a newer incarnation that derives as live. Re-adds
        are stamped at call time (as the CLI does), so they postdate the
        tombstone.
        """

        _add_decision(store, "d1", rationale="old truth", created_at="2024-01-01T00:00:00Z")
        store.deprecate("decision", "d1", reason="superseded")
        assert store.get_live_decisions() == []
        # Re-add with a current timestamp: new incarnation, tombstone
        # predates it.
        _add_decision(store, "d1", rationale="new truth", created_at=utc_now())
        live = store.get_live_decisions()
        assert [d.id for d in live] == ["d1"]
        assert live[0].rationale == "new truth"
        assert store.is_deprecated("decision", "d1") is False

    def test_superseded_by_column_reports_successor_or_retired(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "old-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "new-d", created_at="2024-02-01T00:00:00Z")
        _add_constraint(store, "dead-c", created_at="2024-01-01T00:00:00Z")
        store.deprecate("decision", "old-d", replaced_by="new-d")
        store.deprecate("constraint", "dead-c")

        pairs = {d.id: sb for d, sb in store.get_decisions_with_liveness()}
        assert pairs["old-d"] == "new-d"
        assert pairs["new-d"] is None

        cpairs = {c.id: sb for c, sb in store.get_constraints_with_liveness()}
        assert cpairs["dead-c"] == "retired"

    def test_decisions_with_liveness_handles_splits_empty_and_readded(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "live-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "single-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "split-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "empty-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "retired-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "readded-d", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "new-a", created_at="2024-02-01T00:00:00Z")
        _add_decision(store, "first", created_at="2024-02-01T00:00:00Z")
        _add_decision(store, "second", created_at="2024-02-01T00:00:00Z")

        store.deprecate("decision", "single-d", replaced_by="new-a")
        store.deprecate("decision", "split-d", replaced_by="first")
        store.deprecate("decision", "split-d", replaced_by="second", additional_successor=True)
        store.record_succession("decision", "split-d", replaced_by="first")
        store.deprecate("decision", "empty-d", replaced_by="")
        store.deprecate("decision", "retired-d")
        readded_stamp = store.deprecate("decision", "readded-d", replaced_by="new-a")["at"]
        _add_decision(store, "readded-d", created_at=successor_timestamp(readded_stamp))

        pairs = {d.id: sb for d, sb in store.get_decisions_with_liveness()}
        assert pairs == {
            "live-d": None,
            "single-d": "new-a",
            "split-d": "first, second",
            "empty-d": "retired",
            "retired-d": "retired",
            "readded-d": None,
            "new-a": None,
            "first": None,
            "second": None,
        }

    def test_constraints_with_liveness_handles_splits_empty_and_readded(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "live-c", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "single-c", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "split-c", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "empty-c", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "retired-c", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "readded-c", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "new-a", created_at="2024-02-01T00:00:00Z")
        _add_constraint(store, "first", created_at="2024-02-01T00:00:00Z")
        _add_constraint(store, "second", created_at="2024-02-01T00:00:00Z")

        store.deprecate("constraint", "single-c", replaced_by="new-a")
        store.deprecate("constraint", "split-c", replaced_by="first")
        store.deprecate("constraint", "split-c", replaced_by="second", additional_successor=True)
        store.record_succession("constraint", "split-c", replaced_by="first")
        store.deprecate("constraint", "empty-c", replaced_by="")
        store.deprecate("constraint", "retired-c")
        readded_stamp = store.deprecate("constraint", "readded-c", replaced_by="new-a")["at"]
        _add_constraint(store, "readded-c", created_at=successor_timestamp(readded_stamp))

        cpairs = {c.id: sb for c, sb in store.get_constraints_with_liveness()}
        assert cpairs == {
            "live-c": None,
            "single-c": "new-a",
            "split-c": "first, second",
            "empty-c": "retired",
            "retired-c": "retired",
            "readded-c": None,
            "new-a": None,
            "first": None,
            "second": None,
        }


class TestSuccessionTimestamps:
    def test_record_succession_returns_tombstone_stamp(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        stamp = store.record_succession("decision", "d1", replaced_by="d1")
        records = store.get_deprecations_for_entry("decision", "d1")
        assert records[0]["at"] == stamp

    def test_deprecate_result_carries_tombstone_stamp(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        result = store.deprecate("decision", "d1", reason="done")
        assert result["status"] == "deprecated"
        records = store.get_deprecations_for_entry("decision", "d1")
        assert result["at"] == records[0]["at"]

    def test_successor_timestamp_strictly_after_any_stamp(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        for _ in range(5):
            stamp = store.deprecate("decision", "d1", replaced_by="d1")["at"]
            created_at = successor_timestamp(stamp)
            # THE invariant: the fresh incarnation always postdates its
            # tombstone, regardless of wall-clock granularity.
            assert created_at > stamp
            store.add_decision(
                entry_id="d1",
                title="T",
                rationale="again",
                created_at=created_at,
            )
            live = store.get_live_decisions()
            assert [d.id for d in live] == ["d1"]

    def test_identical_clock_reads_still_derive_live(
        self,
        store: MementicStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The Windows-clock-collision regression: two wall-clock reads
        returning the SAME string must not strand a dead incarnation."""
        import mementic.store as store_mod

        frozen = "2026-01-01T00:00:00+00:00"
        monkeypatch.setattr(store_mod, "utc_now", lambda: frozen)

        _add_decision(store, "d1", rationale="v1", created_at="2024-01-01T00:00:00Z")
        result = store.deprecate("decision", "d1", reason="x", replaced_by="d1")
        assert result["at"] == frozen  # tombstone came from the frozen clock
        # A naive re-read of the clock would return the identical string;
        # deriving created_at from the tombstone instead makes liveness
        # structural.
        created_at = successor_timestamp(result["at"])
        store.add_decision(
            entry_id="d1",
            title="T",
            rationale="v2",
            created_at=created_at,
        )
        live = store.get_live_decisions()
        assert [d.id for d in live] == ["d1"]
        d = store.get_decision("d1")
        assert d is not None and d.created_at > result["at"]

    def test_rapid_redeprecate_does_not_collide_on_pk(
        self,
        store: MementicStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Deprecate -> re-add -> deprecate again within one clock tick.

        The deprecations PK includes ``at``; two lifecycle events for the
        same entry with an identical coarse-clock stamp used to raise an
        unhandled IntegrityError. The insert now bumps the stamp and
        retries, so both tombstones coexist.
        """
        import mementic.store as store_mod

        frozen = "2026-06-01T12:00:00+00:00"
        monkeypatch.setattr(store_mod, "utc_now", lambda: frozen)

        _add_decision(store, "d1", rationale="v1", created_at="2024-01-01T00:00:00Z")
        first = store.deprecate("decision", "d1", reason="first death")
        created_at = successor_timestamp(first["at"])
        store.add_decision(
            entry_id="d1",
            title="T",
            rationale="v2",
            created_at=created_at,
        )
        second = store.deprecate("decision", "d1", reason="second death")
        assert second["status"] == "deprecated"
        assert second["at"] > first["at"]
        records = store.get_deprecations_for_entry("decision", "d1")
        assert len(records) == 2


class TestPathQueries:
    @pytest.fixture(autouse=True)
    def _seeded(self, store: MementicStore) -> None:
        _add_decision(
            store,
            "d-io",
            paths=["src/services/io.py"],
            created_at="2024-01-01T00:00:00Z",
        )
        _add_decision(
            store,
            "d-models",
            paths=["src/models/base.py", "src/models/types.py"],
            created_at="2024-02-01T00:00:00Z",
        )
        _add_constraint(store, "c-io", paths=["src/services/io.py"])
        _add_constraint(store, "c-models", paths=["src/models/base.py"])

    def test_exact_match_default(self, store: MementicStore) -> None:
        decisions = store.get_decisions_for_path("src/services/io.py")
        assert [(d.id, overlap) for d, overlap in decisions] == [("d-io", 1)]
        assert [c.id for c in store.get_constraints_for_path("src/services/io.py")] == ["c-io"]

    def test_prefix_is_opt_in(self, store: MementicStore) -> None:
        # Exact match does not match directory prefixes.
        assert store.get_decisions_for_path("src/services/") == []
        # Prefix mode does.
        ids = {d.id for d, _ in store.get_decisions_for_path("src/services/", prefix=True)}
        assert ids == {"d-io"}
        assert [c.id for c in store.get_constraints_for_path("src/models/", prefix=True)] == [
            "c-models"
        ]

    def test_overlap_counts_matching_paths(self, store: MementicStore) -> None:
        results = store.get_decisions_for_path("src/models/", prefix=True)
        by_id = {d.id: overlap for d, overlap in results}
        assert by_id["d-models"] == 2

    def test_no_substring_or_suffix_matches(self, store: MementicStore) -> None:
        assert store.get_decisions_for_path("io.py") == []
        assert store.get_decisions_for_path("src/models/base.py.method", prefix=True) == []

    def test_prefix_does_not_substring_match_mid_tree(
        self,
        store: MementicStore,
    ) -> None:
        """Prefix matching anchors at the start of the stored path."""
        _add_decision(
            store,
            "d-docs",
            paths=["docs/src/services/io.py"],
            created_at="2024-03-01T00:00:00Z",
        )
        # "src/services/" must NOT match the nested docs/ copy...
        ids = {d.id for d, _ in store.get_decisions_for_path("src/services/", prefix=True)}
        assert "d-docs" not in ids
        assert ids == {"d-io"}
        cids = {c.id for c in store.get_constraints_for_path("src/services/", prefix=True)}
        assert cids == {"c-io"}
        # ...while the exact path still matches exactly and via prefix.
        exact = store.get_decisions_for_path("docs/src/services/io.py")
        assert [d.id for d, _ in exact] == ["d-docs"]
        pref = store.get_decisions_for_path("docs/src/", prefix=True)
        assert [d.id for d, _ in pref] == ["d-docs"]

    def test_path_exists_filters_dead_paths_and_scores_overlap(
        self,
        store: MementicStore,
    ) -> None:
        """The optional predicate drops dead paths; overlap counts survivors."""
        _add_decision(
            store,
            "d-mixed",
            paths=["live.py", "dead.py", "other.py"],
            created_at="2024-01-01T00:00:00Z",
        )
        _add_constraint(store, "c-dead-path", paths=["gone.py"])

        def only_live(path: str) -> bool:
            return path != "dead.py" and path != "gone.py"

        decisions = store.get_decisions_for_path("", prefix=True, path_exists=only_live)
        by_id = {d.id: overlap for d, overlap in decisions}
        # Only surviving matched paths count toward overlap
        # (dead.py filtered out, live.py + other.py survive).
        assert by_id["d-mixed"] == 2
        # Entries whose every path is dead are dropped entirely.
        assert "c-dead-path" not in {
            c.id for c in store.get_constraints_for_path("", prefix=True, path_exists=only_live)
        }
        # Without the predicate, nothing is filtered (default unchanged):
        # all seeded entries plus the new ones match the empty prefix.
        unfiltered = store.get_decisions_for_path("", prefix=True)
        assert {d.id for d, _ in unfiltered} == {
            "d-io",
            "d-models",
            "d-mixed",
        }
        constraints_unfiltered = store.get_constraints_for_path("", prefix=True)
        assert {c.id for c in constraints_unfiltered} == {
            "c-io",
            "c-models",
            "c-dead-path",
        }

    def test_dead_entries_never_match_paths(self, store: MementicStore) -> None:
        store.deprecate("decision", "d-io")
        assert store.get_decisions_for_path("src/services/io.py") == []

    def test_get_all_paths_distinct_insertion_order(
        self,
        store: MementicStore,
    ) -> None:
        assert store.get_all_paths() == [
            "src/services/io.py",
            "src/models/base.py",
            "src/models/types.py",
        ]

    def test_ancestor_directory_matches_without_sibling_leak(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-src", paths=["src"])
        _add_constraint(store, "c-src-slash", paths=["src/"])
        _add_constraint(store, "c-auth", paths=["src/auth"])
        _add_constraint(store, "c-auth-slash", paths=["src/auth/"])
        _add_decision(store, "d-src", paths=["src"])
        _add_decision(store, "d-src-slash", paths=["src/"])
        _add_decision(store, "d-auth", paths=["src/auth"])
        _add_decision(store, "d-auth-slash", paths=["src/auth/"])

        assert store.get_path_matches("constraint", "src/auth.py") == {
            "c-src": {"src"},
            "c-src-slash": {"src/"},
        }
        assert store.get_path_matches("decision", "src/auth.py") == {
            "d-src": {"src"},
            "d-src-slash": {"src/"},
        }
        assert [c.id for c in store.get_constraints_for_path("src/auth.py")] == [
            "c-src",
            "c-src-slash",
        ]
        assert [(d.id, overlap) for d, overlap in store.get_decisions_for_path("src/auth.py")] == [
            ("d-src", 1),
            ("d-src-slash", 1),
        ]

        assert store.get_path_matches("constraint", "src/authx.py") == {
            "c-src": {"src"},
            "c-src-slash": {"src/"},
        }
        assert [c.id for c in store.get_constraints_for_path("src/authx.py")] == [
            "c-src",
            "c-src-slash",
        ]
        assert [(d.id, overlap) for d, overlap in store.get_decisions_for_path("src/authx.py")] == [
            ("d-src", 1),
            ("d-src-slash", 1),
        ]

    def test_multiple_matching_ancestors_return_entry_once(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-multi", paths=["src", "src/auth"])
        _add_decision(store, "d-multi", paths=["src", "src/auth"])

        assert store.get_path_matches("constraint", "src/auth/login.py") == {
            "c-multi": {"src", "src/auth"},
        }
        assert store.get_path_matches("decision", "src/auth/login.py") == {
            "d-multi": {"src", "src/auth"},
        }
        assert [c.id for c in store.get_constraints_for_path("src/auth/login.py")] == ["c-multi"]
        assert [
            (d.id, overlap) for d, overlap in store.get_decisions_for_path("src/auth/login.py")
        ] == [("d-multi", 2)]

    def test_absolute_path_does_not_expand_ancestors(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-posix", paths=["/repo"])
        _add_constraint(store, "c-drive", paths=["C:/repo"])
        _add_decision(store, "d-posix", paths=["/repo"])
        _add_decision(store, "d-drive", paths=["C:/repo"])

        for query_path in ("/repo/src/a.py", "C:/repo/src/a.py"):
            assert store.get_path_matches("constraint", query_path) == {}
            assert store.get_path_matches("decision", query_path) == {}
            assert store.get_constraints_for_path(query_path) == []
            assert store.get_decisions_for_path(query_path) == []


class TestConstraintPathSets:
    def test_get_constraints_for_paths_matches_exact_paths(self, store: MementicStore) -> None:
        _add_constraint(store, "c-a", paths=["src/a.py"])
        _add_constraint(store, "c-b", paths=["src/b.py"])

        results = store.get_constraints_for_paths(["src/a.py"])

        assert [(c.id, matched) for c, matched in results] == [("c-a", ["src/a.py"])]

    def test_get_constraints_for_paths_matches_directory_binding(
        self,
        store: MementicStore,
    ) -> None:
        """``src/auth`` binds files beneath it but not ``src/auth_legacy.py``."""
        _add_constraint(store, "c-dir", paths=["src/auth"])
        _add_constraint(store, "c-x", paths=["src/authx.py"])

        results = store.get_constraints_for_paths(["src/auth_legacy.py", "src/auth/login.py"])

        assert {c.id: matched for c, matched in results} == {
            "c-dir": ["src/auth/login.py"],
        }

    def test_get_constraints_for_paths_matches_trailing_slash_directory_binding(
        self,
        store: MementicStore,
    ) -> None:
        """``src/auth/`` binds files beneath it without widening to sibling prefixes."""
        _add_constraint(store, "c-dir", paths=["src/auth/"])

        results = store.get_constraints_for_paths(["src/auth_legacy.py", "src/auth/login.py"])

        assert {c.id: matched for c, matched in results} == {
            "c-dir": ["src/auth/login.py"],
        }

    def test_get_constraints_for_paths_does_not_expand_absolute_paths(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-posix", paths=["/repo"])
        _add_constraint(store, "c-drive", paths=["C:/repo"])

        results = store.get_constraints_for_paths(["/repo/src/a.py", "C:/repo/src/a.py"])

        assert results == []

    def test_get_constraints_for_paths_reports_each_constraint_once(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-dir", paths=["src"])

        results = store.get_constraints_for_paths(["src/a.py", "src/b.py"])

        assert len(results) == 1
        constraint, matched = results[0]
        assert constraint.id == "c-dir"
        assert matched == ["src/a.py", "src/b.py"]

    def test_get_constraints_for_paths_excludes_deprecated(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-live", paths=["src/a.py"])
        _add_constraint(store, "c-dead", paths=["src/a.py"])
        store.deprecate("constraint", "c-dead")

        results = store.get_constraints_for_paths(["src/a.py"])

        assert [c.id for c, _ in results] == ["c-live"]

    def test_get_constraints_for_paths_returns_empty_without_matches(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-a", paths=["src/a.py"])

        assert store.get_constraints_for_paths(["docs/readme.md"]) == []

    def test_get_constraints_for_paths_handles_many_paths(self, store: MementicStore) -> None:
        """More than 500 candidate paths exercise the chunked IN query."""
        _add_constraint(store, "c-src", paths=["src"])
        _add_constraint(
            store,
            "c-tail",
            paths=["src/f590.py"],
            created_at="2024-02-01T00:00:00Z",
        )

        results = store.get_constraints_for_paths([f"src/f{i}.py" for i in range(600)])

        by_id = {c.id: matched for c, matched in results}
        assert list(by_id) == ["c-src", "c-tail"]
        assert len(by_id["c-src"]) == 600
        assert by_id["c-tail"] == ["src/f590.py"]


class TestPathlessConstraints:
    def test_get_pathless_constraints_returns_only_unbound_constraints(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-file", paths=["src/a.py"])
        _add_constraint(store, "c-dir", paths=["src/auth"])
        _add_constraint(store, "c-dir-slash", paths=["src/auth/"])
        _add_constraint(store, "c-global-1")
        _add_constraint(store, "c-global-2")

        results = store.get_pathless_constraints()

        assert [(c.id, c.paths) for c in results] == [
            ("c-global-1", []),
            ("c-global-2", []),
        ]

    def test_get_pathless_constraints_excludes_deprecated(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-live", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "c-dead", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "c-readded", description="v1", created_at="2024-01-01T00:00:00Z")
        store.deprecate("constraint", "c-dead", reason="obsolete")
        stamp = store.deprecate("constraint", "c-readded", reason="superseded")["at"]
        _add_constraint(
            store,
            "c-readded",
            description="v2",
            created_at=successor_timestamp(stamp),
        )

        results = store.get_pathless_constraints()

        assert [(c.id, c.description) for c in results] == [
            ("c-live", "All I/O must be async"),
            ("c-readded", "v2"),
        ]

    def test_get_pathless_constraints_orders_by_created_at_then_id(
        self,
        store: MementicStore,
    ) -> None:
        _add_constraint(store, "c-late", created_at="2024-03-01T00:00:00Z")
        _add_constraint(store, "c-tie-b", created_at="2024-02-01T00:00:00Z")
        _add_constraint(store, "c-tie-a", created_at="2024-02-01T00:00:00Z")
        _add_constraint(store, "c-early", created_at="2024-01-01T00:00:00Z")

        results = store.get_pathless_constraints()

        assert [c.id for c in results] == ["c-early", "c-tie-a", "c-tie-b", "c-late"]

    def test_get_pathless_constraints_ignores_decision_paths(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1", paths=["src/app.py"])
        _add_constraint(store, "c-enforced", enforced_by="d1")
        _add_constraint(store, "c-same-id")
        _raw_conn(store).execute(
            "INSERT INTO entry_paths (entry_type, entry_id, path) VALUES (?, ?, ?)",
            ("decision", "c-same-id", "src/other.py"),
        )

        results = store.get_pathless_constraints()

        assert [c.id for c in results] == ["c-enforced", "c-same-id"]

    def test_get_pathless_constraints_raises_when_closed(self, tmp_path: Path) -> None:
        closed_store = MementicStore(db_path=tmp_path / "closed.db")
        closed_store.close()

        with pytest.raises(RuntimeError, match="store connection is closed"):
            closed_store.get_pathless_constraints()


class TestHistoryQueries:
    def test_single_record_lookup(self, store: MementicStore) -> None:
        _add_decision(store, "d1")
        store.deprecate("decision", "d1", reason="moved to services")
        records = store.get_deprecations_for_entry("decision", "d1")
        assert len(records) == 1
        assert records[0]["reason"] == "moved to services"
        assert records[0]["replaced_by"] is None
        assert records[0]["at"]

    def test_transitive_chain_follows_replaced_by(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "a", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "b", created_at="2024-02-01T00:00:00Z")
        _add_decision(store, "c", created_at="2024-03-01T00:00:00Z")
        store.deprecate("decision", "a", reason="v1", replaced_by="b")
        store.deprecate("decision", "b", reason="v2", replaced_by="c")

        chain = store.get_replacement_chain("decision", "a")
        trail = [(r["entry_id"], r["replaced_by"]) for r in chain]
        assert ("a", "b") in trail
        assert ("b", "c") in trail
        # Chronological order across the chain.
        ats = [r["at"] for r in chain]
        assert ats == sorted(ats)

    def test_self_replacement_from_auto_resolve_stays_in_chain(
        self,
        store: MementicStore,
    ) -> None:
        """Same-slug replace writes a tombstone whose successor is itself."""
        _add_decision(store, "x", rationale="v1", created_at="2024-01-01T00:00:00Z")
        store.deprecate("decision", "x", reason="superseded", replaced_by="x")
        chain = store.get_replacement_chain("decision", "x")
        assert len(chain) == 1
        assert chain[0]["replaced_by"] == "x"

    def test_record_succession_adds_pointer_before_readd(
        self,
        store: MementicStore,
    ) -> None:
        """Replace-path succession rows precede the new incarnation."""

        _add_decision(store, "d1", rationale="v1", created_at="2024-01-01T00:00:00Z")
        store.deprecate("decision", "d1", reason="manual kill")
        store.record_succession(
            "decision",
            "d1",
            replaced_by="d1",
            reason="superseded by re-added entry",
        )
        # New incarnation stamped after the succession row derives live.
        _add_decision(store, "d1", rationale="v2", created_at=utc_now())
        assert [d.id for d in store.get_live_decisions()] == ["d1"]
        records = store.get_deprecations_for_entry("decision", "d1")
        reasons = [r["reason"] for r in records]
        assert reasons == ["manual kill", "superseded by re-added entry"]

    def test_full_table_newest_first(self, store: MementicStore) -> None:
        _add_decision(store, "d1", created_at="2024-01-01T00:00:00Z")
        _add_constraint(store, "c1", created_at="2024-01-01T00:00:00Z")
        store.deprecate("decision", "d1")
        store.deprecate("constraint", "c1")
        rows = store.get_all_deprecations()
        assert [r["entry_id"] for r in rows] == ["c1", "d1"]

    def test_prior_incarnation_tombstone_does_not_kill_re_add(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1", created_at="2024-01-01T00:00:00Z")
        store.deprecate("decision", "d1", reason="old death")
        # Re-add at call time (as the CLI does): the prior tombstone now
        # belongs to a replaced incarnation.
        _add_decision(store, "d1", created_at=utc_now())
        records = store.get_deprecations_for_entry("decision", "d1")
        assert len(records) == 1
        assert records[0]["reason"] == "old death"
        assert store.is_deprecated("decision", "d1") is False


class TestValidationAndLifecycle:
    @pytest.mark.parametrize("bad_type", ["entity", "", "DECISION", "rule"])
    def test_deprecate_rejects_unknown_entry_type(
        self,
        store: MementicStore,
        bad_type: str,
    ) -> None:
        with pytest.raises(ValueError, match="entry_type must be"):
            store.deprecate(bad_type, "whatever")

    def test_record_succession_rejects_unknown_entry_type(
        self,
        store: MementicStore,
    ) -> None:
        with pytest.raises(ValueError, match="entry_type must be"):
            store.record_succession("entity", "x", replaced_by="y")

    def test_methods_raise_runtime_error_after_close(
        self,
        tmp_path: Path,
    ) -> None:
        """Closed stores raise RuntimeError instead of asserting."""
        s = MementicStore(db_path=tmp_path / "closed.db")
        s.close()
        with pytest.raises(RuntimeError, match="store connection is closed"):
            s.get_live_decisions()
        # close() stays safe to call twice.
        s.close()


class TestStatsAndAudit:
    def test_stats_keys_and_counts(self, store: MementicStore) -> None:
        assert store.stats() == {
            "decisions": 0,
            "constraints": 0,
            "paths": 0,
            "deprecated": 0,
        }
        _add_decision(store, "d1", paths=["src/a.py"])
        _add_decision(store, "d2")
        _add_constraint(store, "c1")
        store.deprecate("decision", "d2")
        stats = store.stats()
        assert stats == {
            "decisions": 2,
            "constraints": 1,
            "paths": 1,
            "deprecated": 1,
        }

    def test_audit_entries_written_for_add_and_deprecate(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        store.deprecate("decision", "d1", reason="done", replaced_by=None)
        entries = store.get_audit_entries(limit=10)
        actions = [e["action"] for e in entries]
        assert actions[0] == "deprecate"  # newest first
        assert "add" in actions
        details = json.loads(entries[0]["details"])
        assert details["reason"] == "done"

    def test_count_audit_entries_counts_all_changes(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "d1")
        store.deprecate("decision", "d1", replaced_by=None)
        assert store.count_audit_entries() == 2
        assert len(store.get_audit_entries(limit=1)) == 1

    def test_file_backed_store_roundtrip(self, tmp_path: Path) -> None:
        db = tmp_path / "graph.db"
        s1 = MementicStore(db_path=db)
        _add_decision(s1, "persisted")
        s1.close()
        s2 = MementicStore(db_path=db)
        assert [d.id for d in s2.get_live_decisions()] == ["persisted"]
        s2.close()


class TestSuccessorLink:
    def test_additional_successor_appends_second_row(self, store: MementicStore) -> None:
        _add_decision(store, "old")
        _add_decision(store, "new-a")
        _add_decision(store, "new-b")
        store.deprecate("decision", "old", reason="split", replaced_by="new-a")
        result = store.deprecate(
            "decision",
            "old",
            reason="split",
            replaced_by="new-b",
            additional_successor=True,
        )
        assert result["status"] == "successor_added"
        assert result["message"] == "Deprecated decision 'old' (also superseded by 'new-b')"
        assert "at" in result
        rows = store.get_deprecations_for_entry("decision", "old")
        assert [row["replaced_by"] for row in rows] == ["new-a", "new-b"]

    def test_additional_successor_same_target_is_idempotent(self, store: MementicStore) -> None:
        _add_decision(store, "old")
        _add_decision(store, "new-a")
        store.deprecate("decision", "old", replaced_by="new-a")
        result = store.deprecate(
            "decision",
            "old",
            replaced_by="new-a",
            additional_successor=True,
        )
        assert result["status"] == "already_deprecated"
        assert len(store.get_deprecations_for_entry("decision", "old")) == 1

    def test_additional_successor_with_none_reports_already_deprecated(
        self, store: MementicStore
    ) -> None:
        _add_decision(store, "old")
        store.deprecate("decision", "old", reason="retired")
        result = store.deprecate("decision", "old", reason="again", additional_successor=True)
        assert result["status"] == "already_deprecated"
        assert len(store.get_deprecations_for_entry("decision", "old")) == 1

    def test_deprecate_logs_successor_in_audit_details(self, store: MementicStore) -> None:
        _add_decision(store, "old")
        _add_decision(store, "new-a")
        store.deprecate("decision", "old", reason="replaced", replaced_by="new-a")
        latest = store.get_audit_entries(limit=1)[0]
        assert latest["action"] == "deprecate"
        assert json.loads(latest["details"]) == {
            "description": "Title old",
            "reason": "replaced",
            "replaced_by": "new-a",
        }

    def test_split_successor_logs_second_audit_entry(self, store: MementicStore) -> None:
        _add_decision(store, "old")
        _add_decision(store, "new-a")
        _add_decision(store, "new-b")
        store.deprecate("decision", "old", replaced_by="new-a")
        store.deprecate("decision", "old", replaced_by="new-b", additional_successor=True)
        deprecations = [
            entry for entry in store.get_audit_entries(limit=10) if entry["action"] == "deprecate"
        ]
        assert [json.loads(entry["details"]) for entry in deprecations] == [
            {"description": "Title old", "reason": "", "replaced_by": "new-b"},
            {"description": "Title old", "reason": "", "replaced_by": "new-a"},
        ]

    def test_get_successor_map_returns_current_incarnation_only(self, store: MementicStore) -> None:
        _add_decision(store, "old", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "new-a", created_at="2024-02-01T00:00:00Z")
        stamp = store.deprecate("decision", "old", replaced_by="new-a")["at"]
        assert store.get_successor_map("decision", ["old"]) == {"old": [("new-a", "Title new-a")]}
        _add_decision(
            store,
            "old",
            rationale="again",
            created_at=successor_timestamp(stamp),
        )
        assert store.get_successor_map("decision", ["old"]) == {}

    def test_get_successor_map_orders_successors_by_stamp(self, store: MementicStore) -> None:
        _add_decision(store, "old", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "alpha", created_at="2024-02-01T00:00:00Z")
        _add_decision(store, "zulu", created_at="2024-02-01T00:00:00Z")
        store.deprecate("decision", "old", replaced_by="zulu")
        store.deprecate("decision", "old", replaced_by="alpha", additional_successor=True)
        assert store.get_successor_map("decision", ["old"]) == {
            "old": [("zulu", "Title zulu"), ("alpha", "Title alpha")]
        }

    def test_get_successor_map_ignores_retired_without_successor(
        self, store: MementicStore
    ) -> None:
        _add_decision(store, "old")
        _add_decision(store, "new-a")
        _add_decision(store, "retired")
        store.deprecate("decision", "retired")
        store.deprecate("decision", "old", replaced_by="new-a")
        assert store.get_successor_map("decision", ["old", "retired"]) == {
            "old": [("new-a", "Title new-a")]
        }

    def test_get_successor_map_empty_input_returns_empty(self, store: MementicStore) -> None:
        assert store._conn is not None
        statements: list[str] = []
        store._conn.set_trace_callback(statements.append)
        try:
            result = store.get_successor_map("decision", [])
        finally:
            store._conn.set_trace_callback(None)
        assert result == {}
        assert statements == []

    def test_get_successor_map_labels_missing_successor_empty(self, store: MementicStore) -> None:
        _add_decision(store, "old")
        store.deprecate("decision", "old", replaced_by="ghost")
        assert store.get_successor_map("decision", ["old"]) == {"old": [("ghost", "")]}

    def test_get_successor_map_resolves_cross_type_successor(self, store: MementicStore) -> None:
        _add_decision(store, "old")
        _add_constraint(store, "new-c", description="Newest rule")
        store.deprecate("decision", "old", replaced_by="new-c")
        assert store.get_successor_map("decision", ["old"]) == {"old": [("new-c", "Newest rule")]}

    def test_get_successor_map_reports_newest_incarnation_successors(
        self, store: MementicStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The stale successor of a prior incarnation must not leak through.

        ``successor_timestamp`` places the re-added incarnation one microsecond
        past its tombstone, making liveness structural. Freezing the clock keeps
        both tombstone stamps and their ordering deterministic.
        """
        import mementic.store as store_mod

        monkeypatch.setattr(store_mod, "utc_now", lambda: "2024-01-15T00:00:00+00:00")
        _add_decision(store, "old", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "old-succ", created_at="2024-02-01T00:00:00Z")
        _add_decision(store, "new-succ", created_at="2024-02-01T00:00:00Z")
        stamp = store.deprecate("decision", "old", replaced_by="old-succ")["at"]
        monkeypatch.setattr(store_mod, "utc_now", lambda: "2024-01-16T00:00:00+00:00")
        _add_decision(store, "old", created_at=successor_timestamp(stamp))
        store.deprecate("decision", "old", replaced_by="new-succ")

        assert store.get_successor_map("decision", ["old"]) == {
            "old": [("new-succ", "Title new-succ")]
        }

    @pytest.mark.parametrize("entry_ids", [[], ["d1"]])
    @pytest.mark.parametrize("bad_type", ["entity", "", "DECISION", "rule"])
    def test_get_successor_map_rejects_unknown_entry_type(
        self,
        store: MementicStore,
        bad_type: str,
        entry_ids: list[str],
    ) -> None:
        with pytest.raises(ValueError, match="entry_type must be"):
            store.get_successor_map(bad_type, entry_ids)

    def test_get_successor_map_chunks_entries_and_successors(
        self,
        store: MementicStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import mementic.store as store_mod

        monkeypatch.setattr(store_mod, "_IN_CHUNK_SIZE", 2)
        for idx in range(1, 4):
            _add_decision(store, f"old-{idx}")
        _add_decision(store, "succ-1")
        _add_decision(store, "succ-2")
        _add_constraint(store, "succ-3", description="Rule succ-3")

        store.deprecate("decision", "old-1", replaced_by="succ-1")
        store.deprecate("decision", "old-2", replaced_by="succ-2")
        store.deprecate("decision", "old-3", replaced_by="succ-3")

        assert store.get_successor_map("decision", ["old-1", "old-2", "old-3"]) == {
            "old-1": [("succ-1", "Title succ-1")],
            "old-2": [("succ-2", "Title succ-2")],
            "old-3": [("succ-3", "Rule succ-3")],
        }

    def test_get_successor_map_ignores_empty_string_replaced_by(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "old")
        store.deprecate("decision", "old", replaced_by="")
        assert store.get_successor_map("decision", ["old"]) == {}

    def test_get_successor_map_deduplicates_repeated_successors_in_tombstone_order(
        self,
        store: MementicStore,
    ) -> None:
        _add_decision(store, "old", created_at="2024-01-01T00:00:00Z")
        _add_decision(store, "first", created_at="2024-02-01T00:00:00Z")
        _add_decision(store, "second", created_at="2024-02-01T00:00:00Z")
        store.record_succession("decision", "old", replaced_by="first")
        store.record_succession("decision", "old", replaced_by="second")
        store.record_succession("decision", "old", replaced_by="first")

        assert store.get_successor_map("decision", ["old"]) == {
            "old": [("first", "Title first"), ("second", "Title second")]
        }


def test_get_audit_entries_supports_offset_and_zero_limit(store: MementicStore) -> None:
    """Audit paging supports offset slicing and limit=0 for all remaining rows."""
    for idx in range(1, 6):
        _add_decision(store, f"d-{idx}")
    all_entries = store.get_audit_entries(limit=0)
    assert [entry["entity_id"] for entry in all_entries] == ["d-5", "d-4", "d-3", "d-2", "d-1"]
    paged = store.get_audit_entries(limit=2, offset=1)
    assert [entry["entity_id"] for entry in paged] == ["d-4", "d-3"]
    tail = store.get_audit_entries(limit=0, offset=3)
    assert [entry["entity_id"] for entry in tail] == ["d-2", "d-1"]


@pytest.mark.parametrize(
    "bad_kwargs",
    [{"limit": -1}, {"offset": -1}, {"limit": -2, "offset": 0}],
)
def test_get_audit_entries_rejects_negative_limit_or_offset(
    store: MementicStore,
    bad_kwargs: dict[str, int],
) -> None:
    """Negative limit or offset raises ValueError."""
    with pytest.raises(ValueError):
        store.get_audit_entries(**bad_kwargs)


def test_list_ref_entries_filters_by_kind(store: MementicStore) -> None:
    """list_ref_entries filters by requested kinds and returns (kind, id, label)."""
    _add_decision(store, "z-dec")
    _add_decision(store, "a-dec")
    _add_constraint(store, "m-con", description="Enforce async I/O")

    assert store.list_ref_entries() == [
        ("decision", "a-dec", "Title a-dec"),
        ("constraint", "m-con", "Enforce async I/O"),
        ("decision", "z-dec", "Title z-dec"),
    ]
    assert store.list_ref_entries(kinds=("decision",)) == [
        ("decision", "a-dec", "Title a-dec"),
        ("decision", "z-dec", "Title z-dec"),
    ]
    assert store.list_ref_entries(kinds=("constraint",)) == [
        ("constraint", "m-con", "Enforce async I/O"),
    ]
    assert store.list_ref_entries(kinds=()) == []


def test_list_ref_entries_includes_deprecated_entries(store: MementicStore) -> None:
    """list_ref_entries returns both live and deprecated entries."""
    _add_decision(store, "old-dec")
    _add_constraint(store, "old-con", description="Old rule")
    store.deprecate("decision", "old-dec", reason="retired")
    store.deprecate("constraint", "old-con", reason="retired")

    assert store.list_ref_entries() == [
        ("constraint", "old-con", "Old rule"),
        ("decision", "old-dec", "Title old-dec"),
    ]


@pytest.mark.parametrize("bad_kind", ["entity", "", "DECISION", "rule"])
def test_list_ref_entries_rejects_unknown_kind(store: MementicStore, bad_kind: str) -> None:
    """list_ref_entries raises ValueError for unsupported entry kinds."""
    with pytest.raises(ValueError, match="kind must be"):
        store.list_ref_entries(kinds=(bad_kind,))


def test_active_and_archived_file_layout(tmp_path: Path) -> None:
    """Active rules live under .mementic/rules/<slug>.md and archive moves to archive/."""
    assert RULES_DIR_NAME == "rules"
    assert ARCHIVE_DIR_NAME == "archive"
    project_paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)
    assert project_paths.rules_dir == rules_dir(tmp_path) == tmp_path / ".mementic" / "rules"
    assert project_paths.archive_dir == archive_dir(tmp_path) == tmp_path / ".mementic" / "archive"

    rule_store = RuleStore(project_paths.rules_dir, project_paths.archive_dir)
    rule = Rule(
        id="use-utf8-rules",
        statement="Store rules as UTF-8 Markdown — never binary blobs.",
        why="Git diffs stay readable.",
        created_at="2026-12-23",
        scope=["mementic/store.py"],
    )
    active_path = rule_store.write_rule(rule)
    assert active_path == tmp_path / ".mementic" / "rules" / "use-utf8-rules.md"
    assert active_path.is_file()
    assert "—" in active_path.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="use-utf8-rules"):
        rule_store.write_rule(rule)

    archived_path = rule_store.archive_rule(
        "use-utf8-rules",
        deprecated_at="2026-12-24",
        reason="Replaced by newer convention",
    )
    assert archived_path == tmp_path / ".mementic" / "archive" / "use-utf8-rules.md"
    assert archived_path.is_file()
    assert not active_path.exists()
    assert rule_store.has_archived_slug("use-utf8-rules") is True
    assert rule_store.has_archived_slug("use-utf8") is False

    # Re-writing and archiving the same slug disambiguates rather than overwriting.
    rule_store.write_rule(rule)
    second_archived = rule_store.archive_rule("use-utf8-rules", deprecated_at="2026-12-24")
    assert second_archived == tmp_path / ".mementic" / "archive" / "use-utf8-rules-2026-12-24.md"
    assert archived_path.is_file()
    assert second_archived.is_file()

    rule_store.write_rule(rule)
    third_archived = rule_store.archive_rule("use-utf8-rules", deprecated_at="2026-12-24")
    assert third_archived == tmp_path / ".mementic" / "archive" / "use-utf8-rules-2026-12-24-2.md"
    assert rule_store.has_archived_slug("use-utf8-rules") is True

    rejected = Rule(
        id="no-disk-cache",
        kind="rejected",
        statement="Add a persistent SQLite cache file.",
        why="In-memory FTS5 is fast enough.",
        instead="Index directly into :memory: per invocation.",
        created_at="2026-12-23",
        scope=["mementic/store.py", "mementic/context/"],
    )
    rule_store.write_rule(rejected)
    assert rule_store.stats() == {
        "rules": 0,
        "rejected": 1,
        "scoped_paths": 2,
        "archived": 3,
    }


def test_id_and_liveness_derived_from_path(tmp_path: Path) -> None:
    """Rule id comes from filename stem and liveness comes from containing folder."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    rule_store = RuleStore(r_dir, a_dir)
    rule = Rule(
        id="original-slug",
        statement="Keep frontmatter minimal.",
        why="Avoid redundant metadata.",
        created_at="2026-12-23",
    )
    written = rule_store.write_rule(rule)
    raw_text = written.read_text(encoding="utf-8")
    frontmatter = raw_text.split("---", 2)[1]
    assert "\nid:" not in frontmatter
    assert "\nstatus:" not in frontmatter
    assert not frontmatter.lstrip().startswith(("id:", "status:"))

    renamed = r_dir / "renamed-slug.md"
    written.rename(renamed)
    loaded = rule_store.get_rule("renamed-slug")
    assert loaded is not None
    assert loaded.id == "renamed-slug"
    assert loaded.archived is False

    a_dir.mkdir(parents=True, exist_ok=True)
    moved = a_dir / "renamed-slug.md"
    renamed.rename(moved)
    assert rule_store.get_rule("renamed-slug", include_archived=False) is None
    archived = rule_store.get_rule("renamed-slug", include_archived=True)
    assert archived is not None
    assert archived.id == "renamed-slug"
    assert archived.archived is True
    assert rule_store.list_rules(archived=False) == []
    assert [r.id for r in rule_store.list_rules(archived=True)] == ["renamed-slug"]


def test_frontmatter_parsing_and_preservation(tmp_path: Path) -> None:
    """Frontmatter parses mementic version, kind, dates, scope, check, and archive fields."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    rule_store = RuleStore(r_dir, a_dir)

    check_spec = {
        "forbid": r"from rich\.(panel|table|console) import",
        "exclude": ["mementic/console.py"],
    }
    rule = Rule(
        id="no-bare-rich",
        kind="rule",
        statement="Use mementic.console helpers.",
        why="Consistent styling and fast startup.",
        created_at="2026-12-23",
        scope=["mementic/cli/"],
        check=check_spec,
    )
    path = rule_store.write_rule(rule)
    raw = path.read_text(encoding="utf-8")
    fm_lines = [line for line in raw.split("---", 2)[1].splitlines() if line.strip()]
    assert fm_lines[0] == f'mementic: "{RULE_FORMAT_VERSION}"'
    assert 'created_at: "2026-12-23"' in fm_lines

    reloaded = rule_store.get_rule("no-bare-rich")
    assert reloaded is not None
    assert reloaded.check == check_spec
    assert reloaded.created_at == "2026-12-23"

    # Hand-edited file with unquoted YAML float version, unquoted date, omitted kind.
    hand_edited = r_dir / "hand-edited.md"
    hand_edited.write_text(
        "---\nmementic: 0.1\ncreated_at: 2026-12-23\n---\nHand-edited rule statement.\n",
        encoding="utf-8",
    )
    parsed = rule_store.get_rule("hand-edited")
    assert parsed is not None
    assert parsed.kind == "rule"
    assert parsed.created_at == "2026-12-23"

    # Hand-edited file omitting mementic version and using full unquoted ISO timestamp.
    omitted_ver = r_dir / "omitted-version.md"
    omitted_ver.write_text(
        "---\nkind: rejected\ncreated_at: 2026-12-23T10:30:00Z\n---\nReject silent fallbacks.\n",
        encoding="utf-8",
    )
    parsed_omitted = rule_store.get_rule("omitted-version")
    assert parsed_omitted is not None
    assert parsed_omitted.kind == "rejected"
    assert parsed_omitted.created_at == "2026-12-23T10:30:00Z"

    # Archive preserves check and writes quoted deprecated_at + optional deprecated_reason.
    archived_path = rule_store.archive_rule(
        "no-bare-rich",
        deprecated_at="2026-12-24",
        reason="Superseded by style linter",
    )
    archived_raw = archived_path.read_text(encoding="utf-8")
    archived_fm = [line for line in archived_raw.split("---", 2)[1].splitlines() if line.strip()]
    assert archived_fm[0] == f'mementic: "{RULE_FORMAT_VERSION}"'
    assert 'deprecated_at: "2026-12-24"' in archived_fm
    archived_rule = rule_store.get_rule("no-bare-rich")
    assert archived_rule is not None
    assert archived_rule.archived is True
    assert archived_rule.check == check_spec
    assert archived_rule.deprecated_at == "2026-12-24"
    assert archived_rule.deprecated_reason == "Superseded by style linter"


@pytest.mark.parametrize(
    ("filename", "content", "expected_fragment"),
    [
        (
            "bad-yaml.md",
            "---\nkind: [unclosed\n---\nStatement.\n",
            "bad-yaml.md",
        ),
        (
            "missing-frontmatter.md",
            "Just markdown without frontmatter.\n",
            "missing-frontmatter.md",
        ),
        (
            "future-version.md",
            '---\nmementic: "0.2"\nkind: rule\ncreated_at: "2026-12-23"\n---\nStatement.\n',
            "upgrade",
        ),
        (
            "bad-kind.md",
            '---\nmementic: "0.1"\nkind: decision\ncreated_at: "2026-12-23"\n---\nStatement.\n',
            "bad-kind.md",
        ),
        (
            "bad-scope.md",
            '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\nscope: mementic/cli/\n---\nStatement.\n',
            "bad-scope.md",
        ),
        (
            "empty-body.md",
            '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\n---\n\n   \n',
            "empty-body.md",
        ),
    ],
)
def test_malformed_rule_file_fails_with_path(
    tmp_path: Path,
    filename: str,
    content: str,
    expected_fragment: str,
) -> None:
    """Malformed rule files raise RuleFormatError naming the offending file path."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    bad_file = r_dir / filename
    bad_file.write_text(content, encoding="utf-8")

    rule_store = RuleStore(r_dir, a_dir)
    with pytest.raises(RuleFormatError) as exc_info:
        rule_store.list_rules()
    message = str(exc_info.value)
    assert str(bad_file) in message
    assert expected_fragment.lower() in message.lower()


def test_body_sections_roundtrip_and_lenient_read(tmp_path: Path) -> None:
    """Body parses statement, Why, Instead (ignoring fenced code blocks) and archives verbatim."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    rule_store = RuleStore(r_dir, a_dir)

    statement_with_fence = (
        "Reject bare heading parsing.\n\n"
        "```markdown\n"
        "## Why\n"
        "This heading is inside a fenced code block.\n"
        "```\n"
    ).strip()
    rule = Rule(
        id="fenced-headings",
        kind="rejected",
        statement=statement_with_fence,
        why="Naive line splits break on Markdown examples.",
        instead="Track fenced code block delimiters while scanning lines.",
        created_at="2026-12-23",
    )
    rule_store.write_rule(rule)
    reloaded = rule_store.get_rule("fenced-headings")
    assert reloaded is not None
    assert reloaded.statement == statement_with_fence
    assert reloaded.why == "Naive line splits break on Markdown examples."
    assert reloaded.instead == "Track fenced code block delimiters while scanning lines."

    # Lenient read when hand-edited file omits ## Why.
    lenient_path = r_dir / "no-why.md"
    verbatim_body = (
        "Always quote timestamps.  \n"
        "\n"
        "Second paragraph with extra spacing.\n"
        "\n"
        "~~~yaml\n"
        "## Instead\n"
        "not a real section\n"
        "~~~\n"
    )
    lenient_path.write_text(
        '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\n---\n' + verbatim_body,
        encoding="utf-8",
    )
    lenient_rule = rule_store.get_rule("no-why")
    assert lenient_rule is not None
    assert lenient_rule.why == ""
    assert lenient_rule.instead == ""
    assert "not a real section" in lenient_rule.statement

    # Archiving preserves the raw Markdown body verbatim while updating only frontmatter.
    archived_path = rule_store.archive_rule("no-why", deprecated_at="2026-12-24")
    archived_text = archived_path.read_text(encoding="utf-8")
    _, _, archived_body = archived_text.split("---\n", 2)
    assert archived_body == verbatim_body


def test_scope_normalization_and_path_overlap(tmp_path: Path) -> None:
    """Hand-edited scope paths normalize on read and support anchored path-overlap matching."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    rule_store = RuleStore(r_dir, a_dir)

    (r_dir / "cli-dir-rule.md").write_text(
        "---\n"
        'mementic: "0.1"\n'
        "kind: rule\n"
        'created_at: "2026-12-20"\n'
        "scope:\n"
        "  - ./mementic/cli/\n"
        "  - mementic\\cli\\add.py\n"
        "  - .\n"
        "---\n"
        "Use console helpers in CLI modules.\n",
        encoding="utf-8",
    )
    (r_dir / "global-rule.md").write_text(
        '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-21"\n---\nGlobal rule.\n',
        encoding="utf-8",
    )

    cli_rule = rule_store.get_rule("cli-dir-rule")
    assert cli_rule is not None
    assert cli_rule.scope == ["mementic/cli/", "mementic/cli/add.py"]

    assert [r.id for r in rule_store.get_rules_for_path("mementic/cli/browse.py")] == [
        "cli-dir-rule"
    ]
    assert rule_store.get_rules_for_path("mementic/cli_extra.py") == []
    assert [r.id for r in rule_store.get_rules_for_path("mementic/cl", prefix=True)] == [
        "cli-dir-rule"
    ]
    assert [r.id for r in rule_store.get_pathless_rules()] == ["global-rule"]

    matched, unmatched = rule_store.get_rules_for_paths(
        ["mementic/cli/browse.py", "README.md", "mementic/cli/add.py"]
    )
    assert [(r.id, paths) for r, paths in matched] == [
        ("cli-dir-rule", ["mementic/cli/browse.py", "mementic/cli/add.py"])
    ]
    assert unmatched == ["README.md"]


def test_read_commands_never_mutate_or_create_cache(tmp_path: Path) -> None:
    """Read operations on RuleStore never mutate .mementic/ or create directories/caches."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    empty_store = RuleStore(r_dir, a_dir)
    assert empty_store.list_rules() == []
    assert empty_store.list_rules(archived=True) == []
    assert empty_store.get_rule("missing") is None
    assert empty_store.has_archived_slug("missing") is False
    assert empty_store.get_rules_for_path("mementic/store.py") == []
    assert empty_store.get_rules_for_paths(["mementic/store.py"]) == ([], ["mementic/store.py"])
    assert empty_store.get_pathless_rules() == []
    assert empty_store.stats() == {"rules": 0, "rejected": 0, "scoped_paths": 0, "archived": 0}
    assert not (tmp_path / ".mementic").exists()

    # Populate one rule, snapshot directory contents + mtimes, then run all read methods.
    empty_store.write_rule(
        Rule(
            id="keep-pure",
            statement="Reads must stay side-effect free.",
            why="Safe in read-only worktrees and CI.",
            created_at="2026-12-23",
            scope=["mementic/store.py"],
        )
    )
    mementic_root = tmp_path / ".mementic"
    before = {
        p.relative_to(mementic_root).as_posix(): p.stat().st_mtime_ns
        for p in sorted(mementic_root.rglob("*"))
    }
    with RuleStore(r_dir, a_dir) as reader:
        assert len(reader.list_rules()) == 1
        assert reader.get_rule("keep-pure") is not None
        assert reader.has_archived_slug("keep-pure") is False
        assert len(reader.get_rules_for_path("mementic/store.py")) == 1
        assert len(reader.get_rules_for_paths(["mementic/store.py"])[0]) == 1
        assert reader.get_pathless_rules() == []
        assert reader.stats()["rules"] == 1

    after = {
        p.relative_to(mementic_root).as_posix(): p.stat().st_mtime_ns
        for p in sorted(mementic_root.rglob("*"))
    }
    assert after == before


def test_archive_rule_validates_frontmatter_and_normalizes_null_kind(tmp_path: Path) -> None:
    """archive_rule normalizes null kind and rejects malformed frontmatter before mutating disk."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    rule_store = RuleStore(r_dir, a_dir)

    null_kind_path = r_dir / "null-kind.md"
    null_kind_path.write_text(
        '---\nmementic: "0.1"\nkind:\ncreated_at: "2026-12-23"\n---\n'
        "```inline``` code does not open a fence.\n\n"
        "## Why\nBecause inline backticks close on the same line.\n",
        encoding="utf-8",
    )
    loaded = rule_store.get_rule("null-kind")
    assert loaded is not None
    assert loaded.kind == "rule"
    assert loaded.why == "Because inline backticks close on the same line."

    archived_path = rule_store.archive_rule("null-kind", deprecated_at="2026-12-24")
    assert "kind: rule\n" in archived_path.read_text(encoding="utf-8")
    reloaded = rule_store.get_rule("null-kind")
    assert reloaded is not None
    assert reloaded.kind == "rule"
    assert reloaded.archived is True


@pytest.mark.parametrize(
    ("slug", "raw_bytes"),
    [
        (
            "bad-kind",
            b'---\nmementic: "0.1"\nkind: decision\ncreated_at: "2026-12-23"\n---\nBody.\n',
        ),
        (
            "bad-scope",
            b'---\nmementic: "0.1"\nkind: rule\nscope: mementic/cli/\n---\nBody.\n',
        ),
        (
            "bad-check",
            b'---\nmementic: "0.1"\nkind: rule\ncheck: not-a-mapping\n---\nBody.\n',
        ),
        (
            "bad-utf8",
            b"\xff\xfeinvalid-utf8",
        ),
    ],
)
def test_archive_rule_rejects_malformed_file_without_mutating_disk(
    tmp_path: Path,
    slug: str,
    raw_bytes: bytes,
) -> None:
    """archive_rule raises RuleFormatError and leaves active file & archive dir untouched."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    active_path = r_dir / f"{slug}.md"
    active_path.write_bytes(raw_bytes)

    rule_store = RuleStore(r_dir, a_dir)
    with pytest.raises(RuleFormatError) as read_exc:
        rule_store.get_rule(slug)
    assert str(active_path) in str(read_exc.value)
    with pytest.raises(RuleFormatError) as exc_info:
        rule_store.archive_rule(slug, deprecated_at="2026-12-24")
    assert str(active_path) in str(exc_info.value)
    assert active_path.read_bytes() == raw_bytes
    assert not a_dir.exists()


def test_benchmark_script_runs_and_reports_timings() -> None:
    """scripts/bench_rules_store.py measures 40/200/500 rules and documents the >50ms cutoff."""
    script_path = Path(__file__).resolve().parent.parent / "scripts" / "bench_rules_store.py"
    result = subprocess.run(
        [sys.executable, str(script_path), "--iterations", "1"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    stdout = result.stdout
    for count in (40, 200, 500):
        assert re.search(
            rf"^\s*{count}\s+\d+\.\d+\s+\d+\.\d+\s+\d+\.\d+\s+\d+$",
            stdout,
            re.MULTILINE,
        ), f"Missing timing row for {count} rules in:\n{stdout}"
    assert "50ms" in stdout or "50.0ms" in stdout
    assert "200 rules" in stdout
