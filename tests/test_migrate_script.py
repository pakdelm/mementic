"""Tests for the standalone legacy graph.db migration script."""

from __future__ import annotations

import importlib.util
import sqlite3
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from types import ModuleType

import pytest

from mementic.store import RuleStore

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATE_SCRIPT = REPO_ROOT / "scripts" / "migrate_graph_db.py"

LEGACY_V5_DDL = """
CREATE TABLE decisions (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    rationale  TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE constraints (
    id          TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    enforced_by TEXT DEFAULT '' REFERENCES decisions(id),
    created_at  TEXT NOT NULL
);

CREATE TABLE entry_paths (
    entry_type TEXT NOT NULL CHECK (entry_type IN ('decision','constraint')),
    entry_id   TEXT NOT NULL,
    path       TEXT NOT NULL,
    PRIMARY KEY (entry_type, entry_id, path)
);

CREATE TABLE deprecations (
    entry_type  TEXT NOT NULL CHECK (entry_type IN ('decision','constraint')),
    entry_id    TEXT NOT NULL,
    replaced_by TEXT,
    reason      TEXT DEFAULT '',
    at          TEXT NOT NULL,
    PRIMARY KEY (entry_type, entry_id, at)
);
"""


@pytest.fixture
def migrate_mod() -> Generator[ModuleType, None, None]:
    """Load scripts/migrate_graph_db.py lazily and restore sys.modules on teardown."""
    module_name = "migrate_graph_db_script"
    previous = sys.modules.get(module_name)
    spec = importlib.util.spec_from_file_location(module_name, MIGRATE_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous


def _build_legacy_graph_db(db_path: Path) -> None:
    """Create a schema-v5 SQLite graph.db fixture without importing mementic.schema."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(LEGACY_V5_DDL)
        conn.execute("PRAGMA user_version = 5")

        conn.executemany(
            "INSERT INTO decisions (id, title, rationale, created_at) VALUES (?, ?, ?, ?)",
            [
                (
                    "use-console-helpers",
                    "Use mementic.console helpers for all CLI output",
                    "Keeps styling consistent and isolates Rich imports.",
                    "2026-10-01T10:00:00+00:00",
                ),
                (
                    "legacy-sqlite-store",
                    "Store architectural memory in .mementic/graph.db",
                    "Single-file SQLite database for local queries.",
                    "2026-08-01T08:00:00+00:00",
                ),
                (
                    "revived-decision",
                    "Keep CLI commands lazy-loaded",
                    "Fast startup for --help and --version.",
                    "2026-11-15T12:00:00+00:00",
                ),
                (
                    "triple-clash",
                    "Primary decision for triple collision test",
                    "Ensures numeric fallback disambiguation works.",
                    "2026-11-16T12:00:00+00:00",
                ),
                (
                    "triple-clash-constraint",
                    "Pre-existing decision already occupying the -constraint suffix",
                    "Forces colliding constraint to take -constraint-2.",
                    "2026-11-16T12:01:00+00:00",
                ),
            ],
        )

        conn.executemany(
            "INSERT INTO constraints (id, description, enforced_by, created_at) "
            "VALUES (?, ?, ?, ?)",
            [
                (
                    "no-bare-rich-imports",
                    "Never import rich.panel or rich.table directly in CLI modules.",
                    "use-console-helpers",
                    "2026-10-02T10:00:00+00:00",
                ),
                (
                    "standalone-no-eval",
                    "Never call eval() on user input.",
                    None,
                    "2026-10-03T10:00:00+00:00",
                ),
                (
                    "use-console-helpers",
                    "All panels must go through mementic.console.panel().",
                    "use-console-helpers",
                    "2026-10-04T10:00:00+00:00",
                ),
                (
                    "triple-clash",
                    "Constraint colliding with both base and -constraint slugs.",
                    "triple-clash",
                    "2026-11-17T12:00:00+00:00",
                ),
                (
                    "wal-mode-required",
                    "Enable WAL journal mode on file-backed SQLite stores.",
                    "legacy-sqlite-store",
                    "2026-08-02T08:00:00+00:00",
                ),
            ],
        )

        conn.executemany(
            "INSERT INTO entry_paths (entry_type, entry_id, path) VALUES (?, ?, ?)",
            [
                ("decision", "use-console-helpers", "./mementic/cli/"),
                ("decision", "use-console-helpers", "mementic/console.py"),
                ("constraint", "no-bare-rich-imports", "mementic\\cli\\"),
                ("constraint", "wal-mode-required", "mementic/store.py"),
            ],
        )

        # Deprecations: legacy-sqlite-store and wal-mode-required postdate created_at;
        # revived-decision has an older tombstone predating its new created_at.
        conn.executemany(
            "INSERT INTO deprecations (entry_type, entry_id, replaced_by, reason, at) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (
                    "decision",
                    "legacy-sqlite-store",
                    None,
                    "Replaced by Git-tracked Markdown rules.",
                    "2026-12-20T09:00:00+00:00",
                ),
                (
                    "decision",
                    "revived-decision",
                    None,
                    "Temporarily retired before re-adding.",
                    "2026-09-01T09:00:00+00:00",
                ),
                (
                    "constraint",
                    "wal-mode-required",
                    None,
                    "SQLite store removed.",
                    "2026-12-20T09:05:00+00:00",
                ),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def test_migrate_graph_db_converts_active_and_archived(
    tmp_path: Path,
    migrate_mod: ModuleType,
) -> None:
    """migrate_graph_db converts decisions and constraints into active/archived Markdown rules."""
    db_path = tmp_path / "graph.db"
    out_dir = tmp_path / ".mementic"
    _build_legacy_graph_db(db_path)

    stats = migrate_mod.migrate_graph_db(db_path, out_dir)
    assert stats.active_rules == 8
    assert stats.archived_rules == 2
    assert stats.decisions_migrated == 5
    assert stats.constraints_migrated == 5
    assert stats.slug_collisions == 2

    store = RuleStore(out_dir / "rules", out_dir / "archive")
    active = {rule.id: rule for rule in store.list_rules(archived=False)}
    archived = {rule.id: rule for rule in store.list_rules(archived=True)}

    assert set(active) == {
        "use-console-helpers",
        "revived-decision",
        "triple-clash",
        "triple-clash-constraint",
        "no-bare-rich-imports",
        "standalone-no-eval",
        "use-console-helpers-constraint",
        "triple-clash-constraint-2",
    }
    assert set(archived) == {"legacy-sqlite-store", "wal-mode-required"}

    decision_rule = active["use-console-helpers"]
    assert decision_rule.kind == "rule"
    assert decision_rule.statement == "Use mementic.console helpers for all CLI output"
    assert decision_rule.why == "Keeps styling consistent and isolates Rich imports."
    assert decision_rule.scope == ["mementic/cli/", "mementic/console.py"]
    assert decision_rule.created_at == "2026-10-01"
    assert decision_rule.archived is False

    # Linked constraint inherits ## Why from its enforced_by decision.
    linked_constraint = active["no-bare-rich-imports"]
    assert linked_constraint.statement == (
        "Never import rich.panel or rich.table directly in CLI modules."
    )
    assert linked_constraint.why == "Keeps styling consistent and isolates Rich imports."
    assert linked_constraint.scope == ["mementic/cli/"]

    # Standalone constraint omits ## Why cleanly.
    standalone = active["standalone-no-eval"]
    assert standalone.why == ""
    standalone_raw = (out_dir / "rules" / "standalone-no-eval.md").read_text(encoding="utf-8")
    assert "## Why" not in standalone_raw

    # Colliding constraint slugs disambiguate with -constraint and numeric -2 fallback.
    colliding = active["use-console-helpers-constraint"]
    assert colliding.statement == "All panels must go through mementic.console.panel()."
    assert colliding.why == "Keeps styling consistent and isolates Rich imports."

    triple = active["triple-clash-constraint-2"]
    assert triple.statement == "Constraint colliding with both base and -constraint slugs."
    assert triple.why == "Ensures numeric fallback disambiguation works."

    # Deprecated decision & constraint land in archive/ with metadata.
    archived_decision = archived["legacy-sqlite-store"]
    assert archived_decision.archived is True
    assert archived_decision.deprecated_at == "2026-12-20"
    assert archived_decision.deprecated_reason == "Replaced by Git-tracked Markdown rules."

    archived_constraint = archived["wal-mode-required"]
    assert archived_constraint.archived is True
    assert archived_constraint.deprecated_at == "2026-12-20"
    assert archived_constraint.deprecated_reason == "SQLite store removed."
    assert archived_constraint.why == "Single-file SQLite database for local queries."
    assert archived_constraint.scope == ["mementic/store.py"]

    stats_overwrite = migrate_mod.migrate_graph_db(db_path, out_dir, overwrite=True)
    assert stats_overwrite == stats


def test_migrate_graph_db_overwrite_false_is_atomic(
    tmp_path: Path,
    migrate_mod: ModuleType,
) -> None:
    """When a later target file pre-exists and overwrite=False, no files are written."""
    db_path = tmp_path / "graph.db"
    out_dir = tmp_path / ".mementic"
    _build_legacy_graph_db(db_path)

    # Pre-create only a late constraint file so earlier decisions would have been written
    # if preflight checking were missing.
    existing = out_dir / "archive" / "wal-mode-required.md"
    existing.parent.mkdir(parents=True, exist_ok=True)
    sentinel = "existing-content\n"
    existing.write_text(sentinel, encoding="utf-8")

    with pytest.raises(ValueError, match="already exists"):
        migrate_mod.migrate_graph_db(db_path, out_dir, overwrite=False)

    assert existing.read_text(encoding="utf-8") == sentinel
    assert not (out_dir / "rules").exists()
    assert list((out_dir / "archive").iterdir()) == [existing]


def test_migrate_graph_db_rejects_unrelated_sqlite_db(
    tmp_path: Path,
    migrate_mod: ModuleType,
) -> None:
    """Passing a SQLite file without decisions/constraints tables fails loudly."""
    db_path = tmp_path / "other.db"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(ValueError, match="decisions"):
        migrate_mod.migrate_graph_db(db_path, tmp_path / ".mementic")


def test_migrate_graph_db_cli_runs_standalone(tmp_path: Path) -> None:
    """scripts/migrate_graph_db.py runs via CLI and prints a migration summary."""
    db_path = tmp_path / "graph.db"
    out_dir = tmp_path / ".mementic"
    _build_legacy_graph_db(db_path)

    result = subprocess.run(
        [sys.executable, str(MIGRATE_SCRIPT), "--db", str(db_path), "--out-dir", str(out_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "8 active" in result.stdout
    assert "2 archived" in result.stdout


def test_migrate_graph_db_preflights_empty_statement_before_writing(
    tmp_path: Path,
    migrate_mod: ModuleType,
) -> None:
    """An invalid empty statement on a later row fails preflight without partial writes."""
    db_path = tmp_path / "invalid.db"
    out_dir = tmp_path / ".mementic"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(LEGACY_V5_DDL)
        conn.executemany(
            "INSERT INTO decisions (id, title, rationale, created_at) VALUES (?, ?, ?, ?)",
            [
                ("valid-first", "Valid rule statement", "Good reason", "2026-10-01T10:00:00+00:00"),
                ("blank-second", "   ", "Empty statement", "2026-10-02T10:00:00+00:00"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(ValueError, match="statement cannot be empty"):
        migrate_mod.migrate_graph_db(db_path, out_dir)

    assert not out_dir.exists()
