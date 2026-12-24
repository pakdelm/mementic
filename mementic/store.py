"""Relational storage layer for mementic (schema v5).

A thin data-access module over raw ``sqlite3``. No ORM, no in-memory graph:
every read is a SQL query and every write is an INSERT/REPLACE on flat
tables. Liveness is *derived* — an entry is dead iff a ``deprecations`` row
for it exists with ``at`` newer than the entry's ``created_at`` (the
timestamp correlation distinguishes incarnations when a deprecated slug is
re-added). No status column exists anywhere.

Schema note: ``constraints.enforced_by`` carries ``DEFAULT ''``,
but SQLite FK semantics treat '' as a real value that must match a parent
row. Standalone constraints are therefore stored with ``enforced_by = NULL``
(mapped transparently to ``""`` at read time); non-empty references remain
FK-enforced, so dangling IDs raise :class:`sqlite3.IntegrityError`.
"""

from __future__ import annotations

import datetime
import json
import os
import posixpath
import re
import sqlite3
import tempfile
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Any
from urllib.parse import quote

from mementic.models import RULE_FORMAT_VERSION, Constraint, Decision, Rule, RuleKind
from mementic.schema import (
    DEFAULT_AUDIT_LIMIT,
    LIVE_WHERE,
    SCHEMA_DDL,
    SCHEMA_VERSION,
    SET_USER_VERSION_SQL,
    successor_timestamp,
    utc_now,
)

_MAX_STAMP_RETRIES = 10
_IN_CHUNK_SIZE = 500
DEFAULT_REF_KINDS: tuple[str, ...] = ("decision", "constraint")
_VALID_REF_KINDS: frozenset[str] = frozenset(DEFAULT_REF_KINDS)
_VALID_RULE_KINDS: frozenset[str] = frozenset({"rule", "rejected"})
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_WHY_HEADING_RE = re.compile(r"^##\s+Why\s*$", re.IGNORECASE)
_INSTEAD_HEADING_RE = re.compile(r"^##\s+Instead\s*$", re.IGNORECASE)
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _insert_deprecation(conn: sqlite3.Connection, row: tuple) -> str:
    """Insert one tombstone row, bumping the stamp on clock-tick collisions.

    The ``deprecations`` primary key includes ``at``, so two lifecycle
    events for the same entry within one OS clock tick (coarse clocks,
    notably pre-3.13 Windows) collide. On collision the stamp advances by
    one microsecond and the insert retries — bounded, then loud.

    Args:
        conn: Open sqlite3 connection (inside an active transaction).
        row: ``(entry_type, entry_id, replaced_by, reason, at)``.

    Returns:
        The stamp that was actually inserted.

    Raises:
        RuntimeError: If no unique stamp could be inserted within the
            retry bound.
    """
    for _ in range(_MAX_STAMP_RETRIES):
        try:
            conn.execute(
                "INSERT INTO deprecations (entry_type, entry_id, "
                "replaced_by, reason, at) VALUES (?, ?, ?, ?, ?)",
                row,
            )
            return str(row[4])
        except sqlite3.IntegrityError:
            row = row[:4] + (successor_timestamp(str(row[4])),)
    raise RuntimeError(
        f"could not insert a unique deprecation stamp for {row[1]!r} "
        f"after {_MAX_STAMP_RETRIES} attempts"
    )


def _chunks(items: Sequence[str], size: int) -> Iterator[Sequence[str]]:
    """Yield consecutive slices of ``items`` of at most ``size`` elements."""
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _is_relative_path(path: str) -> bool:
    """Return True when ``path`` is a non-empty relative path without a drive prefix."""
    if not path or path.startswith(("/", "\\")):
        return False
    return not (len(path) >= 2 and path[1] == ":")


def _ancestor_directories(path: str) -> list[str]:
    """Return shallowest-first ancestor directories for a relative POSIX ``path``.

    Absolute and drive-prefixed paths yield no ancestors so callers only match
    their exact stored path.
    """
    if not _is_relative_path(path):
        return []
    return [
        parent.as_posix()
        for parent in reversed(PurePosixPath(path).parents)
        if parent != PurePosixPath(".")
    ]


def _binding_candidates(path: str) -> list[str]:
    """Return every stored binding key that matches ``path``."""
    candidates = [path]
    for ancestor in _ancestor_directories(path):
        candidates.append(ancestor)
        candidates.append(f"{ancestor}/")
    return candidates


@dataclass(frozen=True, kw_only=True)
class _PathBindingIndex:
    """Reverse index from candidate stored bindings to caller query paths.

    Precomputes every stored path that can bind each query path (exact file
    plus ancestor directories with or without a trailing slash) and preserves
    caller input order when grouping SQLite hits back to query paths.
    """

    query_paths: tuple[str, ...]
    _queries_by_binding: dict[str, set[str]]
    _input_order: dict[str, int]

    @classmethod
    def from_paths(cls, paths: Sequence[str]) -> _PathBindingIndex:
        """Build an index from caller query paths, deduplicated in input order."""
        unique_paths = tuple(dict.fromkeys(paths))
        queries_by_binding: dict[str, set[str]] = {}
        for query_path in unique_paths:
            for binding in _binding_candidates(query_path):
                queries_by_binding.setdefault(binding, set()).add(query_path)
        input_order = {path: index for index, path in enumerate(unique_paths)}
        return cls(
            query_paths=unique_paths,
            _queries_by_binding=queries_by_binding,
            _input_order=input_order,
        )

    @property
    def candidate_bindings(self) -> list[str]:
        """Return every distinct stored binding path to query against SQLite."""
        return list(self._queries_by_binding)

    def group_matches(
        self,
        binding_rows: Sequence[tuple[str, str]],
    ) -> dict[str, list[str]]:
        """Group ``(entry_id, stored_binding)`` hits into ordered query paths."""
        matched: dict[str, set[str]] = {}
        for entry_id, stored_binding in binding_rows:
            matched.setdefault(entry_id, set()).update(self._queries_by_binding[stored_binding])
        return {
            entry_id: sorted(paths, key=self._input_order.__getitem__)
            for entry_id, paths in matched.items()
        }


