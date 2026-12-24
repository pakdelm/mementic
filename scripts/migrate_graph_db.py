"""Convert a legacy SQLite ``.mementic/graph.db`` (schema v5) into Markdown rules.

Reads the SQLite database directly in read-only mode via ``sqlite3`` (with no
dependency on legacy SQLite store classes) and writes active rules to
``<out-dir>/rules/<slug>.md`` and deprecated rules to
``<out-dir>/archive/<slug>.md`` using :class:`mementic.store.RuleStore`.

Usage:
    python scripts/migrate_graph_db.py
    python scripts/migrate_graph_db.py --db .mementic/graph.db --out-dir .mementic
    python scripts/migrate_graph_db.py --db legacy.db --out-dir .mementic --overwrite
"""

from __future__ import annotations

import argparse
import contextlib
import posixpath
import re
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from mementic.models import Rule
from mementic.store import RuleStore

DEFAULT_DB_PATH = Path(".mementic/graph.db")
DEFAULT_OUT_DIR = Path(".mementic")
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


@dataclass(frozen=True, kw_only=True)
class MigrationStats:
    """Summary counts produced by :func:`migrate_graph_db`.

    Attributes:
        active_rules: Number of active rules written under ``rules/``.
        archived_rules: Number of deprecated rules written under ``archive/``.
        decisions_migrated: Total decision rows converted.
        constraints_migrated: Total constraint rows converted.
        slug_collisions: Number of colliding slugs disambiguated.
    """

    active_rules: int
    archived_rules: int
    decisions_migrated: int
    constraints_migrated: int
    slug_collisions: int


@dataclass(frozen=True, kw_only=True)
class _DeprecationInfo:
    """Deprecation metadata for a currently deprecated legacy entry."""

    deprecated_at: str
    reason: str | None


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open ``db_path`` in SQLite read-only mode."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Legacy database not found: {db_path}")
    uri = "file:" + quote(db_path.resolve().as_posix(), safe="/:") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _table_names(conn: sqlite3.Connection) -> set[str]:
    """Return the set of table names present in the SQLite database."""
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(row["name"]) for row in rows}


def _format_iso_date(raw: str | None) -> str:
    """Extract the ``YYYY-MM-DD`` prefix from an ISO timestamp when present."""
    if not raw:
        return ""
    text = raw.strip()
    match = _ISO_DATE_PREFIX_RE.match(text)
    return match.group(1) if match is not None else text


def _normalize_scope_path(raw: str) -> str:
    """Normalize a legacy entity path to relative POSIX form."""
    text = raw.strip().replace("\\", "/")
    if not text:
        return ""
    had_trailing_slash = text.endswith("/")
    normalized = posixpath.normpath(text)
    if normalized == ".":
        return ""
    if had_trailing_slash and normalized != "/" and not normalized.endswith("/"):
        return f"{normalized}/"
    return normalized


def _normalize_scope_list(raw_paths: Sequence[str]) -> list[str]:
    """Normalize and deduplicate scope paths in insertion order."""
    cleaned: list[str] = []
    for raw in raw_paths:
        norm = _normalize_scope_path(raw)
        if norm:
            cleaned.append(norm)
    return list(dict.fromkeys(cleaned))


def _load_paths_by_entry(
    conn: sqlite3.Connection,
    tables: set[str],
    entry_type: str,
) -> dict[str, list[str]]:
    """Load normalized scope paths from ``entry_paths`` keyed by entry ID."""
    if "entry_paths" not in tables:
        return {}
    grouped: dict[str, list[str]] = {}
    rows = conn.execute(
        "SELECT entry_id, path FROM entry_paths WHERE entry_type = ? ORDER BY rowid",
        (entry_type,),
    ).fetchall()
    for row in rows:
        grouped.setdefault(str(row["entry_id"]), []).append(str(row["path"]))
    return {eid: _normalize_scope_list(paths) for eid, paths in grouped.items()}


