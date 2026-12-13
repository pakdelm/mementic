"""CLI tests for unique slug-prefix resolution across deprecate, history, and add constraint."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.store import MementicStore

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


def _init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a graph-only project rooted at ``tmp_path`` and chdir into it."""
    monkeypatch.chdir(tmp_path)
    _ok("init", "--graph-only")
    return tmp_path / ".mementic" / "graph.db"


def test_deprecate_accepts_case_insensitive_prefix_and_replaced_by_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _init(tmp_path, monkeypatch)
    _ok("add", "decision", "Use SQLite", "-r", "Simple embedded store")
    _ok("add", "decision", "Use PostgreSQL", "-r", "Multi-writer scale")

    result = _ok("deprecate", "USE-SQL", "--replaced-by", "use-post", "-r", "migrated")

    out = _text(result)
    assert "Deprecated use-sqlite (superseded by use-postgresql): migrated" in out
    with MementicStore(db_path=db_path) as store:
        assert store.is_deprecated("decision", "use-sqlite") is True
        records = store.get_deprecations_for_entry("decision", "use-sqlite")
        assert len(records) == 1
        assert records[0]["replaced_by"] == "use-postgresql"


def test_deprecate_ambiguous_multi_id_exits_one_lists_candidates_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _init(tmp_path, monkeypatch)
    _ok("add", "decision", "Keep Me", "-r", "Should remain live")
    _ok("add", "decision", "Use SQLite", "-r", "Decision entry")
    _ok("add", "constraint", "[tag] SQLite WAL mode", "--id", "use-sqlite-wal")

    result = _run("deprecate", "keep-", "use-sql", "-r", "cleanup")

    assert result.exit_code == 1
    out = _text(result)
    assert "Error: ambiguous ID prefix 'use-sql' matches 2 entries:" in out
    assert "decision  use-sqlite  Use SQLite" in out
    assert "constraint  use-sqlite-wal  [tag] SQLite WAL mode" in out
    assert r"\[tag]" not in out
    with MementicStore(db_path=db_path) as store:
        assert store.is_deprecated("decision", "keep-me") is False
        assert store.get_all_deprecations() == []


def test_history_resolves_unique_prefix_and_fails_on_ambiguous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    _ok("add", "decision", "Use Legacy Auth", "-r", "Old auth")
    _ok("add", "decision", "Use PostgreSQL", "-r", "Target DB")
    _ok("deprecate", "use-legacy-auth", "--replaced-by", "use-postgresql", "-r", "migrated")
    _ok("add", "decision", "Use SQLite", "-r", "Embedded DB")
    _ok("add", "decision", "Use SQLite WAL", "-r", "Concurrent reads")

    resolved = _ok("history", "USE-LEG")
    resolved_out = _text(resolved)
    assert "History: use-legacy-auth" in resolved_out
    assert "use-legacy-auth -> use-postgresql" in resolved_out
    assert "migrated" in resolved_out

    ambiguous = _run("history", "use-sql")
    assert ambiguous.exit_code == 1
    ambiguous_out = _text(ambiguous)
    assert "Error: ambiguous ID prefix 'use-sql' matches 2 entries:" in ambiguous_out
    assert "decision  use-sqlite  Use SQLite" in ambiguous_out
    assert "decision  use-sqlite-wal  Use SQLite WAL" in ambiguous_out

    missing = _ok("history", "no-such-prefix")
    assert "No deprecation history for 'no-such-prefix'." in _text(missing)


def test_add_constraint_decision_id_prefix_and_ambiguous_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _init(tmp_path, monkeypatch)
    _ok("add", "decision", "Enforce Auth", "-r", "Auth decision")
    _ok("add", "constraint", "Enforce Auth Rule", "--id", "enforce-auth-rule")
    _ok("add", "decision", "Use SQLite", "-r", "SQLite decision")
    _ok("add", "decision", "Use SQLite WAL", "-r", "WAL decision")

    _ok("add", "constraint", "Tokens must expire", "--decision-id", "ENF")
    with MementicStore(db_path=db_path) as store:
        stored = store.get_constraint("tokens-must-expire")
        assert stored is not None
        assert stored.enforced_by == "enforce-auth"

    ambiguous = _run("add", "constraint", "Use WAL mode", "--decision-id", "use-sql")
    assert ambiguous.exit_code == 1
    ambiguous_out = _text(ambiguous)
    assert "Error: ambiguous ID prefix 'use-sql' matches 2 entries:" in ambiguous_out
    assert "decision  use-sqlite  Use SQLite" in ambiguous_out
    assert "decision  use-sqlite-wal  Use SQLite WAL" in ambiguous_out
    with MementicStore(db_path=db_path) as store:
        assert store.get_constraint("use-wal-mode") is None