class MementicStore:
    """SQLite-backed memory store for decisions and constraints.

    Opens (creating if necessary) the database at ``db_path``, applies the
    schema-v5 DDL to fresh databases, and refuses databases from older
    schema versions — those predate the relational store; start fresh with
    ``mementic init`` or recover data from a pre-upgrade backup.

    With ``read_only=True`` the store opens the file through a SQLite
    ``mode=ro`` URI: it never creates directories or database files and any
    write attempt fails at the driver level, so read-only tooling
    structurally cannot mutate a database.
    """

    def __init__(self, db_path: str | Path, *, read_only: bool = False) -> None:
        self._db_path = Path(db_path)
        self._read_only = read_only
        self._in_transaction = False
        self._conn: sqlite3.Connection | None = None
        try:
            self._conn = self._connect()
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._ensure_schema()
        except BaseException:
            self.close()
            raise

    def _connect(self) -> sqlite3.Connection:
        """Open the connection selected by the configured path and access mode.

        In-memory databases are read-write only. File-backed read-only
        stores open through a ``mode=ro`` URI so SQLite itself refuses
        writes and never creates directories or database files.

        Returns:
            An unconfigured connection; the caller sets row access and
            pragmas.

        Raises:
            ValueError: If ``read_only=True`` is combined with ``:memory:``.
        """
        if str(self._db_path) == ":memory:":
            if self._read_only:
                raise ValueError("read_only=True requires a file-backed database")
            return sqlite3.connect(":memory:")
        if self._read_only:
            uri = "file:" + quote(self._db_path.resolve().as_posix(), safe="/:") + "?mode=ro"
            return sqlite3.connect(uri, uri=True)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self._db_path))

    def _configure_journal(self) -> None:
        """Use WAL so writes work on shared VM filesystems such as virtiofs.

        SQLite's rollback-journal modes fail with "attempt to write a
        readonly database" on an sbx virtiofs workspace, while WAL writes
        through the shared-memory file. Read-only stores keep whatever mode
        the writer left on the database.

        Raises:
            RuntimeError: If a file-backed read-write database cannot switch
                to WAL, which would make writes fail on mounted workspaces.
        """
        if self._read_only or str(self._db_path) == ":memory:":
            return
        conn = self._conn_or_raise()
        mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError(
                f"cannot enable WAL journal mode (got {mode!r}); "
                "the graph filesystem must support SQLite WAL"
            )

    def close(self) -> None:
        """Close the SQLite connection. Safe to call multiple times."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> MementicStore:
        """Return this store for use as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection when the ``with`` block exits."""
        self.close()

    def _conn_or_raise(self) -> sqlite3.Connection:
        """Return the open connection, or raise if the store is closed."""
        if self._conn is None:
            raise RuntimeError("store connection is closed")
        return self._conn

    @contextmanager
    def _write_scope(self) -> Iterator[None]:
        """Bound one write with a commit-or-rollback boundary.

        Outside an explicit transaction, the sqlite3 connection is used as
        a context manager: it commits when the block exits cleanly and
        rolls back when it raises. Inside :meth:`transaction`, this scope
        is a no-op so the outer transaction owns the final commit.
        """
        if self._in_transaction:
            yield
            return
        with self._conn_or_raise():
            yield

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group multiple writes into one atomic transaction.

        Nested calls join the outer transaction. Any exception rolls back
        every write performed since the outer transaction began.
        """
        conn = self._conn_or_raise()
        if self._in_transaction:
            yield
            return
        self._in_transaction = True
        try:
            conn.execute("BEGIN")
            yield
        except BaseException:
            conn.rollback()
            raise
        else:
            conn.commit()
        finally:
            self._in_transaction = False

    def _ensure_schema(self) -> None:
        """Create the schema on fresh databases; reject foreign versions."""
        conn = self._conn_or_raise()
        version: int = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            self._configure_journal()
            return
        if self._read_only:
            raise RuntimeError(
                f"Read-only open refused: database schema is v{version} but this "
                f"build requires v{SCHEMA_VERSION} (or the file is not an "
                f"initialized mementic database). Open it read-write to migrate."
            )
        if version == 0:
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if tables & {"decisions", "constraints"}:
                raise RuntimeError(
                    "Database has pre-versioning tables but user_version=0; cannot open it safely."
                )
            self._configure_journal()
            conn.executescript(f"BEGIN;\n{SCHEMA_DDL}\n{SET_USER_VERSION_SQL};\nCOMMIT;")
            return
        raise RuntimeError(
            f"Database schema is v{version} but this build requires "
            f"v{SCHEMA_VERSION}. Old-schema databases are not auto-upgraded: "
            f"start fresh with 'mementic init' (or move the file aside and "
            f"init), or recover its data with the matching historical build."
        )

    def add_decision(
        self,
        *,
        entry_id: str,
        title: str,
        rationale: str,
        created_at: str,
        paths: list[str] | tuple[str, ...] = (),
    ) -> str:
        """Insert or update a decision and its paths.

        Overwrites are applied with an UPSERT (UPDATE-in-place), never
        DELETE+INSERT, so constraints whose ``enforced_by`` references this
        ID survive a re-add.

        Args:
            entry_id: Slug ID of the decision.
            title: Short title.
            rationale: Justification text.
            created_at: ISO 8601 creation timestamp. Must postdate any
                deprecations rows for prior incarnations of this ID so the
                new incarnation derives as live.
            paths: Affected file paths (replaces any existing set).

        Returns:
            ``"add"`` when newly created, ``"modify"`` when overwriting.

        Raises:
            ValueError: If the ID already exists as a constraint.
        """
        conn = self._conn_or_raise()
        existing_type = self.get_entry_type(entry_id)
        if existing_type == "constraint":
            raise ValueError(
                f"ID '{entry_id}' already exists as a constraint, "
                f"refusing to overwrite as a decision"
            )
        action = "modify" if existing_type == "decision" else "add"
        with self._write_scope():
            conn.execute(
                "INSERT INTO decisions (id, title, rationale, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "title=excluded.title, rationale=excluded.rationale, "
                "created_at=excluded.created_at",
                (entry_id, title, rationale, created_at),
            )
            self._replace_paths("decision", entry_id, paths)
            self._log_audit(
                "decision",
                entry_id,
                action,
                {"title": title},
            )
        return action

    def add_constraint(
        self,
        *,
        entry_id: str,
        description: str,
        enforced_by: str = "",
        created_at: str,
        paths: list[str] | tuple[str, ...] = (),
    ) -> str:
        """Insert or update a constraint and its paths.

        Overwrites are applied with an UPSERT (UPDATE-in-place), never
        DELETE+INSERT, so existing entry_paths rows are replaced cleanly
        and FK parents stay untouched.

        Args:
            entry_id: Slug ID of the constraint.
            description: Rule text.
            enforced_by: Enforcing decision ID, or empty for standalone.
                Non-empty values must reference an existing decision.
            created_at: ISO 8601 creation timestamp. Must postdate any
                deprecations rows for prior incarnations of this ID.
            paths: Bound file paths (replaces any existing set).

        Returns:
            ``"add"`` when newly created, ``"modify"`` when overwriting.

        Raises:
            ValueError: If the ID already exists as a decision.
            sqlite3.IntegrityError: If ``enforced_by`` names no decision.
        """
        conn = self._conn_or_raise()
        existing_type = self.get_entry_type(entry_id)
        if existing_type == "decision":
            raise ValueError(
                f"ID '{entry_id}' already exists as a decision, "
                f"refusing to overwrite as a constraint"
            )
        action = "modify" if existing_type == "constraint" else "add"
        with self._write_scope():
            conn.execute(
                "INSERT INTO constraints "
                "(id, description, enforced_by, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "description=excluded.description, "
                "enforced_by=excluded.enforced_by, "
                "created_at=excluded.created_at",
                # '' bypasses nothing under SQLite FK rules; store standalone
                # constraints as NULL so only real references are enforced.
                (entry_id, description, enforced_by or None, created_at),
            )
            self._replace_paths("constraint", entry_id, paths)
            self._log_audit(
                "constraint",
                entry_id,
                action,
                {"description": description},
            )
        return action

    def _replace_paths(
        self,
        entry_type: str,
        entry_id: str,
        paths: list[str] | tuple[str, ...],
    ) -> None:
        """Replace the entry_paths rows for one entry inside an open transaction."""
        conn = self._conn_or_raise()
        conn.execute(
            "DELETE FROM entry_paths WHERE entry_type = ? AND entry_id = ?",
            (entry_type, entry_id),
        )
        for path in dict.fromkeys(paths):
            conn.execute(
                "INSERT OR IGNORE INTO entry_paths (entry_type, entry_id, path) VALUES (?, ?, ?)",
                (entry_type, entry_id, path),
            )

    def deprecate(
        self,
        entry_type: str,
        entry_id: str,
        reason: str = "",
        replaced_by: str | None = None,
        *,
        additional_successor: bool = False,
    ) -> dict[str, str]:
        """Record that a decision or constraint was superseded or retired.

        Writes one ``deprecations`` row (``replaced_by=NULL`` means retired
        without successor). The entry's rationale/description text is never
        mutated — liveness is derived from this table.

        Args:
            entry_type: ``"decision"`` or ``"constraint"``.
            entry_id: The entry to deprecate.
            reason: Optional human-readable reason.
            replaced_by: Optional successor entry ID.
            additional_successor: When the entry is already deprecated,
                record ``replaced_by`` as an extra successor (a split) rather
                than reporting ``already_deprecated``. Naming a successor
                already recorded for the current incarnation stays
                idempotent.

        Returns:
            Dict with keys ``status``, ``message``, and — when a tombstone
            row was written — ``at`` holding the tombstone's ISO 8601
            stamp. ``status`` is one of ``"deprecated"``,
            ``"successor_added"``, ``"already_deprecated"``, or
            ``"not_found"``. Callers adding a successor incarnation must
            derive its ``created_at`` from ``at`` via
            :func:`successor_timestamp` so the new incarnation
            structurally postdates the tombstone.

        Raises:
            ValueError: If ``entry_type`` is not ``"decision"`` or
                ``"constraint"``.
        """
        if entry_type not in {"decision", "constraint"}:
            raise ValueError(f"entry_type must be 'decision' or 'constraint', got {entry_type!r}")
        conn = self._conn_or_raise()
        label = "title" if entry_type == "decision" else "description"
        table = entry_type + "s"
        row = conn.execute(f"SELECT id, {label} FROM {table} WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            return {
                "status": "not_found",
                "message": f"{entry_type.title()} '{entry_id}' not found.",
            }
        noun = entry_type.title()
        status = "deprecated"
        message = f"Deprecated {noun.lower()} '{entry_id}'"
        if replaced_by:
            message += f" (superseded by '{replaced_by}')"
        if self.is_deprecated(entry_type, entry_id):
            already = {
                "status": "already_deprecated",
                "message": f"{noun} '{entry_id}' is already deprecated.",
            }
            if not additional_successor or not replaced_by:
                return already
            existing = conn.execute(
                f"SELECT 1 FROM {table} e"
                f" JOIN deprecations dp ON dp.entry_type = ? AND dp.entry_id = e.id"
                f" WHERE e.id = ? AND dp.at > e.created_at AND dp.replaced_by = ?",
                (entry_type, entry_id, replaced_by),
            ).fetchone()
            if existing is not None:
                return already
            status = "successor_added"
            message = f"Deprecated {noun.lower()} '{entry_id}' (also superseded by '{replaced_by}')"
        now = utc_now()
        with self._write_scope():
            inserted_at = _insert_deprecation(
                conn, (entry_type, entry_id, replaced_by, reason, now)
            )
            self._log_audit(
                entry_type,
                entry_id,
                "deprecate",
                {
                    "description": row[label],
                    "reason": reason,
                    "replaced_by": replaced_by or "",
                },
            )
        return {"status": status, "at": inserted_at, "message": message}

    def record_succession(
        self,
        entry_type: str,
        entry_id: str,
        replaced_by: str,
        reason: str = "",
    ) -> str:
        """Insert a tombstone row documenting replacement by a successor.

        Unlike :meth:`deprecate`, this always writes — it backs the
        replace-during-add path, where the prior tombstone predates the
        successor and must gain a ``replaced_by`` pointer. Callers must
        invoke this *before* adding the successor incarnation and derive
        the successor's ``created_at`` from the returned stamp via
        :func:`successor_timestamp`, so the new incarnation always
        postdates the tombstone structurally (never a wall-clock race).

        Returns:
            The tombstone's ISO 8601 stamp.

        Raises:
            ValueError: If ``entry_type`` is not ``"decision"`` or
                ``"constraint"``.
        """
        if entry_type not in {"decision", "constraint"}:
            raise ValueError(f"entry_type must be 'decision' or 'constraint', got {entry_type!r}")
        conn = self._conn_or_raise()
        now = utc_now()
        with self._write_scope():
            inserted_at = _insert_deprecation(
                conn, (entry_type, entry_id, replaced_by, reason, now)
            )
            details: dict = {
                "reason": reason,
                "replaced_by": replaced_by,
            }
            self._log_audit(entry_type, entry_id, "deprecate", details)
        return inserted_at

    def _log_audit(
        self,
        entity_type: str,
        entity_id: str,
        action: str,
        details: dict,
    ) -> None:
        """Append one audit_log row inside an open transaction."""
        conn = self._conn_or_raise()
        conn.execute(
            "INSERT INTO audit_log (entity_type, entity_id, action, details, "
            "source, timestamp) VALUES (?, ?, ?, ?, '', ?)",
            (entity_type, entity_id, action, json.dumps(details), utc_now()),
        )

    def get_entry_type(self, entry_id: str) -> str | None:
        """Return ``"decision"``, ``"constraint"``, or None for unknown IDs."""
        conn = self._conn_or_raise()
        if conn.execute("SELECT 1 FROM decisions WHERE id = ?", (entry_id,)).fetchone():
            return "decision"
        if conn.execute("SELECT 1 FROM constraints WHERE id = ?", (entry_id,)).fetchone():
            return "constraint"
        return None

    def get_decision(self, entry_id: str) -> Decision | None:
        """Return one decision by ID, or None."""
        conn = self._conn_or_raise()
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            return None
        return Decision(
            id=row["id"],
            title=row["title"],
            rationale=row["rationale"],
            created_at=row["created_at"],
            paths=self._paths_for("decision", entry_id),
        )

    def get_constraint(self, entry_id: str) -> Constraint | None:
        """Return one constraint by ID, or None."""
        conn = self._conn_or_raise()
        row = conn.execute("SELECT * FROM constraints WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            return None
        return Constraint(
            id=row["id"],
            description=row["description"],
            enforced_by=row["enforced_by"] or "",
            created_at=row["created_at"],
            paths=self._paths_for("constraint", entry_id),
        )

    def get_live_decisions(self) -> list[Decision]:
        """Return all decisions not superseded/retired (derived liveness)."""
        rows = self._query_entries("decisions", live_only=True)
        paths = self._paths_by_entry("decision")
        return [self._row_to_decision(r, paths) for r in rows]

    def get_all_decisions(self) -> list[Decision]:
        """Return all decisions regardless of deprecation state."""
        rows = self._query_entries("decisions", live_only=False)
        paths = self._paths_by_entry("decision")
        return [self._row_to_decision(r, paths) for r in rows]

    def get_live_constraints(self) -> list[Constraint]:
        """Return all constraints not superseded/retired (derived liveness)."""
        rows = self._query_entries("constraints", live_only=True)
        paths = self._paths_by_entry("constraint")
        return [self._row_to_constraint(r, paths) for r in rows]

    def get_all_constraints(self) -> list[Constraint]:
        """Return all constraints regardless of deprecation state."""
        rows = self._query_entries("constraints", live_only=False)
        paths = self._paths_by_entry("constraint")
        return [self._row_to_constraint(r, paths) for r in rows]

    def get_decisions_with_liveness(self) -> list[tuple[Decision, str | None]]:
        """Return ``(decision, superseded_by)`` pairs for every decision.

        ``superseded_by`` is ``None`` for live entries; otherwise the
        comma-joined distinct successor IDs in tombstone order (for example
        ``"first, second"``) or the literal ``"retired"`` when no non-empty
        successor exists.
        """
        rows = self._query_entries("decisions", live_only=False)
        paths = self._paths_by_entry("decision")
        superseded = self._superseded_by_entry("decision")
        return [(self._row_to_decision(r, paths), superseded.get(r["id"])) for r in rows]

    def get_constraints_with_liveness(self) -> list[tuple[Constraint, str | None]]:
        """Return ``(constraint, superseded_by)`` pairs for every constraint.

        ``superseded_by`` is ``None`` for live entries; otherwise the
        comma-joined distinct successor IDs in tombstone order (for example
        ``"first, second"``) or the literal ``"retired"`` when no non-empty
        successor exists.
        """
        rows = self._query_entries("constraints", live_only=False)
        paths = self._paths_by_entry("constraint")
        superseded = self._superseded_by_entry("constraint")
        return [(self._row_to_constraint(r, paths), superseded.get(r["id"])) for r in rows]

    def _query_entries(
        self,
        table: str,
        *,
        live_only: bool,
    ) -> list[sqlite3.Row]:
        """Query the decisions/constraints table with derived liveness."""
        conn = self._conn_or_raise()
        etype = table[:-1]
        alias = table[0]
        where = f"WHERE {LIVE_WHERE.format(alias=alias)}" if live_only else ""
        sql = (
            f"SELECT {alias}.* FROM {table} {alias} {where} ORDER BY {alias}.created_at, {alias}.id"
        )
        return conn.execute(sql, {"etype": etype}).fetchall()

    def _superseded_by_entry(self, entry_type: str) -> dict[str, str]:
        """Return entry ID to superseded-by label for currently deprecated entries."""
        conn = self._conn_or_raise()
        table = entry_type + "s"
        successors_by_entry: dict[str, list[str]] = {}
        rows = conn.execute(
            f"SELECT e.id AS entry_id, dp.replaced_by AS successor"
            f" FROM {table} e"
            f" JOIN deprecations dp ON dp.entry_type = ? AND dp.entry_id = e.id"
            f" WHERE dp.at > e.created_at"
            f" ORDER BY dp.at",
            (entry_type,),
        )
        for row in rows:
            successors = successors_by_entry.setdefault(row["entry_id"], [])
            successor = row["successor"]
            if successor and successor not in successors:
                successors.append(successor)
        return {
            entry_id: ", ".join(successors) if successors else "retired"
            for entry_id, successors in successors_by_entry.items()
        }

    def _row_to_decision(
        self,
        row: sqlite3.Row,
        paths_by_entry: dict[str, list[str]] | None = None,
    ) -> Decision:
        """Build a Decision (with paths) from a decisions row.

        Callers that load many rows pass a pre-grouped path map so the
        entry_paths table is read once instead of once per entry.
        """
        paths = (
            paths_by_entry.get(row["id"], [])
            if paths_by_entry is not None
            else self._paths_for("decision", row["id"])
        )
        return Decision(
            id=row["id"],
            title=row["title"],
            rationale=row["rationale"],
            created_at=row["created_at"],
            paths=paths,
        )

    def _row_to_constraint(
        self,
        row: sqlite3.Row,
        paths_by_entry: dict[str, list[str]] | None = None,
    ) -> Constraint:
        """Build a Constraint (with paths) from a constraints row.

        Callers that load many rows pass a pre-grouped path map so the
        entry_paths table is read once instead of once per entry.
        """
        paths = (
            paths_by_entry.get(row["id"], [])
            if paths_by_entry is not None
            else self._paths_for("constraint", row["id"])
        )
        return Constraint(
            id=row["id"],
            description=row["description"],
            enforced_by=row["enforced_by"] or "",
            created_at=row["created_at"],
            paths=paths,
        )

    def _paths_by_entry(self, entry_type: str) -> dict[str, list[str]]:
        """Return entry ID to ordered paths for one entry type."""
        conn = self._conn_or_raise()
        grouped: dict[str, list[str]] = {}
        rows = conn.execute(
            "SELECT entry_id, path FROM entry_paths WHERE entry_type = ? ORDER BY rowid",
            (entry_type,),
        )
        for row in rows:
            grouped.setdefault(row["entry_id"], []).append(row["path"])
        return grouped

    def _paths_for(self, entry_type: str, entry_id: str) -> list[str]:
        """Return ordered entry_paths rows for one entry."""
        conn = self._conn_or_raise()
        return [
            r["path"]
            for r in conn.execute(
                "SELECT path FROM entry_paths WHERE entry_type = ? AND entry_id = ? ORDER BY rowid",
                (entry_type, entry_id),
            )
        ]

    def get_constraints_for_path(
        self,
        path: str,
        *,
        prefix: bool = False,
        path_exists: Callable[[str], bool] | None = None,
    ) -> list[Constraint]:
        """Return live constraints bound to ``path`` or an ancestor directory.

        Args:
            path: File path to match against entry_paths. When ``prefix`` is
                False, matches stored paths equal to ``path`` or any relative
                ancestor directory of ``path`` (with or without trailing ``/``).
            prefix: When True, match entries whose stored path starts with
                ``path`` instead of using ancestor-directory equality.
            path_exists: Optional filesystem-liveness predicate. When
                given, matched paths that fail it are dropped, and entries
                whose every matched path is dead are excluded entirely.

        Returns:
            Live constraints whose matched paths exist (when
            ``path_exists`` is given), ordered oldest-first. Ranking
            callers re-sort by recency.
        """
        ids = self._entry_ids_matching_path(
            "constraint",
            path,
            prefix=prefix,
            path_exists=path_exists,
        )
        if not ids:
            return []
        rows = [r for r in self._query_entries("constraints", live_only=True) if r["id"] in ids]
        paths = self._paths_by_entry("constraint")
        return [self._row_to_constraint(r, paths) for r in rows]

    def get_constraints_for_paths(
        self,
        paths: Sequence[str],
    ) -> list[tuple[Constraint, list[str]]]:
        """Return live constraints bound to any of ``paths``, each once.

        A constraint matches when one of its stored paths equals a query
        path or is an ancestor directory of it, with or without a trailing
        slash (``src`` and ``src/`` both match ``src/auth.py``, while
        ``src/auth`` and ``src/auth/`` do not match ``src/auth_legacy.py``).

        Args:
            paths: Canonical repo-relative forward-slash paths, as produced
                by ``canonical_entity_path`` (typically the files changed
                in a diff). Duplicate paths collapse to one matched entry.

        Returns:
            ``(constraint, matched_query_paths)`` pairs ordered by
            ``(created_at, id)``; ``matched_query_paths`` preserves the
            input order of ``paths``.
        """
        index = _PathBindingIndex.from_paths(paths)
        if not index.query_paths:
            return []

        binding_rows = self._find_entry_paths("constraint", index.candidate_bindings)
        matched_paths_by_id = index.group_matches(binding_rows)
        if not matched_paths_by_id:
            return []

        paths_by_entry = self._paths_by_entry("constraint")
        return [
            (self._row_to_constraint(row, paths_by_entry), matched_paths_by_id[row["id"]])
            for row in self._query_entries("constraints", live_only=True)
            if row["id"] in matched_paths_by_id
        ]

    def get_pathless_constraints(self) -> list[Constraint]:
        """Return live constraints with no bound paths.

        Returns:
            Live constraints that have zero ``entry_paths`` rows with
            ``entry_type = 'constraint'``, ordered by ``(created_at, id)``.
            Each returned :class:`Constraint` has ``paths == []``.

        Raises:
            RuntimeError: If the store connection is closed.
        """
        conn = self._conn_or_raise()
        sql = (
            "SELECT c.* FROM constraints c "
            f"WHERE {LIVE_WHERE.format(alias='c')} "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM entry_paths ep "
            "  WHERE ep.entry_type = :etype AND ep.entry_id = c.id"
            ") "
            "ORDER BY c.created_at, c.id"
        )
        rows = conn.execute(sql, {"etype": "constraint"}).fetchall()
        empty_paths: dict[str, list[str]] = {}
        return [self._row_to_constraint(row, empty_paths) for row in rows]

    def get_decisions_for_path(
        self,
        path: str,
        *,
        prefix: bool = False,
        path_exists: Callable[[str], bool] | None = None,
    ) -> list[tuple[Decision, int]]:
        """Return live decisions affecting ``path`` with overlap scores.

        Args:
            path: File path to match against entry_paths. When ``prefix`` is
                False, matches stored paths equal to ``path`` or any relative
                ancestor directory of ``path`` (with or without trailing ``/``).
            prefix: When True, use prefix matching instead of
                ancestor-directory equality.
            path_exists: Optional filesystem-liveness predicate. When
                given, dead paths are excluded before scoring and entries
                with no surviving paths are dropped.

        Returns:
            ``(decision, overlap)`` tuples where overlap counts how many
            of the decision's stored paths match the query (and survive
            ``path_exists``, when given).
        """
        matches = self.get_path_matches(
            "decision",
            path,
            prefix=prefix,
            path_exists=path_exists,
        )
        if not matches:
            return []
        results: list[tuple[Decision, int]] = []
        for d in self.get_live_decisions():
            if d.id not in matches:
                continue
            overlap = sum(1 for p in d.paths if p in matches[d.id])
            if overlap > 0:
                results.append((d, overlap))
        return results

    def _entry_ids_matching_path(
        self,
        entry_type: str,
        path: str,
        *,
        prefix: bool,
        path_exists: Callable[[str], bool] | None = None,
    ) -> set[str]:
        """Return entry IDs with at least one surviving matching path."""
        return set(
            self.get_path_matches(
                entry_type,
                path,
                prefix=prefix,
                path_exists=path_exists,
            ).keys()
        )

    def get_path_matches(
        self,
        entry_type: str,
        path: str,
        *,
        prefix: bool = False,
        path_exists: Callable[[str], bool] | None = None,
    ) -> dict[str, set[str]]:
        """Map matching entry IDs to the set of their paths that matched.

        This is the single definition of path-overlap semantics for the
        whole codebase: when ``prefix`` is False, it matches stored paths in
        ``_binding_candidates(path)`` (exact path plus relative ancestor
        directories with or without trailing ``/``), sharing the anchored
        directory-equality semantics of ``get_constraints_for_paths``. Callers
        filtering on filesystem liveness pass a ``path_exists`` predicate here
        rather than re-filtering results.

        Args:
            entry_type: ``"decision"`` or ``"constraint"``.
            path: Query path.
            prefix: Use SQL LIKE prefix matching (with escaping) when True;
                anchored at the start of stored paths (never substring).
            path_exists: Optional predicate; matched paths failing it are
                removed from each result set, and entries left with no
                surviving paths are omitted.

        Returns:
            Map of entry ID to the set of its stored paths that matched
            (and survived ``path_exists``, when given).
        """
        conn = self._conn_or_raise()
        if prefix:
            # Anchor the LIKE at the start: ``path + '%'`` matches stored
            # paths beginning with ``path`` (including prefix-siblings such
            # as ``src/utils.py`` for prefix ``src/util`` — same semantics
            # as the historical startswith behavior).
            escaped = path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = escaped + "%"
            rows = conn.execute(
                "SELECT entry_id, path FROM entry_paths "
                "WHERE entry_type = ? AND path LIKE ? ESCAPE '\\'",
                (entry_type, pattern),
            )
            hits = [(r["entry_id"], r["path"]) for r in rows]
        else:
            hits = self._find_entry_paths(entry_type, _binding_candidates(path))
        matches: dict[str, set[str]] = {}
        for entry_id, stored_path in hits:
            if path_exists is not None and not path_exists(stored_path):
                continue
            matches.setdefault(entry_id, set()).add(stored_path)
        return matches

    def _find_entry_paths(
        self,
        entry_type: str,
        stored_paths: Sequence[str],
    ) -> list[tuple[str, str]]:
        """Return ``(entry_id, path)`` pairs whose stored path is in ``stored_paths``."""
        conn = self._conn_or_raise()
        hits: list[tuple[str, str]] = []
        for chunk in _chunks(stored_paths, _IN_CHUNK_SIZE):
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                "SELECT entry_id, path FROM entry_paths "
                f"WHERE entry_type = ? AND path IN ({placeholders})",
                (entry_type, *chunk),
            )
            hits.extend((row["entry_id"], row["path"]) for row in rows)
        return hits

    def get_all_paths(self) -> list[str]:
        """Return every distinct stored path, in insertion order."""
        conn = self._conn_or_raise()
        seen: dict[str, None] = {}
        for r in conn.execute("SELECT path FROM entry_paths ORDER BY rowid"):
            seen.setdefault(r["path"], None)
        return list(seen)

    def is_deprecated(self, entry_type: str, entry_id: str) -> bool:
        """Return True if the entry's current incarnation has a tombstone.

        Uses the same derived predicate as the live-set queries: a
        deprecations row stamped after the entry's ``created_at``.
        """
        conn = self._conn_or_raise()
        table = entry_type + "s"
        row = conn.execute(
            f"SELECT 1 FROM {table} e WHERE e.id = ? AND EXISTS ("
            f"  SELECT 1 FROM deprecations dp"
            f"  WHERE dp.entry_type = ? AND dp.entry_id = e.id"
            f"    AND dp.at > e.created_at)",
            (entry_id, entry_type),
        ).fetchone()
        return row is not None

    def get_deprecations_for_entry(
        self,
        entry_type: str,
        entry_id: str,
    ) -> list[sqlite3.Row]:
        """Return every deprecations row recorded for an entry ID.

        Includes rows belonging to replaced prior incarnations; ordered
        oldest first so history reads chronologically.
        """
        conn = self._conn_or_raise()
        return conn.execute(
            "SELECT * FROM deprecations WHERE entry_type = ? AND entry_id = ? ORDER BY at",
            (entry_type, entry_id),
        ).fetchall()

    def get_successor_map(
        self,
        entry_type: str,
        entry_ids: Sequence[str],
    ) -> dict[str, list[tuple[str, str]]]:
        """Return successors and their labels for currently deprecated entries.

        Reads only tombstones stamped after the entry's ``created_at`` (the
        same derived predicate as :meth:`is_deprecated`), so a re-added
        incarnation drops out of the map. Successors may be decisions or
        constraints regardless of ``entry_type``.

        Args:
            entry_type: ``"decision"`` or ``"constraint"``.
            entry_ids: Candidate entry IDs.

        Returns:
            Mapping from entry ID to distinct ``(successor_id, label)`` pairs
            ordered by tombstone stamp ascending. The label is the successor's
            title for a decision or description for a constraint, and ``""``
            when no successor row exists; when an ID exists in both tables the
            decision title wins. Entries without a current-incarnation
            non-empty successor are omitted; an empty ``entry_ids`` returns
            ``{}``.

        Raises:
            ValueError: If ``entry_type`` is not ``"decision"`` or
                ``"constraint"``.
        """
        if entry_type not in {"decision", "constraint"}:
            raise ValueError(f"entry_type must be 'decision' or 'constraint', got {entry_type!r}")
        if not entry_ids:
            return {}
        conn = self._conn_or_raise()
        table = entry_type + "s"
        unique_ids = list(dict.fromkeys(entry_ids))
        pairs: list[tuple[str, str]] = []
        seen_pairs: set[tuple[str, str]] = set()
        for id_chunk in _chunks(unique_ids, _IN_CHUNK_SIZE):
            entry_placeholders = ", ".join("?" for _ in id_chunk)
            for row in conn.execute(
                f"SELECT e.id AS entry_id, dp.replaced_by AS successor"
                f" FROM {table} e"
                f" JOIN deprecations dp ON dp.entry_type = ? AND dp.entry_id = e.id"
                f" WHERE e.id IN ({entry_placeholders})"
                f"   AND dp.at > e.created_at"
                f"   AND dp.replaced_by IS NOT NULL"
                f"   AND dp.replaced_by != ''"
                f" ORDER BY dp.at",
                (entry_type, *id_chunk),
            ):
                pair = (row["entry_id"], row["successor"])
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    pairs.append(pair)
        if not pairs:
            return {}
        successors = list(dict.fromkeys(successor for _, successor in pairs))
        labels: dict[str, str] = {}
        label_sources = (("decisions", "title"), ("constraints", "description"))
        for successor_table, column in label_sources:
            for successor_chunk in _chunks(successors, _IN_CHUNK_SIZE):
                successor_placeholders = ", ".join("?" for _ in successor_chunk)
                for label_row in conn.execute(
                    f"SELECT id, {column} AS label FROM {successor_table}"
                    f" WHERE id IN ({successor_placeholders})",
                    tuple(successor_chunk),
                ):
                    labels.setdefault(label_row["id"], label_row["label"])
        successors_by_entry: dict[str, list[tuple[str, str]]] = {}
        for entry_id, successor in pairs:
            successors_by_entry.setdefault(entry_id, []).append(
                (successor, labels.get(successor, ""))
            )
        return successors_by_entry

    def get_replacement_chain(
        self,
        entry_type: str,
        entry_id: str,
    ) -> list[sqlite3.Row]:
        """Return the transitive deprecation chain starting at an entry.

        Follows ``replaced_by`` successors breadth-first (cycle-safe) and
        returns every visited deprecations row ordered by timestamp —
        the record trail behind chains like ``x -> y -> z``.
        """
        self._conn_or_raise()
        collected: list[sqlite3.Row] = []
        visited: set[str] = {entry_id}
        frontier: deque[tuple[str, str]] = deque([(entry_type, entry_id)])
        while frontier:
            etype, eid = frontier.popleft()
            records = self.get_deprecations_for_entry(etype, eid)
            collected.extend(records)
            for rec in records:
                successor = rec["replaced_by"]
                if successor and successor not in visited:
                    visited.add(successor)
                    stype = self.get_entry_type(successor) or etype
                    frontier.append((stype, successor))
        collected.sort(key=lambda r: (r["at"], r["entry_id"]))
        return collected

    def get_all_deprecations(self) -> list[sqlite3.Row]:
        """Return the whole deprecations table, newest first."""
        conn = self._conn_or_raise()
        return conn.execute(
            "SELECT rowid, * FROM deprecations ORDER BY at DESC, rowid DESC"
        ).fetchall()

    def stats(self) -> dict[str, int]:
        """Return store statistics.

        Returns:
            Dict with ``decisions`` / ``constraints`` totals, ``paths``
            (entry_paths rows), and ``deprecated`` (currently dead entries).
        """
        conn = self._conn_or_raise()
        dead_decisions = self._count_dead("decisions")
        dead_constraints = self._count_dead("constraints")
        return {
            "decisions": conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0],
            "constraints": conn.execute("SELECT COUNT(*) FROM constraints").fetchone()[0],
            "paths": conn.execute("SELECT COUNT(*) FROM entry_paths").fetchone()[0],
            "deprecated": dead_decisions + dead_constraints,
        }

    def _count_dead(self, table: str) -> int:
        """Count entries currently killed by a later-stamped tombstone."""
        conn = self._conn_or_raise()
        alias = table[0]
        sql = f"SELECT COUNT(*) FROM {table} {alias} WHERE NOT ({LIVE_WHERE.format(alias=alias)})"
        return conn.execute(sql, {"etype": table[:-1]}).fetchone()[0]

    def count_audit_entries(self) -> int:
        """Return the total number of audit log entries.

        Returns:
            Row count of the ``audit_log`` table.
        """
        conn = self._conn_or_raise()
        return int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])

    def get_audit_entries(
        self,
        limit: int = DEFAULT_AUDIT_LIMIT,
        *,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        """Return recent audit log entries, newest first.

        Args:
            limit: Maximum number of entries to return, or ``0`` for all
                entries from ``offset``.
            offset: Number of newest rows to skip before returning results.

        Returns:
            List of ``sqlite3.Row`` objects with keys: id, entity_type,
            entity_id, action, details, source, timestamp.

        Raises:
            ValueError: If ``limit`` or ``offset`` is negative.
        """
        if limit < 0:
            raise ValueError(f"limit must be >= 0, got {limit}")
        if offset < 0:
            raise ValueError(f"offset must be >= 0, got {offset}")
        conn = self._conn_or_raise()
        effective_limit = -1 if limit == 0 else limit
        return conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?",
            (effective_limit, offset),
        ).fetchall()

    def list_ref_entries(
        self,
        kinds: Sequence[str] = DEFAULT_REF_KINDS,
    ) -> list[tuple[str, str, str]]:
        """Return ``(kind, id, label)`` tuples for all entries of the given kinds.

        Includes both live and deprecated entries ordered by ``id`` (and
        ``kind`` on ties).

        Args:
            kinds: Entry kinds to include (``"decision"`` and/or
                ``"constraint"``).

        Returns:
            List of ``(kind, id, label)`` tuples where ``label`` is the
            decision title or constraint description.

        Raises:
            ValueError: If ``kinds`` contains an unknown entry kind.
        """
        selected: list[str] = []
        for kind in kinds:
            if kind not in _VALID_REF_KINDS:
                raise ValueError(f"kind must be 'decision' or 'constraint', got {kind!r}")
            if kind not in selected:
                selected.append(kind)
        if not selected:
            return []
        conn = self._conn_or_raise()
        parts = [
            "SELECT 'decision' AS kind, id, title AS label FROM decisions"
            if kind == "decision"
            else "SELECT 'constraint' AS kind, id, description AS label FROM constraints"
            for kind in selected
        ]
        sql = " UNION ALL ".join(parts) + " ORDER BY id, kind"
        rows = conn.execute(sql).fetchall()
        return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]


