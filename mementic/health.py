"""Health check helpers for diagnosing a mementic setup.

All checks are presence-only: no network calls, no inference.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mementic.inject import GITIGNORE_MEMORY_DIR_HINT, START_MARKER, is_memory_dir_gitignored
from mementic.models import Rule
from mementic.paths import ProjectPaths, has_uri_scheme
from mementic.paths import archive_dir as default_archive_dir
from mementic.paths import rules_dir as default_rules_dir
from mementic.store import RuleFormatError, RuleStore

_SCOPE_WARN_LIMIT: int = 3
_INSTRUCTION_FILES: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md")


@dataclass(kw_only=True)
class HealthItem:
    """A single health check result."""

    label: str
    status: Literal["ok", "warn", "fail"]
    hint: str = ""


HealthReport = list[HealthItem]


def _instructions_item(repo_path: Path | None) -> HealthItem:
    """Check AGENTS.md and CLAUDE.md for the marker-wrapped enforcement section."""
    base_dir = repo_path or Path.cwd()
    found: list[str] = []
    for filename in _INSTRUCTION_FILES:
        candidate = base_dir / filename
        try:
            if not candidate.is_file():
                continue
            content = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if START_MARKER in content:
            found.append(filename)

    if found:
        return HealthItem(
            label="Instructions",
            status="ok",
            hint=f"Enforcement section found in {' and '.join(found)}.",
        )
    return HealthItem(
        label="Instructions",
        status="warn",
        hint=(
            "No enforcement section in AGENTS.md or CLAUDE.md "
            "(custom --target paths are not auto-detected). "
            "Run 'mementic init' or 'mementic init --target CLAUDE.md'."
        ),
    )


def _scopes_item(base_dir: Path, active_rules: Sequence[Rule]) -> HealthItem:
    """Check that active rules' non-URL scope paths exist on disk."""
    paths = ProjectPaths(base_dir=base_dir, store_root=base_dir)
    checked_scopes: set[str] = set()
    missing: list[tuple[str, str]] = []
    for rule in active_rules:
        for scope_path in rule.scope:
            if has_uri_scheme(scope_path):
                continue
            checked_scopes.add(scope_path)
            if not paths.entity_exists(scope_path):
                missing.append((rule.id, scope_path))
    if not checked_scopes:
        return HealthItem(label="Scopes", status="ok", hint="No scoped rules.")
    if not missing:
        count = len(checked_scopes)
        hint = "1 scoped path exists." if count == 1 else f"All {count} scoped paths exist."
        return HealthItem(
            label="Scopes",
            status="ok",
            hint=hint,
        )
    preview = ", ".join(f"{rule_id}: {path}" for rule_id, path in missing[:_SCOPE_WARN_LIMIT])
    remaining = len(missing) - _SCOPE_WARN_LIMIT
    suffix = f" (+{remaining} more)" if remaining > 0 else ""
    return HealthItem(
        label="Scopes",
        status="warn",
        hint=f"Missing: {preview}{suffix}",
    )


def _missing_rules_dir_item() -> HealthItem:
    """Return the failure item reported when ``.mementic/rules/`` is missing."""
    return HealthItem(
        label="Rules",
        status="fail",
        hint=(
            "Rules directory '.mementic/rules/' not found. Run 'mementic init' "
            "here, or cd to the directory that owns .mementic."
        ),
    )


def _count_active_kinds(active_rules: Sequence[Rule]) -> tuple[int, int]:
    """Count active ``rule`` and ``rejected`` entries in a single pass."""
    rules_count = 0
    rejected_count = 0
    for rule in active_rules:
        if rule.kind == "rule":
            rules_count += 1
        elif rule.kind == "rejected":
            rejected_count += 1
    return rules_count, rejected_count


def _build_rules_item(
    active_rules: Sequence[Rule],
    archived_rules: Sequence[Rule],
) -> HealthItem:
    """Build the ``Rules`` summary item from already-loaded rule lists."""
    rules_count, rejected_count = _count_active_kinds(active_rules)
    archived_count = len(archived_rules)
    summary = f"{rules_count} rules, {rejected_count} rejected, {archived_count} archived"
    has_any = (rules_count + rejected_count + archived_count) > 0
    hint = summary if has_any else f"{summary}. Record rules with 'mementic add'."
    return HealthItem(label="Rules", status="ok", hint=hint)


def _load_store_items(
    base_dir: Path,
    resolved_rules_dir: Path,
    resolved_archive_dir: Path,
) -> tuple[HealthItem, HealthItem | None]:
    """Load rules once to build the ``Rules`` item and optional ``Scopes`` item."""
    if not resolved_rules_dir.is_dir():
        return _missing_rules_dir_item(), None
    try:
        store = RuleStore(resolved_rules_dir, resolved_archive_dir)
        active_rules = store.list_rules(archived=False)
        archived_rules = store.list_rules(archived=True)
    except (RuleFormatError, OSError) as exc:
        failure = HealthItem(label="Rules", status="fail", hint=f"Could not load rules: {exc}")
        return failure, None
    rules_item = _build_rules_item(active_rules, archived_rules)
    scopes_item = _scopes_item(base_dir, active_rules)
    return rules_item, scopes_item


def _gitignore_item(base_dir: Path) -> HealthItem:
    """Warn without mutating if ``.gitignore`` still ignores ``.mementic/``."""
    if is_memory_dir_gitignored(base_dir):
        return HealthItem(
            label="Gitignore",
            status="warn",
            hint=GITIGNORE_MEMORY_DIR_HINT,
        )
    return HealthItem(
        label="Gitignore",
        status="ok",
        hint=".mementic/ is not ignored by .gitignore.",
    )


def check_rules_health(
    base_dir: Path,
    *,
    rules_dir: Path | None = None,
    archive_dir: Path | None = None,
) -> HealthReport:
    """Run health checks against a plain-text rules store.

    Args:
        base_dir: Repository root owning ``.mementic/`` and instruction files.
        rules_dir: Optional override for the active rules directory.
        archive_dir: Optional override for the archived rules directory.

    Returns:
        List of :class:`HealthItem` results for rules, optional active scope
        liveness, ``.gitignore``, and instruction file checks.
    """
    resolved_rules_dir = rules_dir if rules_dir is not None else default_rules_dir(base_dir)
    resolved_archive_dir = archive_dir if archive_dir is not None else default_archive_dir(base_dir)
    rules_item, scopes_item = _load_store_items(
        base_dir,
        resolved_rules_dir,
        resolved_archive_dir,
    )
    items: HealthReport = [rules_item]
    if scopes_item is not None:
        items.append(scopes_item)
    items.append(_gitignore_item(base_dir))
    items.append(_instructions_item(base_dir))
    return items
