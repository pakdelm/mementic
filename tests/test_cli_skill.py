"""End-to-end CLI tests for ``mementic skill``."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

import mementic.cli.skill as skill_mod
from mementic.cli import app
from mementic.inject import list_bundled_skills, load_skill

_CONSOLE_WIDTH: int = 240
_CONSOLE_ENV: dict[str, str] = {"COLUMNS": str(_CONSOLE_WIDTH)}

runner = CliRunner()


def _strip_ansi(value: str) -> str:
    """Strip ANSI escape sequences so assertions are platform-agnostic."""
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", value)


def _run(*args: str) -> Result:
    """Invoke the CLI app with a wide terminal environment."""
    return runner.invoke(app, list(args), env=_CONSOLE_ENV)


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin Rich console width so long paths never wrap inside panels."""
    monkeypatch.setattr("mementic.console.console._width", _CONSOLE_WIDTH)


@pytest.fixture()
def bare_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated empty directory with no graph or AGENTS.md."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_skill_install_default_creates_skill_without_graph(bare_dir: Path) -> None:
    """Default install writes .agents/skills without requiring or creating graph state."""
    result = _run("skill", "install")

    assert result.exit_code == 0, result.output
    target = bare_dir / ".agents" / "skills" / "mementic-extract-repo" / "SKILL.md"
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == load_skill("mementic-extract-repo")
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()

    output = _strip_ansi(result.stdout)
    assert "Mementic skills" in output
    assert ".agents/skills/mementic-extract-repo/SKILL.md" in output
    assert bare_dir.as_posix() not in output


def test_skill_install_default_creates_all_bundled_skills_without_graph(bare_dir: Path) -> None:
    """Default install writes all bundled skills without graph state."""
    result = _run("skill", "install")

    assert result.exit_code == 0, result.output
    expected_names = ["mementic-extract-repo", "mementic-extract-session", "mementic-verify"]
    output = _strip_ansi(result.stdout)
    for name in expected_names:
        target = bare_dir / ".agents" / "skills" / name / "SKILL.md"
        assert target.is_file()
        assert target.read_text(encoding="utf-8") == load_skill(name)
        assert f".agents/skills/{name}/SKILL.md" in output
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()


def test_skill_install_is_idempotent(bare_dir: Path) -> None:
    """Running install a second time reports up to date and preserves file bytes."""
    first = _run("skill", "install")
    assert first.exit_code == 0, first.output
    target = bare_dir / ".agents" / "skills" / "mementic-extract-repo" / "SKILL.md"
    before_bytes = target.read_bytes()

    second = _run("skill", "install")

    assert second.exit_code == 0, second.output
    assert "Already up to date" in _strip_ansi(second.stdout)
    assert target.read_bytes() == before_bytes


def test_skill_commands_do_not_mutate_existing_graph(bare_dir: Path) -> None:
    """Neither skill install, skill list, nor skill show modifies .mementic/rules/ or AGENTS.md."""
    init_result = _run("init")
    assert init_result.exit_code == 0, init_result.output
    rules_dir = bare_dir / ".mementic" / "rules"
    agents_md = bare_dir / "AGENTS.md"
    rules_before = sorted(p.name for p in rules_dir.iterdir())
    agents_before = agents_md.read_bytes()
    first_skill = list_bundled_skills()[0]

    install_result = _run("skill", "install")
    list_result = _run("skill", "list")
    show_named_result = _run("skill", "show", first_skill)

    assert install_result.exit_code == 0, install_result.output
    assert list_result.exit_code == 0, list_result.stderr
    assert show_named_result.exit_code == 0, show_named_result.stderr
    assert sorted(p.name for p in rules_dir.iterdir()) == rules_before
    assert agents_md.read_bytes() == agents_before


@pytest.mark.parametrize("raw_dir", [".claude/skills", "./sub/../.claude/skills"])
def test_skill_install_relative_dir(bare_dir: Path, raw_dir: str) -> None:
    """Relative --dir values normalize cleanly and display relative to CWD."""
    result = _run("skill", "install", "-d", raw_dir)

    assert result.exit_code == 0, result.output
    target = bare_dir / ".claude" / "skills" / "mementic-extract-repo" / "SKILL.md"
    assert target.is_file()
    output = _strip_ansi(result.stdout)
    assert ".claude/skills/mementic-extract-repo/SKILL.md" in output
    assert bare_dir.as_posix() not in output