def _load_deprecations(
    conn: sqlite3.Connection,
    tables: set[str],
    entry_type: str,
) -> dict[str, _DeprecationInfo]:
    """Return active deprecation tombstones keyed by entry ID.

    Only tombstones whose ``at`` timestamp postdates the entry's ``created_at``
    are considered, preserving derived-liveness semantics for re-added entries.
    """
    if "deprecations" not in tables:
        return {}
    table = f"{entry_type}s"
    rows = conn.execute(
        f"SELECT e.id AS entry_id, dp.at AS dep_at, dp.reason AS reason "
        f"FROM {table} e "
        f"JOIN deprecations dp ON dp.entry_type = ? AND dp.entry_id = e.id "
        f"WHERE dp.at > e.created_at "
        f"ORDER BY dp.at",
        (entry_type,),
    ).fetchall()
    by_entry: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        entry_id = str(row["entry_id"])
        dep_at = str(row["dep_at"])
        reason = str(row["reason"] or "").strip()
        by_entry.setdefault(entry_id, []).append((dep_at, reason))

    result: dict[str, _DeprecationInfo] = {}
    for entry_id, events in by_entry.items():
        latest_at = events[-1][0]
        reasons = list(dict.fromkeys(reason for _, reason in events if reason))
        result[entry_id] = _DeprecationInfo(
            deprecated_at=_format_iso_date(latest_at),
            reason="; ".join(reasons) if reasons else None,
        )
    return result


def _allocate_slug(
    raw_id: str,
    *,
    used_slugs: set[str],
    is_constraint: bool,
) -> tuple[str, bool]:
    """Allocate a deterministic non-colliding slug for a migrated entry."""
    base = raw_id.strip()
    if base not in used_slugs:
        used_slugs.add(base)
        return base, False
    candidate_base = f"{base}-constraint" if is_constraint else base
    if candidate_base not in used_slugs:
        used_slugs.add(candidate_base)
        return candidate_base, True
    counter = 2
    while True:
        numbered = f"{candidate_base}-{counter}"
        if numbered not in used_slugs:
            used_slugs.add(numbered)
            return numbered, True
        counter += 1


def _target_path(out_dir: Path, rule: Rule) -> Path:
    """Return the destination Markdown path for ``rule`` under ``out_dir``."""
    subdir = "archive" if rule.archived else "rules"
    return out_dir / subdir / f"{rule.id}.md"


