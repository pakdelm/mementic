"""Tests for mementic.health rules-store health checks."""

from __future__ import annotations

from pathlib import Path

import pytest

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

    assert len(items) == 4
    by_label = {item.label: item for item in items}
    assert by_label["Rules"].status == "ok"
    assert "1 rules" in by_label["Rules"].hint
    assert "1 rejected" in by_label["Rules"].hint
    assert "1 archived" in by_label["Rules"].hint
    assert by_label["Scopes"].status == "ok"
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


def test_check_rules_health_scopes_ok_and_ignores_archived_missing_scopes(
    tmp_path: Path,
) -> None:
    """Valid active scopes and URLs report ok, while missing archived scopes are ignored."""
    rules_dir = tmp_path / ".mementic" / "rules"
    archive_dir = tmp_path / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    store = RuleStore(rules_dir, archive_dir)
    store.write_rule(
        Rule(
            id="active-valid",
            kind="rule",
            statement="App rule",
            why="Keep valid.",
            created_at="2026-12-23",
            scope=["src/app.py", "https://example.com/spec"],
        )
    )
    store.write_rule(
        Rule(
            id="archived-stale",
            kind="rule",
            statement="Old rule",
            why="Retired.",
            created_at="2026-12-20",
            scope=["src/deleted.py"],
        )
    )
    store.archive_rule("archived-stale", deprecated_at="2026-12-23", reason="obsolete")
    sync_enforcement(tmp_path / "AGENTS.md")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}

    assert [item.label for item in items] == ["Rules", "Scopes", "Gitignore", "Instructions"]
    assert by_label["Scopes"].status == "ok"
    assert "1" in by_label["Scopes"].hint


def test_check_rules_health_scopes_warns_and_truncates_beyond_three(tmp_path: Path) -> None:
    """Missing active scope paths emit status='warn' naming up to 3 items plus (+N more)."""
    rules_dir = tmp_path / ".mementic" / "rules"
    archive_dir = tmp_path / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    store = RuleStore(rules_dir, archive_dir)
    for index in range(1, 6):
        store.write_rule(
            Rule(
                id=f"rule-{index}",
                kind="rule",
                statement=f"Rule {index}",
                why="Reason.",
                created_at="2026-12-23",
                scope=[f"src/missing_{index}.py"],
            )
        )
    sync_enforcement(tmp_path / "AGENTS.md")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}

    assert by_label["Scopes"].status == "warn"
    hint = by_label["Scopes"].hint
    assert "rule-1: src/missing_1.py" in hint
    assert "rule-2: src/missing_2.py" in hint
    assert "rule-3: src/missing_3.py" in hint
    assert "rule-4: src/missing_4.py" not in hint
    assert "+2 more" in hint


def test_check_rules_health_omits_scopes_when_rules_fail(tmp_path: Path) -> None:
    """Missing or malformed .mementic/rules/ omits Scopes so errors are not duplicated."""
    missing_items = check_rules_health(tmp_path)
    assert [item.label for item in missing_items] == ["Rules", "Gitignore", "Instructions"]

    rules_dir = tmp_path / ".mementic" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "broken.md").write_text("not frontmatter\n", encoding="utf-8")

    malformed_items = check_rules_health(tmp_path)
    assert [item.label for item in malformed_items] == ["Rules", "Gitignore", "Instructions"]


def test_check_rules_health_loads_active_rules_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """check_rules_health reads active rules at most once per invocation."""
    rules_dir = tmp_path / ".mementic" / "rules"
    archive_dir = tmp_path / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    store = RuleStore(rules_dir, archive_dir)
    store.write_rule(
        Rule(
            id="active-valid",
            kind="rule",
            statement="App rule",
            why="Keep valid.",
            created_at="2026-12-23",
            scope=["src/app.py"],
        )
    )
    sync_enforcement(tmp_path / "AGENTS.md")

    active_calls = 0
    real_list_rules = RuleStore.list_rules

    def _counting_list_rules(
        self: RuleStore,
        *,
        archived: bool = False,
        kind: str | None = None,
    ) -> list[Rule]:
        nonlocal active_calls
        if not archived:
            active_calls += 1
        return real_list_rules(self, archived=archived, kind=kind)  # type: ignore[arg-type]

    monkeypatch.setattr(RuleStore, "list_rules", _counting_list_rules)

    items = check_rules_health(tmp_path)

    assert active_calls == 1
    assert any(item.label == "Scopes" and item.status == "ok" for item in items)


def test_check_rules_health_accepts_claude_md_without_agents_md(tmp_path: Path) -> None:
    """CLAUDE.md containing START_MARKER satisfies Instructions without AGENTS.md."""
    (tmp_path / ".mementic" / "rules").mkdir(parents=True)
    sync_enforcement(tmp_path / "CLAUDE.md")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}

    assert by_label["Instructions"].status == "ok"
    assert by_label["Instructions"].hint == "Enforcement section found in CLAUDE.md."


def test_check_rules_health_reports_both_agents_and_claude_md(tmp_path: Path) -> None:
    """When both AGENTS.md and CLAUDE.md contain START_MARKER, both are named."""
    (tmp_path / ".mementic" / "rules").mkdir(parents=True)
    sync_enforcement(tmp_path / "AGENTS.md")
    sync_enforcement(tmp_path / "CLAUDE.md")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}

    assert by_label["Instructions"].status == "ok"
    assert by_label["Instructions"].hint == (
        "Enforcement section found in AGENTS.md and CLAUDE.md."
    )


def test_check_rules_health_warns_when_no_instruction_file_has_marker(tmp_path: Path) -> None:
    """Missing marker in AGENTS.md and CLAUDE.md returns status='warn' with onboarding hint."""
    (tmp_path / ".mementic" / "rules").mkdir(parents=True)
    (tmp_path / "AGENTS.md").write_text("# Custom AGENTS\n", encoding="utf-8")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}

    assert by_label["Instructions"].status == "warn"
    assert by_label["Instructions"].hint == (
        "No enforcement section in AGENTS.md or CLAUDE.md "
        "(custom --target paths are not auto-detected). "
        "Run 'mementic init' or 'mementic init --target CLAUDE.md'."
    )


def test_check_rules_health_handles_invalid_utf8_and_oserror_in_instruction_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invalid UTF-8 bytes or OSErrors in candidate instruction files do not crash status."""
    (tmp_path / ".mementic" / "rules").mkdir(parents=True)
    agents_md = tmp_path / "AGENTS.md"
    claude_md = tmp_path / "CLAUDE.md"
    agents_md.write_bytes(b"\xff\xfe invalid utf-8\n")
    claude_md.write_bytes(b"\xff\xfe\n<!-- mementic:start -->\n")

    items = check_rules_health(tmp_path)
    by_label = {item.label: item for item in items}
    assert by_label["Instructions"].status == "ok"
    assert by_label["Instructions"].hint == "Enforcement section found in CLAUDE.md."

    original_read_text = Path.read_text

    def fail_claude_read(self: Path, *args: object, **kwargs: object) -> str:
        if self == claude_md:
            raise PermissionError("unreadable")
        return original_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", fail_claude_read)
    items_after = check_rules_health(tmp_path)
    by_label_after = {item.label: item for item in items_after}
    assert by_label_after["Instructions"].status == "warn"