def test_skill_install_absolute_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Absolute --dir outside CWD writes there and displays its normalized POSIX path."""
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    external = tmp_path / "external" / "nested" / ".." / "skills"

    result = _run("skill", "install", "--dir", str(external))

    assert result.exit_code == 0, result.output
    normalized = Path(os.path.normpath(str(external)))
    target = normalized / "mementic-extract-repo" / "SKILL.md"
    assert target.is_file()
    output = _strip_ansi(result.stdout)
    assert f"{normalized.as_posix()}/mementic-extract-repo/SKILL.md" in output


def test_skill_install_expands_tilde(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tilde-prefixed --dir expands against the user's home directory."""
    project = tmp_path / "project"
    home_dir = tmp_path / "home"
    project.mkdir()
    home_dir.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("USERPROFILE", str(home_dir))

    result = _run("skill", "install", "-d", "~/.claude/skills")

    assert result.exit_code == 0, result.output
    target = home_dir / ".claude" / "skills" / "mementic-extract-repo" / "SKILL.md"
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == load_skill("mementic-extract-repo")


@pytest.mark.parametrize("raw_dir", ["", "   ", "\t"])
def test_skill_install_rejects_empty_dir(bare_dir: Path, raw_dir: str) -> None:
    """Empty or whitespace-only --dir values fail with exit code 2 on stderr."""
    result = _run("skill", "install", "-d", raw_dir)

    assert result.exit_code == 2
    assert "Error" in result.stderr
    assert "--dir" in result.stderr
    assert not (bare_dir / ".agents").exists()


