"""End-to-end CLI tests for ``mementic skill``."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.inject import load_skill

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
    target = bare_dir / ".agents" / "skills" / "mementic-extract" / "SKILL.md"
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == load_skill("mementic-extract")
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()

    output = _strip_ansi(result.stdout)
    assert "Mementic skills" in output
    assert ".agents/skills/mementic-extract/SKILL.md" in output
    assert bare_dir.as_posix() not in output


def test_skill_install_is_idempotent(bare_dir: Path) -> None:
    """Running install a second time reports up to date and preserves file bytes."""
    first = _run("skill", "install")
    assert first.exit_code == 0, first.output
    target = bare_dir / ".agents" / "skills" / "mementic-extract" / "SKILL.md"
    before_bytes = target.read_bytes()

    second = _run("skill", "install")

    assert second.exit_code == 0, second.output
    assert "Already up to date" in _strip_ansi(second.stdout)
    assert target.read_bytes() == before_bytes


def test_skill_commands_do_not_mutate_existing_graph(bare_dir: Path) -> None:
    """Neither skill install nor skill show modifies .mementic/rules/ or AGENTS.md."""
    init_result = _run("init")
    assert init_result.exit_code == 0, init_result.output
    rules_dir = bare_dir / ".mementic" / "rules"
    agents_md = bare_dir / "AGENTS.md"
    rules_before = sorted(p.name for p in rules_dir.iterdir())
    agents_before = agents_md.read_bytes()

    install_result = _run("skill", "install")
    show_result = _run("skill", "show")

    assert install_result.exit_code == 0, install_result.output
    assert show_result.exit_code == 0, show_result.output
    assert sorted(p.name for p in rules_dir.iterdir()) == rules_before
    assert agents_md.read_bytes() == agents_before


@pytest.mark.parametrize("raw_dir", [".claude/skills", "./sub/../.claude/skills"])
def test_skill_install_relative_dir(bare_dir: Path, raw_dir: str) -> None:
    """Relative --dir values normalize cleanly and display relative to CWD."""
    result = _run("skill", "install", "-d", raw_dir)

    assert result.exit_code == 0, result.output
    target = bare_dir / ".claude" / "skills" / "mementic-extract" / "SKILL.md"
    assert target.is_file()
    output = _strip_ansi(result.stdout)
    assert ".claude/skills/mementic-extract/SKILL.md" in output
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
    target = normalized / "mementic-extract" / "SKILL.md"
    assert target.is_file()
    output = _strip_ansi(result.stdout)
    assert f"{normalized.as_posix()}/mementic-extract/SKILL.md" in output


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
    target = home_dir / ".claude" / "skills" / "mementic-extract" / "SKILL.md"
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == load_skill("mementic-extract")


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


@pytest.mark.parametrize(
    "args",
    [("skill", "show"), ("skill", "show", "mementic-extract")],
    ids=["default-name", "explicit-name"],
)
def test_skill_show_outputs_raw_skill_byte_for_byte(bare_dir: Path, args: tuple[str, ...]) -> None:
    """skill show prints raw SKILL.md to stdout with no ANSI framing or graph setup."""
    result = _run(*args)

    assert result.exit_code == 0, result.stderr
    assert result.stdout == load_skill("mementic-extract")
    assert "\x1b[" not in result.stdout
    assert result.stderr == ""
    assert not (bare_dir / ".mementic").exists()
    assert not (bare_dir / "AGENTS.md").exists()


def test_skill_show_unknown_name_exits_2_naming_available(bare_dir: Path) -> None:
    """Unknown skill names exit 2 with an actionable error listing available skills."""
    result = _run("skill", "show", "unknown-skill")

    assert result.exit_code == 2
    assert result.stdout == ""
    assert "unknown-skill" in result.stderr
    assert "mementic-extract" in result.stderr


def test_skill_help_lists_subcommands() -> None:
    """mementic skill --help documents both install and show subcommands."""
    result = _run("skill", "--help")

    assert result.exit_code == 0, result.output
    output = _strip_ansi(result.stdout)
    assert "install" in output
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


def test_bundled_extract_skill_uses_unified_rule_cli() -> None:
    """Bundled mementic-extract skill targets .mementic/rules/ and the unified Rule CLI."""
    skill = load_skill("mementic-extract")

    for expected in (
        ".mementic/rules/",
        "mementic list -n 0 -c",
        "mementic add",
        "mementic reject",
        "mementic deprecate",
        "--scope",
        "-e",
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
