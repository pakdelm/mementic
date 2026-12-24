"""Health check helpers for diagnosing a mementic setup.

All checks are presence-only: no network calls, no inference.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from mementic.inject import START_MARKER, is_memory_dir_gitignored
from mementic.paths import archive_dir as default_archive_dir
from mementic.paths import rules_dir as default_rules_dir
from mementic.store import RuleFormatError, RuleStore

if TYPE_CHECKING:
    from mementic.store import MementicStore


@dataclass(kw_only=True)
class HealthItem:
    """A single health check result."""

    label: str
    status: Literal["ok", "warn", "fail"]
    hint: str = ""


HealthReport = list[HealthItem]


def _graph_item(graph: MementicStore | None) -> HealthItem:
    """Check that the store opens. An empty graph is healthy and reports a hint."""
    if graph is None:
        return HealthItem(
            label="Graph",
            status="fail",
            hint=(
                "Could not load graph. Run 'mementic init' here, or cd to the "
                "directory that owns .mementic."
            ),
        )

    stats = graph.stats()
    if stats.get("constraints", 0) > 0 or stats.get("decisions", 0) > 0:
        return HealthItem(
            label="Graph",
            status="ok",
            hint=(
                f"{stats.get('decisions', 0)} decisions, {stats.get('constraints', 0)} constraints"
            ),
        )
    return HealthItem(
        label="Graph",
        status="ok",
        hint="0 entries recorded. Record rules with 'mementic add'.",
    )


def _instructions_item(repo_path: Path | None) -> HealthItem:
    """Check that AGENTS.md contains the marker-wrapped enforcement section."""
    agents_md = (repo_path or Path.cwd()) / "AGENTS.md"
    if agents_md.exists() and START_MARKER in agents_md.read_text(encoding="utf-8"):
        return HealthItem(
            label="Instructions",
            status="ok",
            hint="Enforcement section found in AGENTS.md.",
        )
    return HealthItem(
        label="Instructions",
        status="fail",
        hint="No enforcement section in AGENTS.md. Run 'mementic init'.",
    )


def check_health(
    graph: MementicStore | None = None,
    repo_path: Path | None = None,
) -> list[HealthItem]:
    """Run all health checks.

    Args:
        graph: Optional open store. When None, the graph check fails.
        repo_path: Optional repository root for the AGENTS.md lookup.

    Returns:
        One HealthItem per check.
    """
    return [_graph_item(graph), _instructions_item(repo_path)]


def _rules_item(resolved_rules_dir: Path, resolved_archive_dir: Path) -> HealthItem:
    """Check that ``.mementic/rules/`` exists and parses cleanly via ``RuleStore``."""
    if not resolved_rules_dir.is_dir():
        return HealthItem(
            label="Rules",
            status="fail",
            hint=(
                "Rules directory '.mementic/rules/' not found. Run 'mementic init' "
                "here, or cd to the directory that owns .mementic."
            ),
        )
    try:
        stats = RuleStore(resolved_rules_dir, resolved_archive_dir).stats()
    except (RuleFormatError, OSError) as exc:
        return HealthItem(
            label="Rules",
            status="fail",
            hint=f"Could not load rules: {exc}",
        )
    summary = f"{stats['rules']} rules, {stats['rejected']} rejected, {stats['archived']} archived"
    if stats["rules"] > 0 or stats["rejected"] > 0 or stats["archived"] > 0:
        return HealthItem(label="Rules", status="ok", hint=summary)
    return HealthItem(
        label="Rules",
        status="ok",
        hint=f"{summary}. Record rules with 'mementic add'.",
    )


def _gitignore_item(base_dir: Path) -> HealthItem:
    """Warn without mutating if ``.gitignore`` still ignores ``.mementic/``."""
    if is_memory_dir_gitignored(base_dir):
        return HealthItem(
            label="Gitignore",
            status="warn",
            hint=(
                ".gitignore ignores .mementic/; remove '.mementic/' from .gitignore "
                "so rules are tracked in Git."
            ),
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
        base_dir: Repository root owning ``.mementic/`` and ``AGENTS.md``.
        rules_dir: Optional override for the active rules directory.
        archive_dir: Optional override for the archived rules directory.

    Returns:
        List of :class:`HealthItem` results for rules, ``.gitignore``, and
        ``AGENTS.md`` instructions.
    """
    resolved_rules_dir = rules_dir if rules_dir is not None else default_rules_dir(base_dir)
    resolved_archive_dir = archive_dir if archive_dir is not None else default_archive_dir(base_dir)
    return [
        _rules_item(resolved_rules_dir, resolved_archive_dir),
        _gitignore_item(base_dir),
        _instructions_item(base_dir),
    ]