def test_skill_install_warns_inside_panel_on_oserror(
    bare_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filesystem write failures exit 0 and surface the warning inside the panel."""

    def fail(path: Path, content: str) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail)

    result = _run("skill", "install")

    assert result.exit_code == 0, result.output
    output = _strip_ansi(result.stdout)
    assert "Mementic skills" in output
    assert "Warning:" in output


def test_skill_list_lists_available_skills_sorted(bare_dir: Path) -> None:
    """skill list prints bundled skills one per line without creating files."""
    result = _run("skill", "list")

    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == list_bundled_skills()
    assert "\x1b[" not in result.stdout
    assert result.stderr == ""
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()


def test_skill_list_when_empty_prints_nothing(
    bare_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """skill list exits 0 and prints nothing when no bundled skills exist."""
    monkeypatch.setattr("mementic.cli.skill.list_bundled_skills", list)

    result = _run("skill", "list")

    assert result.exit_code == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == ""
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()


def test_skill_show_requires_name(bare_dir: Path) -> None:
    """skill show without NAME exits with usage error code 2."""
    result = _run("skill", "show")

    assert result.exit_code == 2
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()


def test_skill_show_with_name_outputs_raw_skill_byte_for_byte(bare_dir: Path) -> None:
    """skill show <name> prints raw SKILL.md to stdout with no ANSI framing or graph setup."""
    skills = list_bundled_skills()
    assert skills

    for name in skills:
        result = _run("skill", "show", name)

        assert result.exit_code == 0, result.stderr
        assert result.stdout == load_skill(name)
        assert "\x1b[" not in result.stdout
        assert result.stderr == ""
        assert not (bare_dir / ".mementic").exists()
        assert not (bare_dir / "AGENTS.md").exists()


def test_skill_list_and_show_do_not_import_rich() -> None:
    """Neither skill list nor skill show <name> imports Rich or mementic.console."""
    first_skill = list_bundled_skills()[0]
    for argv in (["skill", "list"], ["skill", "show", first_skill]):
        code = (
            "import sys\n"
            "from typer.testing import CliRunner\n"
            "from mementic.cli import app\n"
            f"result = CliRunner().invoke(app, {argv!r})\n"
            "assert result.exit_code == 0, result.stderr\n"
            "assert 'rich' not in sys.modules, 'rich was imported'\n"
            "assert 'mementic.console' not in sys.modules, 'mementic.console was imported'\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, f"{argv}: {result.stderr}"


def test_skill_show_unknown_name_exits_2_naming_available(bare_dir: Path) -> None:
    """Unknown skill names exit 2 with an actionable error listing available skills."""
    result = _run("skill", "show", "unknown-skill")

    assert result.exit_code == 2
    assert result.stdout == ""
    assert "unknown-skill" in result.stderr
    for skill_name in list_bundled_skills():
        assert skill_name in result.stderr
    assert not hasattr(skill_mod, "DEFAULT_SKILL_NAME")


def test_skill_help_lists_subcommands() -> None:
    """mementic skill --help documents install, list, and show subcommands."""
    result = _run("skill", "--help")

    assert result.exit_code == 0, result.output
    output = _strip_ansi(result.stdout)
    assert "install" in output
    assert "list" in output
    assert "show" in output


def test_skill_install_help_documents_dir_examples() -> None:
    """mementic skill install --help documents --dir/-d examples and omits --user."""
    result = _run("skill", "install", "--help")

    assert result.exit_code == 0, result.output
    output = _strip_ansi(result.stdout)
    assert "--dir" in output
    assert "-d" in output
    assert ".claude/skills" in output
    assert "~/.claude/skills" in output
    assert "~/.agents/skills" in output
    assert "--user" not in output


def test_bundled_extract_repo_skill_uses_unified_rule_cli() -> None:
    """Bundled mementic-extract-repo skill targets .mementic/rules/ and the unified Rule CLI."""
    skill = load_skill("mementic-extract-repo")

    assert "# Mementic Extract (Repo)" in skill
    assert "`cd`" not in skill
    assert "cd to" not in skill.lower()

    for expected in (
        ".mementic/rules/",
        "mementic list -n 0 -c",
        "mementic add",
        "mementic reject",
        "mementic deprecate",
        "--scope",
        "-s",
        "rejected",
    ):
        assert expected in skill, f"missing expected instruction {expected!r} in SKILL.md"

    for legacy in (
        "graph.db",
        "Decision",
        "Constraint",
        "add decision",
        "add constraint",
        "list decisions",
        "list constraints",
        "--replaced-by",
        "--decision-id",
        "--decisions",
        "--entity",
        "`-d`",
        "-d ",
        "mementic log",
    ):
        assert legacy not in skill, f"legacy term {legacy!r} still present in SKILL.md"


def test_bundled_extract_session_skill_contract() -> None:
    """Bundled mementic-extract-session skill uses unified CLI and excludes legacy terms."""
    skill = load_skill("mementic-extract-session")

    assert "# Mementic Extract (Session)" in skill
    for expected in (
        ".mementic/rules/",
        "mementic list -n 0 -c",
        "mementic history -c",
        "mementic add",
        "mementic reject",
        "mementic deprecate",
        "mementic status",
        "--why",
        "--instead",
        "--reason",
        "--scope",
        "-s",
    ):
        assert expected in skill, f"missing expected instruction {expected!r} in session SKILL.md"

    for legacy in (
        "graph.db",
        "Decision",
        "Constraint",
        "add decision",
        "add constraint",
        "list decisions",
        "list constraints",
        "--replaced-by",
        "--decision-id",
        "--decisions",
        "--entity",
        "`-d`",
        "-d ",
        "mementic log",
    ):
        assert legacy not in skill, f"legacy term {legacy!r} still present in session SKILL.md"


def test_skill_show_verify_outputs_raw_skill_without_rich(bare_dir: Path) -> None:
    """skill show mementic-verify prints raw SKILL.md without importing Rich or creating files."""
    result = _run("skill", "show", "mementic-verify")

    assert result.exit_code == 0, result.stderr
    assert result.stdout == load_skill("mementic-verify")
    assert "\x1b[" not in result.stdout
    assert result.stderr == ""
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()

    code = (
        "import sys\n"
        "from typer.testing import CliRunner\n"
        "from mementic.cli import app\n"
        "result = CliRunner().invoke(app, ['skill', 'show', 'mementic-verify'])\n"
        "assert result.exit_code == 0, result.stderr\n"
        "assert 'rich' not in sys.modules, 'rich was imported'\n"
        "assert 'mementic.console' not in sys.modules, 'mementic.console was imported'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr


def test_bundled_verify_skill_contract() -> None:
    """Bundled mementic-verify skill defines read-only audit, fallbacks, and compact report."""
    skill = load_skill("mementic-verify")

    assert "# Mementic Verify" in skill
    assert "read-only" in skill.lower()
    assert "nitpick" in skill.lower()

    for expected in (
        "Compliance Report",
        "Why",
        "Instead",
        "scope",
        "origin/main",
        "main",
        "master",
        "--base",
        "git merge-base",
        "0 rules, 0 rejected",
        "[WARN]",
    ):
        assert expected in skill, f"missing expected instruction {expected!r} in verify SKILL.md"

    for legacy in (
        "graph.db",
        "Decision",
        "Constraint",
        "add decision",
        "add constraint",
        "list decisions",
        "list constraints",
        "--replaced-by",
        "--decision-id",
        "--decisions",
        "--entity",
        "`-d`",
        "-d ",
        "mementic log",
        "mcp",
        "regex",
    ):
        assert legacy not in skill, f"legacy term {legacy!r} still present in verify SKILL.md"
