"""Tests for mementic CLI commands against the plain-text rules store."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.cli.views import ellipsize, format_rule_detail_cell, rule_add_summary
from mementic.inject import END_MARKER, START_MARKER, load_template
from mementic.models import Rule
from mementic.store import RuleStore

runner = CliRunner()
_CONSOLE_ENV = {"COLUMNS": "160"}


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force rich's render width to 160 so asserted phrases never wrap."""
    monkeypatch.setattr("mementic.console.console._width", 160)


def _strip_ansi(value: str) -> str:
    """Strip ANSI escape sequences from CLI output for platform-agnostic assertions."""
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", value)


def _text(result: Result) -> str:
    """Return combined, ANSI-stripped stdout and stderr for a CLI invocation."""
    streams = [result.output]
    try:
        streams.append(result.stderr)
    except ValueError:
        pass
    return _strip_ansi("\n".join(streams))


def _run(*args: str) -> Result:
    """Invoke the CLI app with the given argument vector."""
    return runner.invoke(app, list(args), env=_CONSOLE_ENV)


def _ok(*args: str) -> Result:
    """Invoke the CLI app and assert exit code 0."""
    result = _run(*args)
    assert result.exit_code == 0, f"command {list(args)} failed:\n{_text(result)}"
    return result


def _init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RuleStore:
    """Initialize a rules-only store in ``tmp_path`` and chdir into it."""
    monkeypatch.chdir(tmp_path)
    _ok("init", "--rules-only")
    return RuleStore(tmp_path / ".mementic" / "rules", tmp_path / ".mementic" / "archive")


def test_version_option_prints_version() -> None:
    """``--version`` and ``-V`` print the installed version and exit 0."""
    from mementic import __version__

    for flag in ("--version", "-V"):
        result = _ok(flag)
        assert f"mementic {__version__}" in _text(result)


def test_add_rule_requires_why_and_writes_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mementic add`` requires non-empty ``--why``, writes Markdown, and rejects collisions."""
    store = _init(tmp_path, monkeypatch)

    # Missing --why fails with usage error.
    missing_why = _run("add", "Use dataclasses for internal data")
    assert missing_why.exit_code != 0

    # Empty/whitespace --why fails cleanly.
    empty_why = _run("add", "Use dataclasses for internal data", "--why", "   ")
    assert empty_why.exit_code == 1
    assert "--why" in _text(empty_why)

    # Valid add writes .mementic/rules/<slug>.md with kind: rule.
    res = _ok(
        "add",
        "Use dataclasses for internal data",
        "--why",
        "Zero runtime overhead compared to Pydantic models",
        "--scope",
        "mementic/",
        "-e",
        "tests/",
    )
    out = _text(res)
    assert "Added rule" in out
    assert "use-dataclasses-for-internal-data" in out

    rule_file = tmp_path / ".mementic" / "rules" / "use-dataclasses-for-internal-data.md"
    assert rule_file.is_file()
    rule = store.get_rule("use-dataclasses-for-internal-data", include_archived=False)
    assert rule is not None
    assert rule.kind == "rule"
    assert rule.statement == "Use dataclasses for internal data"
    assert rule.why == "Zero runtime overhead compared to Pydantic models"
    assert rule.scope == ["mementic/", "tests/"]

    # Duplicate active slug fails cleanly instead of auto-replacing.
    dup = _run(
        "add",
        "Use dataclasses for internal data",
        "--why",
        "Different rationale",
    )
    assert dup.exit_code == 1
    assert "already exists" in _text(dup)
    assert "--id" in _text(dup)

    # Explicit --id disambiguates cleanly.
    _ok(
        "add",
        "Use dataclasses for internal data",
        "--why",
        "Different rationale",
        "--id",
        "use-dataclasses-v2",
    )
    assert (tmp_path / ".mementic" / "rules" / "use-dataclasses-v2.md").is_file()

    # Archive slug collision fails with actionable --id hint.
    _ok("deprecate", "use-dataclasses-v2", "-r", "retired")
    archived_collision = _run(
        "add",
        "New rule with archived slug",
        "--why",
        "Testing archive collision",
        "--id",
        "use-dataclasses-v2",
    )
    assert archived_collision.exit_code == 1
    collision_out = _text(archived_collision)
    assert "archive" in collision_out.lower()
    assert "--id" in collision_out

    # Foreign-store path is refused cleanly.
    sibling = tmp_path / "sibling"
    (sibling / ".mementic" / "rules").mkdir(parents=True)
    foreign = _run(
        "add",
        "Foreign scoped rule",
        "--why",
        "Should fail",
        "--scope",
        "sibling/app.py",
    )
    assert foreign.exit_code == 1
    assert "belongs to the rules store at sibling" in _text(foreign)


def test_reject_writes_rejected_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``mementic reject`` requires non-empty ``--why`` and writes ``kind: rejected``."""
    store = _init(tmp_path, monkeypatch)

    # Missing or empty --why fails.
    assert _run("reject", "Add global cache").exit_code != 0
    assert _run("reject", "Add global cache", "--why", "  ").exit_code == 1

    res = _ok(
        "reject",
        "Add --user flag to skill install",
        "--why",
        "User-level skill paths vary across harnesses",
        "--instead",
        "Use mementic skill install --dir <path>",
        "--scope",
        "mementic/cli/skill.py",
        "--id",
        "no-user-flag-on-skill-install",
    )
    out = _text(res)
    assert "no-user-flag-on-skill-install" in out

    rule_file = tmp_path / ".mementic" / "rules" / "no-user-flag-on-skill-install.md"
    assert rule_file.is_file()
    raw = rule_file.read_text(encoding="utf-8")
    assert "kind: rejected" in raw
    assert "## Why" in raw
    assert "## Instead" in raw

    rule = store.get_rule("no-user-flag-on-skill-install", include_archived=False)
    assert rule is not None
    assert rule.kind == "rejected"
    assert rule.statement == "Add --user flag to skill install"
    assert rule.why == "User-level skill paths vary across harnesses"
    assert rule.instead == "Use mementic skill install --dir <path>"
    assert rule.scope == ["mementic/cli/skill.py"]