def migrate_graph_db(
    db_path: Path,
    out_dir: Path,
    *,
    overwrite: bool = False,
) -> MigrationStats:
    """Convert a legacy schema-v5 ``graph.db`` into plain-text Markdown rules.

    All rules are built and preflight-checked before any file is written so
    ``overwrite=False`` never leaves a partially migrated output directory.

    Args:
        db_path: Path to the legacy SQLite ``graph.db`` file.
        out_dir: Output ``.mementic`` directory where ``rules/`` and
            ``archive/`` subdirectories will be written.
        overwrite: When ``True``, overwrite existing Markdown rule files.

    Returns:
        :class:`MigrationStats` summarizing written rules and collisions.

    Raises:
        FileNotFoundError: If ``db_path`` does not exist.
        ValueError: If ``db_path`` lacks legacy ``decisions``/``constraints``
            tables, or if any target file already exists while
            ``overwrite`` is ``False``.
    """
    used_slugs: set[str] = set()
    rules_to_write: list[Rule] = []
    decisions_count = 0
    constraints_count = 0
    collisions = 0
    decision_rationales: dict[str, str] = {}

    with contextlib.closing(_open_readonly(db_path)) as conn:
        tables = _table_names(conn)
        if not (tables & {"decisions", "constraints"}):
            raise ValueError(
                f"Database does not contain legacy 'decisions' or 'constraints' tables: {db_path}"
            )

        if "decisions" in tables:
            decision_paths = _load_paths_by_entry(conn, tables, "decision")
            decision_deprecations = _load_deprecations(conn, tables, "decision")
            rows = conn.execute("SELECT * FROM decisions ORDER BY created_at, id").fetchall()

            for row in rows:
                entry_id = str(row["id"])
                rationale = str(row["rationale"] or "").strip()
                decision_rationales[entry_id] = rationale

                slug, collided = _allocate_slug(
                    entry_id, used_slugs=used_slugs, is_constraint=False
                )
                if collided:
                    collisions += 1

                dep = decision_deprecations.get(entry_id)
                rules_to_write.append(
                    Rule(
                        id=slug,
                        kind="rule",
                        statement=str(row["title"]).strip(),
                        why=rationale,
                        created_at=_format_iso_date(str(row["created_at"] or "")),
                        scope=decision_paths.get(entry_id, []),
                        archived=dep is not None,
                        deprecated_at=dep.deprecated_at if dep is not None else None,
                        deprecated_reason=dep.reason if dep is not None else None,
                    )
                )
                decisions_count += 1

        if "constraints" in tables:
            constraint_paths = _load_paths_by_entry(conn, tables, "constraint")
            constraint_deprecations = _load_deprecations(conn, tables, "constraint")
            rows = conn.execute("SELECT * FROM constraints ORDER BY created_at, id").fetchall()

            for row in rows:
                entry_id = str(row["id"])
                slug, collided = _allocate_slug(entry_id, used_slugs=used_slugs, is_constraint=True)
                if collided:
                    collisions += 1

                dep = constraint_deprecations.get(entry_id)
                enforced_by = str(row["enforced_by"] or "").strip()
                why = decision_rationales.get(enforced_by, "") if enforced_by else ""
                rules_to_write.append(
                    Rule(
                        id=slug,
                        kind="rule",
                        statement=str(row["description"]).strip(),
                        why=why,
                        created_at=_format_iso_date(str(row["created_at"] or "")),
                        scope=constraint_paths.get(entry_id, []),
                        archived=dep is not None,
                        deprecated_at=dep.deprecated_at if dep is not None else None,
                        deprecated_reason=dep.reason if dep is not None else None,
                    )
                )
                constraints_count += 1

    for rule in rules_to_write:
        if not rule.id.strip():
            raise ValueError("Migrated rule ID cannot be empty")
        if not rule.statement.strip():
            raise ValueError(f"Rule '{rule.id}' statement cannot be empty")
        if not overwrite:
            target = _target_path(out_dir, rule)
            if target.exists():
                raise ValueError(f"Rule '{rule.id}' already exists at {target}")

    store = RuleStore(out_dir / "rules", out_dir / "archive")
    active_count = 0
    archived_count = 0
    for rule in rules_to_write:
        store.write_rule(rule, overwrite=overwrite)
        if rule.archived:
            archived_count += 1
        else:
            active_count += 1

    return MigrationStats(
        active_rules=active_count,
        archived_rules=archived_count,
        decisions_migrated=decisions_count,
        constraints_migrated=constraints_count,
        slug_collisions=collisions,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, run the migration, and print a summary."""
    parser = argparse.ArgumentParser(
        description="Convert a legacy .mementic/graph.db into plain-text Markdown rules."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to legacy graph.db (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Output .mementic directory (default: {DEFAULT_OUT_DIR})",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing Markdown rule files in the output directory.",
    )
    args = parser.parse_args(argv)

    try:
        stats = migrate_graph_db(args.db, args.out_dir, overwrite=args.overwrite)
    except (FileNotFoundError, ValueError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    collision_note = (
        f", {stats.slug_collisions} slug collision(s) disambiguated"
        if stats.slug_collisions
        else ""
    )
    print(
        f"Migrated {stats.active_rules} active rules and {stats.archived_rules} archived rules "
        f"({stats.decisions_migrated} decisions, {stats.constraints_migrated} constraints"
        f"{collision_note}) into {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