class RuleFormatError(ValueError):
    """Raised when a Markdown rule file has malformed frontmatter or body."""


_URL_SCHEME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _normalize_scope_path(raw: str) -> str:
    """Normalize a hand-edited scope path to a relative POSIX form."""
    text = raw.strip().replace("\\", "/")
    if not text:
        return ""
    if _URL_SCHEME_RE.match(text):
        return text
    had_trailing_slash = text.endswith("/")
    normalized = posixpath.normpath(text)
    if normalized == ".":
        return ""
    if had_trailing_slash and normalized != "/" and not normalized.endswith("/"):
        return f"{normalized}/"
    return normalized


def _rule_binding_candidates(path: str) -> list[str]:
    """Return all normalized scope entries that overlap ``path``."""
    normalized = _normalize_scope_path(path)
    if not normalized:
        return []
    if _URL_SCHEME_RE.match(normalized):
        return [normalized]
    base = normalized.rstrip("/") if normalized != "/" else normalized
    candidates = _binding_candidates(base)
    if _is_relative_path(base):
        trailing = f"{base}/"
        if trailing not in candidates:
            candidates.append(trailing)
    return candidates


def _split_frontmatter_and_body(content: str, path: Path) -> tuple[str, str]:
    """Split a Markdown rule file into raw YAML frontmatter and verbatim body.

    Args:
        content: Full UTF-8 file text.
        path: Source file path used in error messages.

    Returns:
        ``(raw_frontmatter, raw_body)`` where ``raw_body`` preserves the exact
        characters following the closing ``---`` delimiter line.

    Raises:
        RuleFormatError: If opening or closing ``---`` delimiters are missing.
    """
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise RuleFormatError(f"{path}: missing opening '---' YAML frontmatter delimiter")
    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break
    if closing_idx is None:
        raise RuleFormatError(f"{path}: missing closing '---' YAML frontmatter delimiter")
    raw_frontmatter = "".join(lines[1:closing_idx])
    raw_body = "".join(lines[closing_idx + 1 :])
    return raw_frontmatter, raw_body


