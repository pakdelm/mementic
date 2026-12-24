"""CLI tests for unique slug-prefix resolution across deprecate and history."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.store import RuleStore

runner = CliRunner()

_CONSOLE_ENV = {"COLUMNS": "160"}


def _strip_ansi(text: str) -> str:
    """Strip ANSI escape sequences so assertions are platform-agnostic."""
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)


def _text(result: Result) -> str:
    """Return combined, ANSI-stripped stdout+stderr of a CLI invocation."""
    streams = [result.output]
    try:
        streams.append(result.stderr)
    except ValueError:
        pass
    return _strip_ansi("\n".join(streams))


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force rich's render width to 160 so panels never ellipsize assertions."""
    monkeypatch.setattr("mementic.console.console._width", 160)


def _run(*args: str) -> Result:
    """Invoke the CLI app with the given argument vector."""
    return runner.invoke(app, list(args), env=_CONSOLE_ENV)


def _ok(*args: str) -> Result:
    """Invoke the CLI app, asserting a zero exit code."""
    result = _run(*args)
    assert result.exit_code == 0, f"command {list(args)} failed:\n{_text(result)}"
    return result


def _init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RuleStore:
    """Create a rules-only project rooted at ``tmp_path`` and chdir into it."""
    monkeypatch.chdir(tmp_path)
    _ok("init", "--rules-only")
    return RuleStore(tmp_path / ".mementic" / "rules", tmp_path / ".mementic" / "archive")


def test_deprecate_accepts_case_insensitive_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init(tmp_path, monkeypatch)
    _ok("add", "Use SQLite", "--why", "Simple embedded store")
    _ok("add", "Use PostgreSQL", "--why", "Multi-writer scale")

    result = _ok("deprecate", "USE-SQL", "-r", "migrated")

    out = _text(result)
    assert "Deprecated use-sqlite" in out
    assert "migrated" in out
    assert store.get_rule("use-sqlite", include_archived=False) is None
    archived = store.get_rule("use-sqlite", include_archived=True)
    assert archived is not None
    assert archived.archived is True
    assert archived.deprecated_reason == "migrated"


def test_deprecate_ambiguous_multi_id_exits_one_lists_candidates_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init(tmp_path, monkeypatch)
    _ok("add", "Keep Me", "--why", "Should remain live")
    _ok("add", "Use SQLite", "--why", "Embedded DB")
    _ok("reject", "[tag] SQLite WAL mode", "--why", "Not needed", "--id", "use-sqlite-wal")

    result = _run("deprecate", "keep-", "use-sql", "-r", "cleanup")

    assert result.exit_code == 1
    out = _text(result)
    assert "Error: ambiguous ID prefix 'use-sql' matches 2 entries:" in out
    assert "rule  use-sqlite  Use SQLite" in out
    assert "rejected  use-sqlite-wal  [tag] SQLite WAL mode" in out
    assert r"\[tag]" not in out
    assert store.get_rule("keep-me", include_archived=False) is not None
    assert store.list_rules(archived=True) == []


def test_history_resolves_unique_prefix_and_fails_on_ambiguous_or_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    _ok("add", "Use Legacy Auth", "--why", "Old auth")
    _ok("deprecate", "use-legacy-auth", "-r", "migrated")
    _ok("add", "Use SQLite", "--why", "Embedded DB")
    _ok("add", "Use SQLite WAL", "--why", "Concurrent reads")

    resolved = _ok("history", "USE-LEG")
    resolved_out = _text(resolved)
    assert "History: use-legacy-auth" in resolved_out
    assert "archived" in resolved_out
    assert "migrated" in resolved_out

    ambiguous = _run("history", "use-sql")
    assert ambiguous.exit_code == 1
    ambiguous_out = _text(ambiguous)
    assert "Error: ambiguous ID prefix 'use-sql' matches 2 entries:" in ambiguous_out
    assert "rule  use-sqlite  Use SQLite" in ambiguous_out
    assert "rule  use-sqlite-wal  Use SQLite WAL" in ambiguous_out

    missing = _run("history", "no-such-prefix")
    assert missing.exit_code == 1
    assert "not found" in _text(missing)