def test_deprecate_moves_rule_to_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``mementic deprecate`` resolves prefixes, moves files to archive, and drops --replaced-by."""
    store = _init(tmp_path, monkeypatch)
    _ok("add", "Use SQLite graph", "--why", "Old backend", "--id", "use-sqlite-graph")
    _ok("add", "Use legacy logger", "--why", "Old logging", "--id", "use-legacy-logger")

    # --replaced-by is retired.
    retired = _run("deprecate", "use-sqlite-graph", "--replaced-by", "use-legacy-logger")
    assert retired.exit_code == 2

    # Prefix shorter than 3 chars fails cleanly without mutating anything.
    short_ref = _run("deprecate", "us")
    assert short_ref.exit_code == 1
    assert "at least 3 characters" in _text(short_ref)
    assert (tmp_path / ".mementic" / "rules" / "use-sqlite-graph.md").is_file()

    # Multi-ID case-insensitive unique prefix deprecation moves both files to archive.
    res = _ok("deprecate", "USE-SQL", "use-leg", "--reason", "migrated to plain text")
    out = _text(res)
    assert "Deprecated use-sqlite-graph" in out
    assert "Deprecated use-legacy-logger" in out
    assert "2 deprecated" in out

    assert not (tmp_path / ".mementic" / "rules" / "use-sqlite-graph.md").exists()
    assert not (tmp_path / ".mementic" / "rules" / "use-legacy-logger.md").exists()

    archived_sql = store.get_rule("use-sqlite-graph", include_archived=True)
    assert archived_sql is not None
    assert archived_sql.archived is True
    assert archived_sql.deprecated_at is not None
    assert archived_sql.deprecated_reason == "migrated to plain text"

    # Archive collision disambiguates rather than overwriting.
    store.write_rule(
        Rule(
            id="use-sqlite-graph",
            kind="rule",
            statement="Second incarnation",
            why="Test collision",
            created_at="2026-12-24",
        )
    )
    _ok("deprecate", "use-sqlite-graph", "-r", "second retirement")
    archive_files = sorted(p.name for p in (tmp_path / ".mementic" / "archive").glob("*.md"))
    assert "use-sqlite-graph.md" in archive_files
    assert any(
        name.startswith("use-sqlite-graph-") and name != "use-sqlite-graph.md"
        for name in archive_files
    )


def test_init_tracks_mementic_dir_and_syncs_enforcement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mementic init`` creates ``.mementic/rules/``, syncs ``AGENTS.md``, and warns on gitignore."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)

    # Legacy --graph-only flag is retired.
    assert _run("init", "--graph-only").exit_code == 2

    # Plain init creates .mementic/rules/, syncs AGENTS.md, and does NOT create .gitignore.
    first = _ok("init")
    first_out = _text(first)
    assert ".mementic/rules" in first_out
    assert "(created)" in first_out
    assert (tmp_path / ".mementic" / "rules").is_dir()
    assert not (tmp_path / ".gitignore").exists()

    agents_text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert START_MARKER in agents_text
    assert END_MARKER in agents_text
    assert "## Mementic: Required Workflow" in agents_text
    assert "mementic check -c" in agents_text
    assert "uv run mementic" not in agents_text
    template = load_template()
    assert len(template.splitlines()) <= 35
    for token in ("mementic add", "mementic reject", "mementic deprecate"):
        assert token in agents_text

    # Re-running init is idempotent.
    second = _ok("init")
    assert "(already exists)" in _text(second)

    # If .gitignore ignores .mementic/, init warns without mutating .gitignore.
    gitignore = tmp_path / ".gitignore"
    original_gitignore = "# build\n/.mementic/\n"
    gitignore.write_text(original_gitignore, encoding="utf-8")

    warned = _ok("init", "--rules-only")
    warned_out = _text(warned)
    assert "Warning:" in warned_out
    assert ".gitignore" in warned_out
    assert gitignore.read_text(encoding="utf-8") == original_gitignore


def test_status_reports_rules_store_and_gitignore_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mementic status`` reports rule/rejected/archived counts and flags ``.gitignore`` warning."""
    monkeypatch.chdir(tmp_path)

    # Uninitialized directory exits 1 and reports not initialized.
    uninit = _run("status")
    assert uninit.exit_code == 1
    assert "not initialized" in _text(uninit).lower()
    assert "[FAIL]" in _text(uninit)

    # Initialized store with 1 rule, 1 rejected, 1 archived exits 0.
    _ok("init")
    _ok("add", "Active rule", "--why", "Why active", "--id", "active-rule")
    _ok("reject", "Rejected idea", "--why", "Why rejected", "--id", "rejected-idea")
    _ok("add", "Archived rule", "--why", "Why archived", "--id", "archived-rule")
    _ok("deprecate", "archived-rule", "-r", "done")

    healthy = _ok("status")
    healthy_out = _text(healthy)
    assert "1 rules, 1 rejected, 1 archived" in healthy_out
    assert "[OK]" in healthy_out
    assert "[WARN]" not in healthy_out

    # When .gitignore ignores .mementic/, status renders [WARN] and still exits 0.
    (tmp_path / ".gitignore").write_text("/.mementic/\n", encoding="utf-8")
    warned = _ok("status")
    warned_out = _text(warned)
    assert "[WARN]" in warned_out
    assert ".gitignore" in warned_out
    assert "1 rules, 1 rejected, 1 archived" in warned_out


