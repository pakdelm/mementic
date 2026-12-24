"""Tests for mementic.health rules-store health checks."""

from __future__ import annotations

from pathlib import Path

from mementic.health import HealthItem, check_rules_health
from mementic.inject import START_MARKER, sync_enforcement
from mementic.models import Rule
from mementic.store import RuleStore


def test_check_rules_health_reports_counts_and_healthy_checks(tmp_path: Path) -> None:
    """Healthy rules store reports active/rejected/archived counts and ok gitignore/instructions."""
    rules_dir = tmp_path / ".mementic" / "rules"
    archive_dir = tmp_path / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    store = RuleStore(rules_dir, archive_dir)
    store.write_rule(
        Rule(
            id="use-plain-text",
            kind="rule",
            statement="Store rules in plain text.",
            why="Git-native diffs.",
            created_at="2026-12-23",
        )
    )
    store.write_rule(
        Rule(
            id="no-binary-db",
            kind="rejected",
            statement="Store rules in SQLite.",
            why="Binary diffs break PR review.",
            created_at="2026-12-23",
        )
    )
    store.write_rule(
        Rule(
            id="old-rule",
            kind="rule",
            statement="Old rule.",
            why="Superseded.",
            created_at="2026-12-20",
        )
    )
    store.archive_rule("old-rule", deprecated_at="2026-12-23", reason="obsolete")
    sync_enforcement(tmp_path / "AGENTS.md")

    items = check_rules_health(tmp_path)

    assert len(items) == 3
    by_label = {item.label: item for item in items}
    assert by_label["Rules"].status == "ok"
    assert "1 rules" in by_label["Rules"].hint
    assert "1 rejected" in by_label["Rules"].hint
    assert "1 archived" in by_label["Rules"].hint
    assert by_label["Gitignore"].status == "ok"
    assert by_label["Instructions"].status == "ok"


def test_check_rules_health_warns_when_mementic_gitignored(tmp_path: Path) -> None:
    """Ignoring .mementic/ in .gitignore produces a warn status, not fail."""
    rules_dir = tmp_path / ".mementic" / "rules"
    rules_dir.mkdir(parents=True)
    (tmp_path / ".gitignore").write_text(".mementic/\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text(f"{START_MARKER}\n", encoding="utf-8")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}

    assert by_label["Rules"].status == "ok"
    assert by_label["Gitignore"].status == "warn"
    assert ".gitignore" in by_label["Gitignore"].hint
    assert ".mementic/" in by_label["Gitignore"].hint
    assert by_label["Instructions"].status == "ok"


def test_check_rules_health_fails_on_missing_rules_dir_or_malformed_file(tmp_path: Path) -> None:
    """Missing rules directory or malformed rule file fails the Rules check."""
    missing_items = check_rules_health(tmp_path)
    assert isinstance(missing_items[0], HealthItem)
    assert missing_items[0].label == "Rules"
    assert missing_items[0].status == "fail"

    rules_dir = tmp_path / ".mementic" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "broken.md").write_text("not frontmatter\n", encoding="utf-8")

    malformed_items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in malformed_items}
    assert by_label["Rules"].status == "fail"
    assert "broken.md" in by_label["Rules"].hint