def _parse_frontmatter(raw_frontmatter: str, path: Path) -> dict[str, Any]:
    """Parse and validate YAML frontmatter lazily with PyYAML."""
    import yaml

    try:
        parsed = yaml.safe_load(raw_frontmatter)
    except yaml.YAMLError as exc:
        raise RuleFormatError(f"{path}: invalid YAML frontmatter: {exc}") from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise RuleFormatError(f"{path}: YAML frontmatter must be a mapping")
    return dict(parsed)


def _validate_format_version(data: dict[str, Any], path: Path) -> str:
    """Validate the ``mementic`` format version, coercing unquoted YAML floats."""
    raw_version = data.get("mementic")
    if raw_version is None:
        return RULE_FORMAT_VERSION
    if isinstance(raw_version, bool) or not isinstance(raw_version, (str, int, float)):
        raise RuleFormatError(
            f"{path}: unsupported mementic format version {raw_version!r}; "
            f"expected {RULE_FORMAT_VERSION!r} — upgrade mementic to read this rule file"
        )
    version = str(raw_version).strip()
    if version != RULE_FORMAT_VERSION:
        raise RuleFormatError(
            f"{path}: unsupported mementic format version {version!r}; "
            f"expected {RULE_FORMAT_VERSION!r} — upgrade mementic to read this rule file"
        )
    return version