def test_malformed_rule_file_fails_cleanly_in_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Commands exit 1 naming the offending file when a hand-edited rule is malformed."""
    _init(tmp_path, monkeypatch)
    bad_file = tmp_path / ".mementic" / "rules" / "broken.md"
    bad_file.write_text('---\nmementic: "9.9"\nkind: rule\n---\nBad version\n', encoding="utf-8")

    for argv in (["list"], ["query", "bad"], ["query", "stats"], ["status"]):
        result = _run(*argv)
        assert result.exit_code == 1, f"{argv} should fail on malformed rule"
        assert "broken.md" in _text(result)


def test_views_helpers_format_rules_cleanly() -> None:
    """Shared view helpers format rules, rejected alternatives, and ellipsization."""
    assert ellipsize("short", 10) == "short"
    assert ellipsize("abcdefghij", 6) == "abc..."
    assert ellipsize("abcdef", 3) == "abc"

    active = Rule(
        id="use-dc",
        kind="rule",
        statement="Use dataclasses",
        why="Fast and simple",
        created_at="2026-12-24",
    )
    rejected = Rule(
        id="no-singleton",
        kind="rejected",
        statement="Use global singleton",
        why="Hard to test",
        instead="Pass dependencies",
        created_at="2026-12-24",
    )
    assert "Added rule" in rule_add_summary(active, ".mementic/rules/use-dc.md")
    assert "Recorded rejected rule" in rule_add_summary(rejected, ".mementic/rules/no-singleton.md")

    detail = format_rule_detail_cell(rejected)
    assert "REJECTED:" in detail
    assert "Hard to test" in detail
    assert "Pass dependencies" in detail


def test_status_warns_on_stale_scope_without_failing_or_mutating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mementic status warns on missing active scope paths, exits 0, and never mutates .mementic/."""
    monkeypatch.chdir(tmp_path)
    _ok("init")
    _ok(
        "add",
        "Validate deleted module",
        "--why",
        "Keep boundaries clean",
        "--scope",
        "src/removed.py",
        "--id",
        "stale-scope-rule",
    )

    mementic_dir = tmp_path / ".mementic"
    before = {
        path.relative_to(mementic_dir).as_posix(): path.read_bytes()
        for path in sorted(mementic_dir.rglob("*"))
        if path.is_file()
    }

    result = _ok("status")
    out = _text(result)

    assert "[WARN]" in out
    assert "Scopes" in out
    assert "stale-scope-rule: src/removed.py" in out
    assert "3/4 checks passed" in out

    after = {
        path.relative_to(mementic_dir).as_posix(): path.read_bytes()
        for path in sorted(mementic_dir.rglob("*"))
        if path.is_file()
    }
    assert after == before


def test_init_target_claude_md_and_nested_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mementic init --target syncs CLAUDE.md or nested paths, and status accepts CLAUDE.md."""
    monkeypatch.chdir(tmp_path)

    claude_res = _ok("init", "--target", "CLAUDE.md")
    assert "CLAUDE.md" in _text(claude_res)
    assert not (tmp_path / "AGENTS.md").exists()
    claude_text = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert START_MARKER in claude_text
    assert END_MARKER in claude_text

    status_res = _ok("status")
    status_out = _text(status_res)
    assert "[OK]" in status_out
    assert "Enforcement section found in CLAUDE.md." in status_out

    nested_res = _ok("init", "--target", ".cursor/rules/mementic.mdc")
    assert ".cursor/rules/mementic.mdc" in _text(nested_res)
    nested_file = tmp_path / ".cursor" / "rules" / "mementic.mdc"
    assert nested_file.is_file()
    assert START_MARKER in nested_file.read_text(encoding="utf-8")

    rerun_res = _ok("init", "--target", ".cursor/rules/mementic.mdc")
    assert "already up to date" in _text(rerun_res)

    abs_target = tmp_path / "custom" / "ABS.md"
    abs_res = _ok("init", "--target", str(abs_target))
    assert "custom/ABS.md" in _text(abs_res)
    assert START_MARKER in abs_target.read_text(encoding="utf-8")

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    tilde_res = _ok("init", "--target", "~/agent-rules/CLAUDE.md")
    assert "agent-rules/CLAUDE.md" in _text(tilde_res)
    tilde_file = fake_home / "agent-rules" / "CLAUDE.md"
    assert tilde_file.is_file()
    assert START_MARKER in tilde_file.read_text(encoding="utf-8")


def test_init_target_and_rules_only_are_mutually_exclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invalid --target values or pairing with --rules-only exit 1 before creating .mementic."""
    monkeypatch.chdir(tmp_path)
    existing_dir = tmp_path / "docs"
    existing_dir.mkdir()

    for argv in (
        ["init", "--target", "CLAUDE.md", "--rules-only"],
        ["init", "--target", "AGENTS.md", "--rules-only"],
        ["init", "--target", "   "],
        ["init", "--target", "."],
        ["init", "--target", "docs"],
    ):
        result = _run(*argv)
        assert result.exit_code == 1, f"{argv} should exit 1"
        assert "Error:" in _text(result)
        assert not (tmp_path / ".mementic").exists()
        assert not (tmp_path / "CLAUDE.md").exists()
        assert not (tmp_path / "AGENTS.md").exists()


def test_status_warns_without_failing_when_instructions_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mementic status exits 0 with [WARN] when neither AGENTS.md nor CLAUDE.md has markers."""
    monkeypatch.chdir(tmp_path)
    _ok("init", "--rules-only")

    result = _ok("status")
    output = _text(result)
    assert "[WARN]" in output
    assert "[FAIL]" not in output
    assert "AGENTS.md or CLAUDE.md" in output