def _coerce_iso_date(value: Any, *, field_name: str, path: Path) -> str:
    """Coerce string, ``datetime.date``, or ``datetime.datetime`` to ISO text."""
    if isinstance(value, datetime.datetime):
        iso = value.isoformat()
        if value.tzinfo == datetime.timezone.utc:
            return iso.replace("+00:00", "Z")
        return iso
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    raise RuleFormatError(f"{path}: '{field_name}' must be an ISO date string")


def _parse_scope(data: dict[str, Any], path: Path) -> list[str]:
    """Validate and normalize the optional ``scope`` list."""
    raw_scope = data.get("scope")
    if raw_scope is None:
        return []
    if not isinstance(raw_scope, list):
        raise RuleFormatError(f"{path}: 'scope' must be a list of paths")
    normalized: list[str] = []
    for item in raw_scope:
        if not isinstance(item, str):
            raise RuleFormatError(f"{path}: 'scope' entries must be strings")
        cleaned = _normalize_scope_path(item)
        if cleaned:
            normalized.append(cleaned)
    return list(dict.fromkeys(normalized))


def _parse_body_sections(raw_body: str, path: Path) -> tuple[str, str, str]:
    """Parse leading statement, optional ``## Why``, and optional ``## Instead``.

    ``## `` lines inside fenced code blocks (backticks or tildes) are ignored
    so Markdown examples inside rule text do not split sections.

    Args:
        raw_body: Markdown text after the frontmatter closing delimiter.
        path: Source file path used in error messages.

    Returns:
        ``(statement, why, instead)`` stripped strings.

    Raises:
        RuleFormatError: If the leading statement section is empty.
    """
    sections: dict[str, list[str]] = {"statement": [], "why": [], "instead": []}
    current = "statement"
    fence_char = ""
    fence_len = 0

    for line in raw_body.splitlines():
        if fence_char:
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            if (
                indent <= 3
                and len(stripped.rstrip()) >= fence_len
                and set(stripped.rstrip()) == {fence_char}
            ):
                fence_char = ""
                fence_len = 0
            sections[current].append(line)
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group(1)
            if not (marker[0] == "`" and "`" in line[fence_match.end() :]):
                fence_char = marker[0]
                fence_len = len(marker)
                sections[current].append(line)
                continue

        if _WHY_HEADING_RE.match(line):
            current = "why"
            continue
        if _INSTEAD_HEADING_RE.match(line):
            current = "instead"
            continue

        sections[current].append(line)

    statement = "\n".join(sections["statement"]).strip()
    if not statement:
        raise RuleFormatError(f"{path}: rule statement body cannot be empty")
    why = "\n".join(sections["why"]).strip()
    instead = "\n".join(sections["instead"]).strip()
    return statement, why, instead


def _read_utf8_text(path: Path) -> str:
    """Read UTF-8 text from ``path``, wrapping decode errors in :class:`RuleFormatError`."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise RuleFormatError(f"{path}: invalid UTF-8: {exc}") from exc


def _validate_frontmatter(
    data: dict[str, Any],
    path: Path,
) -> tuple[RuleKind, str, list[str], dict[str, Any] | None]:
    """Validate common frontmatter fields and return normalized values."""
    _validate_format_version(data, path)

    raw_kind = data.get("kind", "rule")
    if raw_kind is None:
        raw_kind = "rule"
    if not isinstance(raw_kind, str) or raw_kind not in _VALID_RULE_KINDS:
        raise RuleFormatError(f"{path}: unknown kind {raw_kind!r} (expected 'rule' or 'rejected')")
    kind: RuleKind = "rejected" if raw_kind == "rejected" else "rule"

    raw_created_at = data.get("created_at")
    created_at = (
        ""
        if raw_created_at is None
        else _coerce_iso_date(raw_created_at, field_name="created_at", path=path)
    )
    scope = _parse_scope(data, path)

    raw_check = data.get("check")
    if raw_check is not None and not isinstance(raw_check, dict):
        raise RuleFormatError(f"{path}: 'check' must be a YAML mapping")
    check: dict[str, Any] | None = dict(raw_check) if isinstance(raw_check, dict) else None
    return kind, created_at, scope, check


def _parse_rule_file(path: Path, *, archived: bool) -> Rule:
    """Read and parse one Markdown rule file into a :class:`Rule`."""
    content = _read_utf8_text(path)
    raw_frontmatter, raw_body = _split_frontmatter_and_body(content, path)
    data = _parse_frontmatter(raw_frontmatter, path)
    kind, created_at, scope, check = _validate_frontmatter(data, path)

    deprecated_at: str | None = None
    deprecated_reason: str | None = None
    if archived:
        raw_dep_at = data.get("deprecated_at")
        if raw_dep_at is not None:
            deprecated_at = _coerce_iso_date(raw_dep_at, field_name="deprecated_at", path=path)
        raw_dep_reason = data.get("deprecated_reason")
        if raw_dep_reason is not None:
            if not isinstance(raw_dep_reason, str):
                raise RuleFormatError(f"{path}: 'deprecated_reason' must be a string")
            deprecated_reason = raw_dep_reason

    statement, why, instead = _parse_body_sections(raw_body, path)
    return Rule(
        id=path.stem,
        kind=kind,
        statement=statement,
        why=why,
        instead=instead,
        created_at=created_at,
        scope=scope,
        check=check,
        archived=archived,
        deprecated_at=deprecated_at,
        deprecated_reason=deprecated_reason,
    )


def _dump_yaml_field(key: str, value: Any) -> str:
    """Serialize one YAML mapping field using lazy PyYAML import."""
    import yaml

    return yaml.safe_dump(
        {key: value},
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).rstrip("\n")


def _format_frontmatter(data: dict[str, Any]) -> str:
    """Format rule frontmatter with ``mementic`` first and quoted timestamps."""
    lines: list[str] = [f"mementic: {json.dumps(RULE_FORMAT_VERSION, ensure_ascii=False)}"]
    kind = "rule" if data.get("kind") is None else data["kind"]
    lines.append(f"kind: {kind}")

    created_at = data.get("created_at")
    if created_at is not None and created_at != "":
        lines.append(f"created_at: {json.dumps(str(created_at), ensure_ascii=False)}")

    scope = data.get("scope")
    if scope:
        lines.append(_dump_yaml_field("scope", list(scope)))

    check = data.get("check")
    if check is not None:
        lines.append(_dump_yaml_field("check", check))

    deprecated_at = data.get("deprecated_at")
    if deprecated_at is not None and deprecated_at != "":
        lines.append(f"deprecated_at: {json.dumps(str(deprecated_at), ensure_ascii=False)}")

    deprecated_reason = data.get("deprecated_reason")
    if deprecated_reason is not None and deprecated_reason != "":
        lines.append(_dump_yaml_field("deprecated_reason", deprecated_reason))

    known_keys = {
        "mementic",
        "kind",
        "created_at",
        "scope",
        "check",
        "deprecated_at",
        "deprecated_reason",
        "id",
        "status",
    }
    for key, value in data.items():
        if key not in known_keys and value is not None:
            lines.append(_dump_yaml_field(key, value))

    return "\n".join(lines)


def _format_rule_markdown(rule: Rule) -> str:
    """Serialize a :class:`Rule` to UTF-8 Markdown with YAML frontmatter."""
    fm_data: dict[str, Any] = {
        "mementic": RULE_FORMAT_VERSION,
        "kind": rule.kind,
        "created_at": rule.created_at,
    }
    if rule.scope:
        fm_data["scope"] = list(rule.scope)
    if rule.check is not None:
        fm_data["check"] = rule.check
    if rule.archived:
        if rule.deprecated_at:
            fm_data["deprecated_at"] = rule.deprecated_at
        if rule.deprecated_reason:
            fm_data["deprecated_reason"] = rule.deprecated_reason

    frontmatter = _format_frontmatter(fm_data)
    body_parts = [rule.statement.strip()]
    if rule.why.strip():
        body_parts.append(f"## Why\n{rule.why.strip()}")
    if rule.instead.strip():
        body_parts.append(f"## Instead\n{rule.instead.strip()}")
    body = "\n\n".join(body_parts)
    return f"---\n{frontmatter}\n---\n{body}\n"


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text to ``path`` via a temp file in the same dir."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _next_archive_path(archive_dir: Path, slug: str, deprecated_at: str) -> Path:
    """Return a non-colliding archive file path for ``slug``."""
    base_candidate = archive_dir / f"{slug}.md"
    if not base_candidate.exists():
        return base_candidate
    date_match = _ISO_DATE_PREFIX_RE.match(deprecated_at.strip())
    if date_match is not None:
        date_suffix = date_match.group(1)
        dated = archive_dir / f"{slug}-{date_suffix}.md"
        if not dated.exists():
            return dated
        counter = 2
        while True:
            numbered = archive_dir / f"{slug}-{date_suffix}-{counter}.md"
            if not numbered.exists():
                return numbered
            counter += 1
    counter = 2
    while True:
        numbered = archive_dir / f"{slug}-{counter}.md"
        if not numbered.exists():
            return numbered
        counter += 1


class RuleStore:
    """Plain-text Markdown store for active and archived rules.

    Active rules live in ``rules_dir/<slug>.md`` and deprecated rules live in
    ``archive_dir/<slug>.md``. Read methods never create directories or mutate
    files on disk.
    """

    def __init__(self, rules_dir: Path, archive_dir: Path) -> None:
        """Initialize the store with active and archive directory paths.

        Args:
            rules_dir: Directory containing active rule Markdown files.
            archive_dir: Directory containing archived rule Markdown files.
        """
        self._rules_dir = Path(rules_dir)
        self._archive_dir = Path(archive_dir)

    def close(self) -> None:
        """No-op close for context-manager parity with SQLite stores."""

    def __enter__(self) -> RuleStore:
        """Return this store for use as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the store when exiting a ``with`` block."""
        self.close()

    def list_rules(
        self,
        *,
        archived: bool = False,
        kind: RuleKind | None = None,
    ) -> list[Rule]:
        """List active or archived rules ordered by ``(created_at, id)``.

        Args:
            archived: When ``True``, read from ``archive_dir``; otherwise read
                from ``rules_dir``.
            kind: Optional filter (``"rule"`` or ``"rejected"``).

        Returns:
            Parsed :class:`Rule` objects matching the filter.

        Raises:
            RuleFormatError: If any Markdown file in the directory is malformed.
        """
        directory = self._archive_dir if archived else self._rules_dir
        if not directory.is_dir():
            return []
        rules: list[Rule] = []
        for path in sorted(directory.glob("*.md")):
            if not path.is_file():
                continue
            rule = _parse_rule_file(path, archived=archived)
            if kind is None or rule.kind == kind:
                rules.append(rule)
        rules.sort(key=lambda rule: (rule.created_at, rule.id))
        return rules

    def get_rule(self, rule_id: str, *, include_archived: bool = True) -> Rule | None:
        """Load one rule by slug ID from active rules (or archive).

        Args:
            rule_id: Rule slug (filename stem without ``.md``).
            include_archived: When ``True``, fall back to ``archive_dir`` if no
                active file exists.

        Returns:
            The parsed :class:`Rule`, or ``None`` if not found.

        Raises:
            RuleFormatError: If the matching file is malformed.
        """
        active_path = self._rules_dir / f"{rule_id}.md"
        if active_path.is_file():
            return _parse_rule_file(active_path, archived=False)
        if include_archived:
            archived_path = self._archive_dir / f"{rule_id}.md"
            if archived_path.is_file():
                return _parse_rule_file(archived_path, archived=True)
        return None

    def has_archived_slug(self, slug: str) -> bool:
        """Return ``True`` if ``slug`` or a disambiguated archive variant exists.

        Matches ``<slug>.md`` as well as collision-disambiguated filenames
        ``<slug>-YYYY-MM-DD.md``, ``<slug>-YYYY-MM-DD-N.md``, and
        ``<slug>-N.md``.

        Args:
            slug: Rule slug to check.

        Returns:
            ``True`` when a matching archived file exists.
        """
        if not self._archive_dir.is_dir():
            return False
        if (self._archive_dir / f"{slug}.md").is_file():
            return True
        variant_re = re.compile(rf"^{re.escape(slug)}-(?:\d{{4}}-\d{{2}}-\d{{2}}(?:-\d+)?|\d+)$")
        return any(
            entry.is_file() and variant_re.match(entry.stem) is not None
            for entry in self._archive_dir.glob(f"{slug}-*.md")
        )

    def write_rule(self, rule: Rule, *, overwrite: bool = False) -> Path:
        """Atomically write ``rule`` to disk as UTF-8 Markdown.

        Args:
            rule: Rule model to serialize.
            overwrite: When ``False``, refuse to overwrite an existing file.

        Returns:
            Path to the written Markdown file.

        Raises:
            ValueError: If the rule already exists (when ``overwrite=False``),
                ``rule.kind`` is invalid, or ``rule.statement`` is empty.
        """
        if rule.kind not in _VALID_RULE_KINDS:
            raise ValueError(f"Unknown rule kind {rule.kind!r}; expected 'rule' or 'rejected'")
        if not rule.statement.strip():
            raise ValueError(f"Rule '{rule.id}' statement cannot be empty")
        target_dir = self._archive_dir if rule.archived else self._rules_dir
        target_path = target_dir / f"{rule.id}.md"
        if not overwrite and target_path.exists():
            raise ValueError(f"Rule '{rule.id}' already exists at {target_path}")
        content = _format_rule_markdown(rule)
        _atomic_write_text(target_path, content)
        return target_path

    def archive_rule(
        self,
        rule_id: str,
        *,
        deprecated_at: str,
        reason: str | None = None,
    ) -> Path:
        """Move an active rule to ``archive_dir``, preserving its body verbatim.

        Updates only the YAML frontmatter (adding ``deprecated_at`` and
        optional ``deprecated_reason``), disambiguates archive filename
        collisions rather than overwriting, and removes the active file after
        the archive file is atomically written.

        Args:
            rule_id: Active rule slug to archive.
            deprecated_at: ISO 8601 deprecation date or timestamp.
            reason: Optional human-readable deprecation reason.

        Returns:
            Path to the newly written archive file.

        Raises:
            FileNotFoundError: If no active rule exists for ``rule_id``.
            RuleFormatError: If the active rule file is malformed.
        """
        source_path = self._rules_dir / f"{rule_id}.md"
        if not source_path.is_file():
            raise FileNotFoundError(f"Active rule '{rule_id}' not found at {source_path}")
        raw_content = _read_utf8_text(source_path)
        raw_frontmatter, raw_body = _split_frontmatter_and_body(raw_content, source_path)
        data = _parse_frontmatter(raw_frontmatter, source_path)
        kind, created_at, _scope, _check = _validate_frontmatter(data, source_path)
        _parse_body_sections(raw_body, source_path)

        data["kind"] = kind
        if created_at:
            data["created_at"] = created_at
        data["deprecated_at"] = deprecated_at
        if reason:
            data["deprecated_reason"] = reason
        else:
            data.pop("deprecated_reason", None)

        updated_frontmatter = _format_frontmatter(data)
        archived_content = f"---\n{updated_frontmatter}\n---\n{raw_body}"
        target_path = _next_archive_path(self._archive_dir, rule_id, deprecated_at)
        _atomic_write_text(target_path, archived_content)
        source_path.unlink()
        return target_path

    def get_rules_for_path(self, path: str, *, prefix: bool = False) -> list[Rule]:
        """Return active rules whose normalized scope overlaps ``path``.

        Args:
            path: Relative POSIX query path.
            prefix: When ``True``, match scopes starting with ``path`` instead
                of anchored directory/exact equality.

        Returns:
            Matching active rules ordered by ``(created_at, id)``.
        """
        normalized_query = _normalize_scope_path(path)
        if not normalized_query:
            return []
        active_rules = self.list_rules(archived=False)
        if prefix:
            return [
                rule
                for rule in active_rules
                if any(scope_path.startswith(normalized_query) for scope_path in rule.scope)
            ]
        candidates = set(_rule_binding_candidates(normalized_query))
        return [
            rule
            for rule in active_rules
            if any(scope_path in candidates for scope_path in rule.scope)
        ]

    def get_rules_for_paths(
        self,
        paths: Sequence[str],
    ) -> tuple[list[tuple[Rule, list[str]]], list[str]]:
        """Return active rules matching any of ``paths`` and any unmatched paths.

        Args:
            paths: Sequence of query paths. Duplicates collapse in input order.

        Returns:
            ``(matched, unmatched)`` where ``matched`` is a list of
            ``(rule, matched_query_paths)`` pairs in ``(created_at, id)`` order
            and ``unmatched`` lists query paths that matched zero active rules.
        """
        unique_paths = list(dict.fromkeys(paths))
        if not unique_paths:
            return [], []

        queries_by_binding: dict[str, set[str]] = {}
        input_order = {path: idx for idx, path in enumerate(unique_paths)}
        for query_path in unique_paths:
            for binding in _rule_binding_candidates(query_path):
                queries_by_binding.setdefault(binding, set()).add(query_path)

        matched_pairs: list[tuple[Rule, list[str]]] = []
        all_matched_queries: set[str] = set()
        for rule in self.list_rules(archived=False):
            hit_queries: set[str] = set()
            for scope_path in rule.scope:
                if scope_path in queries_by_binding:
                    hit_queries.update(queries_by_binding[scope_path])
            if hit_queries:
                ordered_hits = sorted(hit_queries, key=input_order.__getitem__)
                matched_pairs.append((rule, ordered_hits))
                all_matched_queries.update(hit_queries)

        unmatched = [path for path in unique_paths if path not in all_matched_queries]
        return matched_pairs, unmatched

    def get_pathless_rules(self) -> list[Rule]:
        """Return active rules that have no ``scope`` paths."""
        return [rule for rule in self.list_rules(archived=False) if not rule.scope]

    def stats(self) -> dict[str, int]:
        """Return counts of active rules, rejected rules, scoped paths, and archived rules."""
        active = self.list_rules(archived=False)
        archived = self.list_rules(archived=True)
        distinct_scopes = {scope_path for rule in active for scope_path in rule.scope}
        return {
            "rules": sum(1 for rule in active if rule.kind == "rule"),
            "rejected": sum(1 for rule in active if rule.kind == "rejected"),
            "scoped_paths": len(distinct_scopes),
            "archived": len(archived),
        }
