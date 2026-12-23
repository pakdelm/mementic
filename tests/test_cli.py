"""Tests for mementic CLI commands."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Generator
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from mementic.cli import app
from mementic.cli.views import format_successor_cell
from mementic.paths import ProjectPaths
from mementic.store import MementicStore

runner = CliRunner()
_open_stores: list[MementicStore] = []


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force rich's render width to 160 so asserted phrases never wrap."""
    monkeypatch.setattr("mementic.console.console._width", 160)


@pytest.fixture(autouse=True)
def _close_stores() -> Generator[None, None, None]:
    """Close every store created by ``_make_store`` after each test."""
    yield
    while _open_stores:
        _open_stores.pop().close()


def _strip_ansi(text: str) -> str:
    """Strip ANSI escape sequences from CLI output for platform-agnostic assertions.

    Covers SGR sequences (colors, bold, etc.) used by Typer/Rich formatting.
    Does not cover OSC sequences (hyperlinks) or cursor movement — those are
    rare in CLI help output. Use a library like ``strip-ansi`` if this becomes
    a recurring pattern across tests.
    """
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)


def _make_store() -> MementicStore:
    """Build an empty in-memory store (schema v5)."""
    store = MementicStore(db_path=":memory:")
    _open_stores.append(store)
    return store


def _seed_decision(
    store,
    entry_id: str,
    title: str = "Title",
    rationale: str = "...",
    created_at: str = "2024-01-01T00:00:00Z",
    paths: list[str] | None = None,
):
    """Seed one decision with sane defaults."""
    from mementic.models import Decision

    d = Decision(
        id=entry_id,
        title=title,
        rationale=rationale,
        created_at=created_at,
        paths=paths or [],
    )
    store.add_decision(
        entry_id=d.id,
        title=d.title,
        rationale=d.rationale,
        created_at=d.created_at,
        paths=d.paths,
    )
    return d


def _seed_constraint(
    store,
    entry_id: str,
    description: str = "...",
    enforced_by: str = "",
    created_at: str = "2024-01-01T00:00:00Z",
    paths: list[str] | None = None,
):
    """Seed one constraint with sane defaults."""
    from mementic.models import Constraint

    c = Constraint(
        id=entry_id,
        description=description,
        enforced_by=enforced_by,
        created_at=created_at,
        paths=paths or [],
    )
    store.add_constraint(
        entry_id=c.id,
        description=c.description,
        enforced_by=c.enforced_by,
        created_at=c.created_at,
        paths=c.paths,
    )
    return c


class TestListCommand:
    """Tests for mementic list command."""

    def test_list_decisions(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        store = _make_store()
        _seed_decision(store, "use-jwt", title="Use JWT Auth", rationale="Tokens")
        _seed_decision(store, "use-async", title="Use async I/O", rationale="Performance")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "decisions"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "use-jwt" in output
        assert "use-async" in output
        assert "Use JWT Auth" in output

    def test_list_decisions_by_status(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "d-accepted", rationale="...")
        _seed_decision(store, "d-dead", rationale="...")
        store.deprecate("decision", "d-dead")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "decisions", "--status", "deprecated"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "d-dead" in output
        assert "d-accepted" not in output

    def test_list_decisions_dead_entries_show_superseded_by(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "old-way", rationale="...")
        _seed_decision(store, "new-way", created_at="2024-02-01T00:00:00Z")
        store.deprecate("decision", "old-way")  # no successor: replaced_by NULL

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "decisions", "--status", "deprecated"])

        output = _strip_ansi(result.stdout)
        assert "none" in output.lower()
        assert "Superseded" in output

    def test_list_decisions_last_n(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        store = _make_store()
        for i in range(1, 6):
            _seed_decision(store, f"d-{i}", created_at=f"2024-01-{i:02d}T00:00:00Z")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "decisions", "-n", "2"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "d-4" in output
        assert "d-5" in output
        assert "d-1" not in output

    def test_list_constraints(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        store = _make_store()
        _seed_decision(store, "use-jwt")
        _seed_constraint(
            store, "c-stateless", description="Services must be stateless", enforced_by="use-jwt"
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "constraints"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "c-stateless" in output
        assert "Services must be stateless" in output
        assert "via use-jwt" in output

    def test_list_entities_shows_stored_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "d-paths", paths=["src/auth.py", "src/models/user.py"])

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "entities"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "src/auth.py" in output
        assert "src/models/user.py" in output

    def test_list_entities_stale(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        stale_path = str(tmp_path / "does_not_exist.py")
        store = _make_store()
        _seed_decision(store, "d-stale", paths=[stale_path])

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "entities", "--stale"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "does_not_exist.py" in output

    def test_list_decisions_deprecated_shows_split_successors(self) -> None:
        """Deprecated decisions list shows all comma-joined successors without truncation."""
        store = _make_store()
        _seed_decision(store, "old-rule", rationale="Old")
        _seed_decision(store, "first-rule", rationale="First", created_at="2024-02-01T00:00:00Z")
        _seed_decision(store, "second-rule", rationale="Second", created_at="2024-03-01T00:00:00Z")
        store.deprecate("decision", "old-rule", reason="split", replaced_by="first-rule")
        store.deprecate(
            "decision",
            "old-rule",
            reason="split",
            replaced_by="second-rule",
            additional_successor=True,
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["list", "decisions", "--status", "deprecated"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "Superseded By" in output
        assert "first-rule, second-rule" in output


class TestDeprecateCommand:
    """Tests for mementic deprecate command."""

    def test_deprecate_marks_decision_deprecated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "use-old-auth", rationale="Basic session auth")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["deprecate", "use-old-auth"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "Deprecated" in output or "deprecated" in output.lower()
        assert "use-old-auth" in output
        assert [d.id for d in store.get_live_decisions()] == []

    def test_deprecate_with_reason_writes_tombstone_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "use-old-auth", rationale="Basic session auth")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app, ["deprecate", "use-old-auth", "--reason", "Migrated to JWT"]
            )

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "Deprecated" in output
        # Reason lives in the tombstone row, prose is never mutated.
        records = store.get_deprecations_for_entry("decision", "use-old-auth")
        assert len(records) == 1
        assert records[0]["reason"] == "Migrated to JWT"
        d = store.get_decision("use-old-auth")
        assert d is not None and d.rationale == "Basic session auth"

    def test_deprecate_nonexistent_shows_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["deprecate", "nonexistent-id"])

        assert result.exit_code == 1
        output = result.stdout + result.stderr
        assert "not found" in output.lower()

    def test_deprecate_already_deprecated_shows_message(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "already-dep", rationale="Old stuff")
        store.deprecate("decision", "already-dep")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["deprecate", "already-dep"])

        output = result.stdout + result.stderr
        assert "Skipped already-dep: already deprecated" in output

    def test_deprecate_replaced_by_writes_successor(self) -> None:
        store = _make_store()
        _seed_decision(store, "use-old-auth", rationale="Basic session auth")
        _seed_decision(store, "use-new-auth", rationale="Token auth")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["deprecate", "use-old-auth", "--replaced-by", "use-new-auth", "-r", "moved"],
            )

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "Deprecated use-old-auth (superseded by use-new-auth): moved" in output
        records = store.get_deprecations_for_entry("decision", "use-old-auth")
        assert len(records) == 1
        assert records[0]["replaced_by"] == "use-new-auth"

    def test_deprecate_missing_successor_exits_one(self) -> None:
        store = _make_store()
        _seed_decision(store, "use-old-auth", rationale="Basic session auth")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["deprecate", "use-old-auth", "--replaced-by", "ghost"])

        assert result.exit_code == 1
        output = result.stdout + result.stderr
        assert "Error: successor 'ghost' not found" in output
        assert store.is_deprecated("decision", "use-old-auth") is False

    def test_deprecate_repeat_with_second_successor_reports_also_superseded(self) -> None:
        store = _make_store()
        _seed_decision(store, "old-a", rationale="Old A")
        _seed_decision(store, "old-b", rationale="Old B")
        _seed_decision(store, "first-successor", rationale="First")
        _seed_decision(store, "second-successor", rationale="Second")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            runner.invoke(app, ["deprecate", "old-a", "old-b", "--replaced-by", "first-successor"])
            result = runner.invoke(
                app,
                ["deprecate", "old-a", "old-b", "--replaced-by", "second-successor", "-r", "split"],
            )

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "Recorded successor second-successor for old-a: split" in output
        assert "Recorded successor second-successor for old-b: split" in output
        assert "Summary: 2 also superseded" in output

    def test_deprecate_replaced_by_without_reason_ends_with_period(self) -> None:
        """Omitting --reason ends both initial and split successor lines with a period."""
        store = _make_store()
        _seed_decision(store, "old-a", rationale="Old A")
        _seed_decision(store, "first-s", rationale="First")
        _seed_decision(store, "second-s", rationale="Second")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            first = runner.invoke(app, ["deprecate", "old-a", "--replaced-by", "first-s"])
            second = runner.invoke(app, ["deprecate", "old-a", "--replaced-by", "second-s"])

        assert first.exit_code == 0
        assert "Deprecated old-a (superseded by first-s)." in _strip_ansi(first.stdout)
        assert second.exit_code == 0
        assert "Recorded successor second-s for old-a." in _strip_ansi(second.stdout)


class TestHistoryCommand:
    """Tests for the mementic history command."""

    def test_history_with_id_prints_records(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "old-auth", rationale="Basic auth everywhere")
        store.deprecate("decision", "old-auth", reason="insecure")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history", "old-auth"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "old-auth" in output
        assert "insecure" in output

    def test_history_without_id_lists_all_records(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()
        _seed_decision(store, "d1")
        _seed_constraint(store, "c1")
        store.deprecate("decision", "d1", reason="first death")
        store.deprecate("constraint", "c1", reason="second death")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "d1" in output and "c1" in output

    def test_history_transitive_chain_prints_arrows(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Successor chains (x -> y -> z) render as arrows with records."""
        store = _make_store()
        _seed_decision(store, "x", rationale="first", created_at="2024-01-01T00:00:00Z")
        _seed_decision(store, "y", rationale="second", created_at="2024-02-01T00:00:00Z")
        _seed_decision(store, "z", rationale="third", created_at="2024-03-01T00:00:00Z")
        store.deprecate("decision", "x", reason="v1", replaced_by="y")
        store.deprecate("decision", "y", reason="v2", replaced_by="z")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history", "x"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "x -> y -> z" in output
        assert "v1" in output and "v2" in output

    def test_history_empty_store_prints_hint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _make_store()

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history"])

        assert result.exit_code == 0
        assert "No deprecation history" in _strip_ansi(result.stdout)

    def test_history_shows_successor_chain_for_deprecated_entry(self) -> None:
        """A linear successor chain renders root-first as x -> y -> z."""
        store = _make_store()
        _seed_decision(store, "x", rationale="first", created_at="2024-01-01T00:00:00Z")
        _seed_decision(store, "y", rationale="second", created_at="2024-02-01T00:00:00Z")
        _seed_decision(store, "z", rationale="third", created_at="2024-03-01T00:00:00Z")
        store.deprecate("decision", "x", reason="v1", replaced_by="y")
        store.deprecate("decision", "y", reason="v2", replaced_by="z")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history", "x"])

        assert result.exit_code == 0
        assert "x -> y -> z" in _strip_ansi(result.stdout)

    def test_history_split_chain_renders_siblings(self) -> None:
        """Two successors of one entry share one comma-joined trail position."""
        store = _make_store()
        _seed_decision(store, "base", rationale="base", created_at="2024-01-01T00:00:00Z")
        _seed_decision(store, "first", rationale="first", created_at="2024-01-02T00:00:00Z")
        _seed_decision(store, "second", rationale="second", created_at="2024-01-03T00:00:00Z")
        store.deprecate("decision", "base", reason="split", replaced_by="first")
        store.deprecate(
            "decision",
            "base",
            reason="split",
            replaced_by="second",
            additional_successor=True,
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history", "base"])

        assert result.exit_code == 0
        assert "base -> first, second" in _strip_ansi(result.stdout)

    def test_history_split_and_transitive_chain_renders_trail_and_rows(self) -> None:
        """A split plus transitive succession renders both the trail banner and per-edge rows."""
        store = _make_store()
        _seed_decision(store, "a", rationale="A", created_at="2024-01-01T00:00:00Z")
        _seed_decision(store, "b", rationale="B", created_at="2024-01-02T00:00:00Z")
        _seed_decision(store, "c", rationale="C", created_at="2024-01-03T00:00:00Z")
        _seed_decision(store, "d", rationale="D", created_at="2024-01-04T00:00:00Z")
        store.deprecate("decision", "a", reason="r1", replaced_by="b")
        store.deprecate(
            "decision",
            "a",
            reason="r2",
            replaced_by="c",
            additional_successor=True,
        )
        store.deprecate("decision", "b", reason="r3", replaced_by="d")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["history", "a"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "a -> b, c -> d" in output
        rows = [
            [cell for cell in re.split(r"\s{2,}", line.strip("│ ").strip()) if cell]
            for line in output.splitlines()
            if any(reason in line for reason in ("r1", "r2", "r3"))
        ]
        assert [row[1:] for row in rows] == [
            ["a", "b", "r1"],
            ["a", "c", "r2"],
            ["b", "d", "r3"],
        ]


_COMPACT_QUERIES = [
    ["query", "keywords", "auth", "--compact"],
    ["query", "file", "src/auth.py", "--compact"],
]

_COMPACT_QUERIES_SHORT = [
    ["query", "keywords", "auth", "-c"],
    ["query", "file", "src/auth.py", "-c"],
]

_DEFAULT_QUERIES = [
    ["query", "keywords", "auth"],
    ["query", "file", "src/auth.py"],
]

_PANEL_TITLES = {"keywords": "Context pack:", "file": "File history:"}


def _panel_title(args: list[str]) -> str:
    """Return the rich panel title expected for a query invocation."""
    return _PANEL_TITLES[args[1]]


def _seed_query_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Seed an in-memory store whose file binding exists on disk.

    Changes into ``tmp_path`` so the relative ``src/auth.py`` binding is
    live for ``query file``, then returns the store for patching.
    """
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "src" / "auth.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# auth module\n", encoding="utf-8")

    store = _make_store()
    _seed_decision(
        store,
        "use-jwt",
        title="Use JWT Auth",
        rationale="Token-based authentication for APIs",
        paths=["src/auth.py"],
    )
    _seed_constraint(
        store,
        "c-stateless",
        description="Services must be stateless",
        enforced_by="use-jwt",
        paths=["src/auth.py"],
    )
    return store


class TestQueryCompactOutput:
    """Tests for undecorated ``--compact`` query output."""

    @pytest.mark.parametrize("args", _COMPACT_QUERIES)
    def test_compact_output_prints_echo_line_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
    ) -> None:
        """An explicit --compact run emits exactly one [mementic: ...] line."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert _strip_ansi(result.stdout).count("[mementic:") == 1

    @pytest.mark.parametrize("args", _COMPACT_QUERIES)
    def test_compact_output_includes_entity_id(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
    ) -> None:
        """--compact still prints the pack body, not just the echo line."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert "use-jwt" in _strip_ansi(result.stdout)

    @pytest.mark.parametrize("args", _COMPACT_QUERIES)
    def test_compact_output_omits_panel(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
    ) -> None:
        """Undecorated output omits the rich panel entirely."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert _panel_title(args) not in _strip_ansi(result.stdout)

    @pytest.mark.parametrize("args", _COMPACT_QUERIES_SHORT)
    def test_compact_short_alias_matches_long_flag(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
    ) -> None:
        """-c is an alias for --compact on both query commands."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert output.count("[mementic:") == 1
        assert "use-jwt" in output
        assert _panel_title(args) not in output

    @pytest.mark.parametrize("args", _DEFAULT_QUERIES)
    def test_default_output_keeps_panel(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
    ) -> None:
        """Without --compact the rich panel is still rendered."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert _panel_title(args) in _strip_ansi(result.stdout)

    def test_compact_empty_match_omits_matched_entities(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """--compact with no matches keeps the zero-match body but no entities."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["query", "keywords", "zzqxv", "--compact"])
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert output.count("[mementic:") == 1
        assert "[mementic: 0 of 0 constraints, 0 of 0 decisions | zzqxv]" in output
        assert "0 of 1 constraints matched your keywords" in output
        assert "0 of 1 decisions matched your keywords" in output
        assert "use-jwt" not in output
        assert "Context pack:" not in output

    def test_search_output_prints_echo_line_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query search (no --compact flag) still emits one echo line."""
        store = _seed_query_store(tmp_path, monkeypatch)
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["query", "search", "stateless"])
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert _strip_ansi(result.stdout).count("[mementic:") == 1


class TestQueryMissingPaths:
    """Tests for missing-path survival and (missing) annotation in CLI queries."""

    @staticmethod
    def _seed_missing_path_store(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> tuple[MementicStore, ProjectPaths]:
        monkeypatch.chdir(tmp_path)
        live_file = tmp_path / "src" / "live.py"
        live_file.parent.mkdir(parents=True, exist_ok=True)
        live_file.write_text("# live\n", encoding="utf-8")

        old_stamp = (datetime.now(UTC) - timedelta(hours=30)).isoformat()
        store = _make_store()
        _seed_decision(
            store,
            "d-missing",
            title="Zephyr missing decision",
            rationale="Keep missing-bound decisions visible",
            created_at=old_stamp,
            paths=["src/gone_d.py"],
        )
        _seed_constraint(
            store,
            "c-missing",
            description="Zephyr missing constraint",
            created_at=old_stamp,
            paths=["src/gone_c.py"],
        )
        _seed_constraint(
            store,
            "c-mixed",
            description="Zephyr mixed constraint",
            created_at=old_stamp,
            paths=["src/live.py", "src/gone_mixed.py"],
        )
        _seed_constraint(
            store,
            "c-pathless",
            description="Zephyr pathless constraint",
            created_at=old_stamp,
            paths=[],
        )
        _seed_decision(
            store,
            "d-deprecated",
            title="Zephyr deprecated decision",
            rationale="Superseded rule",
            created_at=old_stamp,
            paths=["src/gone_dep.py"],
        )
        _seed_constraint(
            store,
            "c-deprecated",
            description="Zephyr deprecated constraint",
            created_at=old_stamp,
            paths=["src/gone_dep.py"],
        )
        store.deprecate("decision", "d-deprecated")
        store.deprecate("constraint", "c-deprecated")
        return store, ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

    def test_query_compact_returns_missing_path_entries_with_annotation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query -c returns old missing-bound entries with (missing) and omits deprecated."""
        store, paths = self._seed_missing_path_store(tmp_path, monkeypatch)
        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            result = runner.invoke(app, ["query", "-c", "zephyr"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert "d-missing" in output
        assert "c-missing" in output
        assert "c-mixed" in output
        assert "c-pathless" in output
        assert "affects: src/gone_d.py (missing)" in output
        assert "bound: src/gone_c.py (missing)" in output
        assert "bound: src/live.py, src/gone_mixed.py (missing)" in output
        assert "d-deprecated" not in output
        assert "c-deprecated" not in output

    def test_query_keywords_compact_returns_missing_path_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query keywords -c returns missing-bound entries with (missing) and omits deprecated."""
        store, paths = self._seed_missing_path_store(tmp_path, monkeypatch)
        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            result = runner.invoke(app, ["query", "keywords", "zephyr", "-c"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert "d-missing" in output
        assert "c-missing" in output
        assert "bound: src/gone_c.py (missing)" in output
        assert "affects: src/gone_d.py (missing)" in output
        assert "d-deprecated" not in output
        assert "c-deprecated" not in output

    def test_query_keywords_panel_renders_missing_path_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Default query keywords panel includes missing-bound entries and (missing) markers."""
        store, paths = self._seed_missing_path_store(tmp_path, monkeypatch)
        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            result = runner.invoke(app, ["query", "keywords", "zephyr"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert "Context pack:" in output
        assert "d-missing" in output
        assert "c-missing" in output
        assert "(missing)" in output
        assert "d-deprecated" not in output
        assert "c-deprecated" not in output


class TestQueryFile:
    """Tests for ``mementic query file`` text and compact output."""

    def test_query_file_matches_ancestor_directories_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query file matches ancestor directory bindings once without sibling leak."""
        monkeypatch.chdir(tmp_path)
        login = tmp_path / "src" / "auth" / "login.py"
        login.parent.mkdir(parents=True)
        login.write_text("x = 1\n", encoding="utf-8")
        sibling = tmp_path / "src" / "authx.py"
        sibling.write_text("x = 1\n", encoding="utf-8")

        store = _make_store()
        _seed_constraint(
            store,
            "c-src",
            description="Src boundary",
            paths=["src"],
        )
        _seed_constraint(
            store,
            "c-auth-slash",
            description="Auth slash boundary",
            paths=["src/auth/"],
        )
        _seed_constraint(
            store,
            "c-multi",
            description="Multi ancestor constraint",
            paths=["src", "src/auth"],
        )
        _seed_constraint(
            store,
            "c-sibling",
            description="Sibling authx constraint",
            paths=["src/authx.py"],
        )
        _seed_decision(
            store,
            "d-auth-slash",
            title="Auth Slash Decision",
            rationale="Auth rules",
            paths=["src/auth/"],
        )
        _seed_decision(
            store,
            "d-multi",
            title="Multi Ancestor Decision",
            rationale="Shared across src and auth",
            paths=["src", "src/auth"],
        )
        _seed_decision(
            store,
            "d-sibling",
            title="Sibling Authx Decision",
            rationale="Only for authx",
            paths=["src/authx.py"],
        )
        paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            login_result = runner.invoke(app, ["query", "file", "src/auth/login.py", "-c"])
            sibling_result = runner.invoke(app, ["query", "file", "src/authx.py", "-c"])

        assert login_result.exit_code == 0, f"stderr: {login_result.stderr}"
        login_out = _strip_ansi(login_result.stdout)
        assert "[mementic: 3 constraints, 2 decisions | src/auth/login.py]" in login_out
        assert login_out.count("#c-src") == 1
        assert login_out.count("#c-auth-slash") == 1
        assert login_out.count("#c-multi") == 1
        assert "#c-sibling" not in login_out
        assert login_out.count("(#d-auth-slash)") == 1
        assert login_out.count("(#d-multi)") == 1
        assert "(#d-sibling)" not in login_out

        assert sibling_result.exit_code == 0, f"stderr: {sibling_result.stderr}"
        sibling_out = _strip_ansi(sibling_result.stdout)
        assert "[mementic: 3 constraints, 2 decisions | src/authx.py]" in sibling_out
        assert "#c-auth-slash" not in sibling_out
        assert "(#d-auth-slash)" not in sibling_out
        assert "#c-sibling" in sibling_out
        assert "(#d-sibling)" in sibling_out


class TestQueryFilePrefixAndLiveness:
    """Tests for ``mementic query file`` prefix matching and path liveness."""

    def test_query_file_prefix_opt_in(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query file matches exactly by default; --prefix opts into prefixes."""
        monkeypatch.chdir(tmp_path)
        # The matched file must exist on disk: dead paths are filtered by a
        # filesystem check at read time.
        target = tmp_path / "src" / "io" / "handlers.py"
        target.parent.mkdir(parents=True)
        target.write_text("x = 1", encoding="utf-8")

        store = _make_store()
        _seed_decision(
            store, "io-decision", rationale="Async I/O everywhere", paths=["src/io/handlers.py"]
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            exact = runner.invoke(app, ["query", "file", "src/io/", "-c"])
            prefixed = runner.invoke(app, ["query", "file", "src/io/", "--prefix", "-c"])

        assert exact.exit_code == 0, f"stderr: {exact.stderr}"
        exact_out = _strip_ansi(exact.stdout)
        assert "[mementic: 0 constraints, 0 decisions | src/io]" in exact_out
        assert "(#io-decision)" not in exact_out

        assert prefixed.exit_code == 0, f"stderr: {prefixed.stderr}"
        prefixed_out = _strip_ansi(prefixed.stdout)
        assert "[mementic: 0 constraints, 1 decisions | src/io/]" in prefixed_out
        assert "(#io-decision)" in prefixed_out

    def test_query_file_dead_paths_filtered_by_filesystem_check(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Paths whose files no longer exist are dropped lazily at read time."""
        monkeypatch.chdir(tmp_path)
        ghost = "ghost.py"
        alive = tmp_path / "alive.py"
        alive.write_text("x = 1", encoding="utf-8")

        store = _make_store()
        _seed_decision(store, "ghost-only", rationale="Only a dead binding", paths=[ghost])
        _seed_decision(
            store,
            "mixed",
            rationale="Dead and live bindings",
            created_at="2024-02-01T00:00:00Z",
            paths=[ghost, "alive.py"],
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["query", "file", ghost, "-c"])
            mixed = runner.invoke(app, ["query", "file", "alive.py", "-c"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        result_out = _strip_ansi(result.stdout)
        assert "[mementic: 0 constraints, 0 decisions | ghost.py]" in result_out
        assert "(#ghost-only)" not in result_out

        assert mixed.exit_code == 0, f"stderr: {mixed.stderr}"
        mixed_out = _strip_ansi(mixed.stdout)
        assert "[mementic: 0 constraints, 1 decisions | alive.py]" in mixed_out
        assert "(#mixed)" in mixed_out


class TestDeprecateMultiId:
    """Tests for `mementic deprecate` with multiple IDs."""

    def test_deprecate_multiple_ids(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """deprecate with multiple IDs deprecates all and reports count."""
        store = _make_store()
        _seed_decision(store, "dec-1", rationale="First decision")
        _seed_decision(store, "dec-2", rationale="Second decision")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["deprecate", "dec-1", "dec-2"])

        assert result.exit_code == 0
        output = _strip_ansi(result.stdout)
        assert "Deprecated dec-1." in output
        assert "Deprecated dec-2." in output
        assert "Summary: 2 deprecated" in output
        assert store.get_live_decisions() == []

    def test_deprecate_mixed_valid_and_invalid(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """deprecate with mixed valid/invalid IDs reports count for each."""
        store = _make_store()
        _seed_decision(store, "dec-valid", rationale="A valid decision")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["deprecate", "dec-valid", "nonexistent"])

        assert result.exit_code == 1  # errors → exit code 1
        output = _strip_ansi(result.stdout)
        assert "Error: nonexistent not found" in _strip_ansi(result.stderr)
        assert "Deprecated dec-valid." in output
        assert "Summary: 1 deprecated, 1 not found" in output


class TestAddDecisionAutoResolve:
    """Tests for `mementic add decision` auto-resolve rules."""

    def test_new_slug_accepted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A decision with a new slug is accepted and stored."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "decision", "Use JWT Auth", "--rationale", "Token-based auth for APIs"],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        d = store.get_decision("use-jwt-auth")
        assert d is not None
        assert {x.id for x in store.get_live_decisions()} == {"use-jwt-auth"}

    def test_duplicate_skipped(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Same slug + same rationale (>=80% overlap) is skipped as duplicate."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        _seed_decision(
            store,
            "use-jwt-auth",
            title="Use JWT Auth",
            rationale="Token-based authentication for APIs",
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                [
                    "add",
                    "decision",
                    "Use JWT Auth",
                    "--rationale",
                    "Token-based authentication for APIs",
                ],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout + result.stderr)
        assert "skipped" in output.lower()
        # Original entry unchanged — still the earlier timestamp
        d = store.get_decision("use-jwt-auth")
        assert d is not None and d.created_at == "2024-01-01T00:00:00Z"

    def test_same_slug_different_content_deprecates_and_accepts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same slug + different rationale deprecates existing, accepts new."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        _seed_decision(
            store, "use-jwt-auth", title="Use JWT Auth", rationale="Token-based auth for APIs"
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                [
                    "add",
                    "decision",
                    "Use JWT Auth",
                    "--rationale",
                    "Completely different approach using rotating keys and refresh tokens",
                ],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout + result.stderr)
        assert "deprecated" in output.lower()
        # New entry accepted under the same slug and derives as live.
        d = store.get_decision("use-jwt-auth")
        assert d is not None
        assert "rotating keys" in d.rationale
        assert {x.id for x in store.get_live_decisions()} == {"use-jwt-auth"}
        # A tombstone row documents the succession.
        records = store.get_deprecations_for_entry("decision", "use-jwt-auth")
        assert len(records) == 1
        assert records[0]["reason"] == "superseded by re-added entry"

    def test_entity_flag_writes_entry_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """-e paths land in entry_paths and show up in path queries."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                [
                    "add",
                    "decision",
                    "Track Auth Flow",
                    "-r",
                    "Central middleware owns the handshake",
                    "-e",
                    "src/foo.py::handler",
                ],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        d = store.get_decision("track-auth-flow")
        assert d is not None
        assert d.paths == ["src/foo.py"]

    def test_rejected_flag_removed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """--rejected was deleted; passing it exits nonzero."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                [
                    "add",
                    "decision",
                    "Some Title",
                    "-r",
                    "Because of tradeoffs",
                    "--rejected",
                    "the other thing",
                ],
            )

        assert result.exit_code != 0

    def test_output_reports_created(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Add output is one line naming the entry, with no outcome suffix."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "decision", "Some Decision", "--rationale", "Because"],
            )

        output = _strip_ansi(result.stdout + result.stderr)
        assert "Added decision some-decision" in output
        assert "accepted" not in output.lower()

    def test_rejects_dot_entity_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Passing -e . exits 1 with an actionable error and writes nothing."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "decision", "Title", "-r", "Why", "-e", "."],
            )

        assert result.exit_code == 1
        output = _strip_ansi(result.stdout + result.stderr)
        assert "omit --entity" in output
        assert store.get_live_decisions() == []
        assert store.stats()["paths"] == 0


class TestAddConstraintAutoResolve:
    """Tests for `mementic add constraint` auto-resolve rules."""

    def test_new_constraint_accepted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A constraint with a new slug is accepted and stored."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "constraint", "Services must be stateless", "-e", "src/services.py"],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        c = store.get_constraint("services-must-be-stateless")
        assert c is not None

    def test_duplicate_constraint_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same slug + same description is skipped as duplicate."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        _seed_constraint(
            store,
            "services-must-be-stateless",
            description="Services must be stateless",
            paths=["src/a.py"],
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "constraint", "Services must be stateless", "-e", "src/services.py"],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout + result.stderr)
        assert "skipped" in output.lower()

    def test_same_slug_different_content_deprecates_and_accepts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same slug + different description deprecates existing, accepts new."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        _seed_constraint(
            store, "use-https", description="All endpoints must use HTTPS", paths=["src/a.py"]
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                [
                    "add",
                    "constraint",
                    "All network calls must use TLS 1.3",
                    "-e",
                    "src/net.py",
                    "--id",
                    "use-https",
                ],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout + result.stderr)
        assert "deprecated" in output.lower()
        c = store.get_constraint("use-https")
        assert c is not None
        assert "TLS 1.3" in c.description
        assert {x.id for x in store.get_live_constraints()} == {"use-https"}

    def test_output_reports_created(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Add-constraint output names the entry, with no outcome suffix."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "constraint", "No raw SQL in handlers", "-e", "src/db.py"],
            )

        output = _strip_ansi(result.stdout + result.stderr)
        assert "Added constraint no-raw-sql-in-handlers" in output
        assert "active" not in output.lower()

    def test_pathless_constraint_accepted_without_entity(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A constraint added with zero -e options succeeds with empty paths."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "constraint", "All handlers must be stateless"],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        c = store.get_constraint("all-handlers-must-be-stateless")
        assert c is not None
        assert c.paths == []
        assert store.stats()["paths"] == 0

    def test_constraint_with_file_and_dir_entities_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Multiple -e options (files and directories) store all canonical paths."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                [
                    "add",
                    "constraint",
                    "Handlers must validate input",
                    "-e",
                    "src/api.py",
                    "-e",
                    "src/services",
                ],
            )

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        c = store.get_constraint("handlers-must-validate-input")
        assert c is not None
        assert c.paths == ["src/api.py", "src/services"]

    @pytest.mark.parametrize("bad_entity", [".", "./", ""])
    def test_rejects_dot_or_empty_entity_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_entity: str
    ) -> None:
        """Passing -e ., -e ./, or -e '' exits 1 with an actionable error and writes nothing."""
        monkeypatch.chdir(tmp_path)

        store = _make_store()
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(
                app,
                ["add", "constraint", "Rule", "-e", bad_entity],
            )

        assert result.exit_code == 1
        output = _strip_ansi(result.stdout + result.stderr)
        assert "omit --entity" in output
        assert store.get_live_constraints() == []
        assert store.stats()["paths"] == 0

    def test_query_retrieves_pathless_and_path_bound_constraints(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query -c retrieves pathless, live-bound, and missing-bound constraints."""
        monkeypatch.chdir(tmp_path)
        live_file = tmp_path / "src" / "api.py"
        live_file.parent.mkdir(parents=True, exist_ok=True)
        live_file.write_text("# api\n", encoding="utf-8")

        old_stamp = (datetime.now(UTC) - timedelta(hours=24 + 5)).isoformat()
        store = _make_store()
        _seed_constraint(
            store,
            "old-pathless-handlers",
            description="Old pathless handlers rule",
            created_at=old_stamp,
            paths=[],
        )
        _seed_constraint(
            store,
            "live-bound-handlers",
            description="Live bound handlers rule",
            created_at=old_stamp,
            paths=["src/api.py"],
        )
        _seed_constraint(
            store,
            "dead-bound-handlers",
            description="Dead bound handlers rule",
            created_at=old_stamp,
            paths=["src/deleted.py"],
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            add_res = runner.invoke(
                app,
                ["add", "constraint", "Fresh pathless handlers rule"],
            )
            query_res = runner.invoke(app, ["query", "-c", "handlers"])

        assert add_res.exit_code == 0, f"stderr: {add_res.stderr}"
        assert query_res.exit_code == 0, f"stderr: {query_res.stderr}"
        output = _strip_ansi(query_res.stdout)
        assert "old-pathless-handlers" in output
        assert "fresh-pathless-handlers-rule" in output
        assert "live-bound-handlers" in output
        assert "dead-bound-handlers" in output
        assert "bound: src/deleted.py (missing)" in output


class TestInitStub:
    """Tests for the collapsed init command."""

    def test_init_creates_graph_db(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """init creates .mementic/graph.db when missing."""
        monkeypatch.chdir(tmp_path)

        result = runner.invoke(app, ["init"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert (tmp_path / ".mementic" / "graph.db").exists()

    def test_init_idempotent(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Running init twice succeeds and keeps the database intact."""
        monkeypatch.chdir(tmp_path)

        first = runner.invoke(app, ["init"])
        assert first.exit_code == 0, f"stderr: {first.stderr}"
        db_path = tmp_path / ".mementic" / "graph.db"
        assert db_path.exists()

        second = runner.invoke(app, ["init"])
        assert second.exit_code == 0, f"stderr: {second.stderr}"
        assert db_path.exists()

    def test_init_adds_memory_dir_to_gitignore(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """init ignores .mementic/ in a Git work tree."""
        subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
        monkeypatch.chdir(tmp_path)

        result = runner.invoke(app, ["init"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        gitignore = (tmp_path / ".gitignore").read_text(encoding="utf-8")
        assert ".mementic/" in gitignore

    def test_init_reports_paths_relative_to_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """init names the graph and AGENTS.md relative to the working directory."""
        monkeypatch.chdir(tmp_path)

        result = runner.invoke(app, ["init"])

        output = _strip_ansi(result.stdout + result.stderr)
        assert ".mementic/graph.db" in output
        assert "Created AGENTS.md with enforcement block." in output
        assert tmp_path.as_posix() not in output

    def test_init_help_has_no_provider_flags(self) -> None:
        """init --help no longer shows --provider/--model/--key/--deep flags."""
        result = runner.invoke(app, ["init", "--help"])
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert "--provider" not in output
        assert "--model" not in output
        assert "--key" not in output
        assert "--deep" not in output

    def test_init_help_lists_graph_only(self) -> None:
        """init --help documents the long-only --graph-only flag."""
        result = runner.invoke(app, ["init", "--help"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        options = _strip_ansi(result.stdout).split("Options")[-1]
        assert "--graph-only" in options
        assert "-g" not in options.split()

    def test_capture_command_removed(self) -> None:
        """The capture command is gone from mementic --help."""
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert "capture" not in output


class TestVersion:
    """Version reporting through the root callback."""

    @pytest.mark.parametrize("flag", ["--version", "-V"])
    def test_version_flag(self, flag: str) -> None:
        """The version flag prints the installed package version."""
        from mementic import __version__

        result = runner.invoke(app, [flag])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        assert __version__ in result.stdout


class TestQuerySearch:
    """Successor rendering in ``mementic query search``."""

    def _search(self, store: MementicStore, term: str) -> str:
        """Run query search against ``store`` and return stripped output."""
        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["query", "search", term])
        assert result.exit_code == 0, f"stderr: {result.stderr}"
        return _strip_ansi(result.stdout)

    def test_query_search_shows_successor_id_and_title(self) -> None:
        """A deprecated match carries its successor ID and the successor title."""
        store = _make_store()
        _seed_decision(
            store,
            "old-rule",
            title="Old Rule",
            rationale="legacy authentication rationale",
        )
        _seed_decision(
            store,
            "new-rule",
            title="New Rule",
            rationale="modern authentication rationale",
            created_at="2024-02-01T00:00:00Z",
        )
        store.deprecate("decision", "old-rule", reason="replaced", replaced_by="new-rule")

        output = self._search(store, "legacy")

        assert "[mementic: 0 constraints, 1 decisions | legacy]" in output
        assert "Superseded By" in output
        row = next(line for line in output.splitlines() if "old-rule" in line)
        assert "new-rule (New Rule)" in row

    def test_query_search_shows_cross_type_constraint_successor(self) -> None:
        """A decision superseded by a constraint displays the constraint ID and description."""
        store = _make_store()
        _seed_decision(
            store,
            "old-rule",
            title="Old Rule",
            rationale="legacy session authentication",
        )
        _seed_constraint(
            store,
            "new-constraint",
            description="Require short-lived tokens",
            created_at="2024-02-01T00:00:00Z",
        )
        store.deprecate(
            "decision",
            "old-rule",
            reason="moved to constraint",
            replaced_by="new-constraint",
        )

        output = self._search(store, "legacy")

        assert "Superseded By" in output
        row = next(line for line in output.splitlines() if "old-rule" in line)
        assert "new-constraint (Require short-lived tokens)" in row

    def test_query_search_plain_entry_has_no_successor_cell(self) -> None:
        """A live match renders only the ID and title columns."""
        store = _make_store()
        _seed_decision(
            store,
            "plain-rule",
            title="Plain Rule",
            rationale="unique plaintext marker",
        )

        output = self._search(store, "plaintext")

        assert "Superseded By" not in output
        assert "(missing)" not in output
        row = next(line for line in output.splitlines() if "plain-rule" in line)
        cells = [cell for cell in re.split(r"\s{2,}", row.strip("│ ").strip()) if cell]
        assert cells == ["plain-rule", "Plain Rule"]

    def test_query_search_split_lists_both_successors(self) -> None:
        """Both successors of a split appear on the deprecated entry's row."""
        store = _make_store()
        _seed_decision(
            store,
            "old-rule",
            title="Old Rule",
            rationale="legacy authentication rationale",
        )
        _seed_decision(
            store,
            "first-rule",
            title="First Rule",
            rationale="first replacement",
            created_at="2024-02-01T00:00:00Z",
        )
        _seed_decision(
            store,
            "second-rule",
            title="Second Rule",
            rationale="second replacement",
            created_at="2024-03-01T00:00:00Z",
        )
        store.deprecate("decision", "old-rule", reason="split", replaced_by="first-rule")
        store.deprecate(
            "decision",
            "old-rule",
            reason="split again",
            replaced_by="second-rule",
            additional_successor=True,
        )

        output = self._search(store, "legacy")

        row = next(line for line in output.splitlines() if "old-rule" in line)
        cells = [cell for cell in re.split(r"\s{2,}", row.strip("│ ").strip()) if cell]
        assert cells == [
            "old-rule",
            "Old Rule",
            "first-rule (First Rule), second-rule (Second Rule)",
        ]

    def test_query_search_adds_successor_column_only_where_a_successor_exists(self) -> None:
        """Pins that the Superseded By column is added per section, never globally.

        ``query search`` builds the decisions table before the constraints
        table and adds ``Superseded By`` only to a section that has a
        successor. Headers are recorded at construction, so an erroneously
        added blank column is caught even though it would render as a
        padding-only column and the stripped row text would look unchanged.
        """
        from rich.table import Table as RichTable

        from mementic.console import COLOR_WARN, table as build_table

        store = _make_store()
        _seed_decision(
            store,
            "auth-decision",
            title="Auth Decision",
            rationale="Session authentication for every API",
        )
        _seed_decision(
            store,
            "new-rule",
            title="New Rule",
            rationale="Modern replacement",
            created_at="2024-02-01T00:00:00Z",
        )
        _seed_constraint(
            store,
            "legacy-constraint",
            description="Legacy Constraint requires basic authentication",
        )
        store.deprecate("constraint", "legacy-constraint", reason="moved", replaced_by="new-rule")

        created: list[RichTable] = []

        def recording_table(**kwargs: object) -> RichTable:
            rich_table = build_table(**kwargs)
            created.append(rich_table)
            return rich_table

        with patch("mementic.console.table", recording_table):
            self._search(store, "authentication")

        assert [[column.header for column in rich_table.columns] for rich_table in created] == [
            ["ID", "Title"],
            ["ID", "Description", "Superseded By"],
        ]
        assert [t.show_header for t in created] == [False, True]
        assert created[1].columns[2].style == COLOR_WARN

    def test_query_search_live_row_keeps_blank_successor_cell_in_a_successor_section(
        self,
    ) -> None:
        """A live match in a successor-bearing section renders a padding-only third cell.

        The section gains ``Superseded By`` because another match has a successor,
        so the live row must still supply a third cell for the table to render.
        The row shape is pinned here: the blank cell contributes no populated
        cell and no ``(missing)`` placeholder.
        """
        store = _make_store()
        _seed_decision(
            store,
            "old-rule",
            title="Old Rule",
            rationale="shared migration marker",
        )
        _seed_decision(
            store,
            "new-rule",
            title="New Rule",
            rationale="replacement",
            created_at="2024-02-01T00:00:00Z",
        )
        _seed_decision(
            store,
            "live-rule",
            title="Live Rule",
            rationale="shared migration marker",
        )
        store.deprecate("decision", "old-rule", reason="moved", replaced_by="new-rule")

        output = self._search(store, "migration")

        old_row = next(line for line in output.splitlines() if "old-rule" in line)
        old_cells = [cell for cell in re.split(r"\s{2,}", old_row.strip("│ ").strip()) if cell]
        live_row = next(line for line in output.splitlines() if "live-rule" in line)
        live_cells = [cell for cell in re.split(r"\s{2,}", live_row.strip("│ ").strip()) if cell]
        assert old_cells == ["old-rule", "Old Rule", "new-rule (New Rule)"]
        assert live_cells == ["live-rule", "Live Rule"]
        assert "(missing)" not in output


class TestFormatSuccessorCell:
    """Rendering rules for the successor table cell."""

    def test_format_successor_cell_empty(self) -> None:
        """An entry without successors renders an empty cell."""
        assert format_successor_cell([]) == ""

    def test_format_successor_cell_split_joins_labels(self) -> None:
        """Split successors render comma-joined as id (label)."""
        assert format_successor_cell([("a", "A"), ("b", "B")]) == "a (A), b (B)"

    def test_format_successor_cell_missing_label(self) -> None:
        """A successor whose row is gone renders id (missing)."""
        assert format_successor_cell([("gone", "")]) == "gone (missing)"


class TestUnifiedQuery:
    """Tests for unified ``mementic query <text...>`` routing and output modes."""

    def test_direct_natural_question_and_loose_keywords(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Direct query handles both quoted natural questions and unquoted keywords."""
        store = _seed_query_store(tmp_path, monkeypatch)

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            question = runner.invoke(app, ["query", "how do we handle auth"])
            loose = runner.invoke(app, ["query", "auth", "jwt", "stateless"])

        assert question.exit_code == 0, f"stderr: {question.stderr}"
        q_out = _strip_ansi(question.stdout)
        assert q_out.count("[mementic:") == 1
        assert "[mementic: 0 constraints, 1 decisions | handle, auth]" in q_out
        assert "use-jwt" in q_out

        assert loose.exit_code == 0, f"stderr: {loose.stderr}"
        l_out = _strip_ansi(loose.stdout)
        assert l_out.count("[mementic:") == 1
        assert "use-jwt" in l_out
        assert "c-stateless" in l_out

    def test_subcommand_routing_and_literal_file_escape(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Subcommands route normally; -- and quoting route literal 'file ...' to search."""
        store = _seed_query_store(tmp_path, monkeypatch)
        _seed_constraint(
            store,
            "c-file-perms",
            description="Restrict file permissions on config secrets",
            paths=["src/auth.py"],
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            sub_file = runner.invoke(app, ["query", "file", "src/auth.py"])
            sub_stats = runner.invoke(app, ["query", "stats"])
            quoted = runner.invoke(app, ["query", "file permissions"])
            escaped = runner.invoke(app, ["query", "--", "file", "permissions"])
            opt_first = runner.invoke(app, ["query", "-c", "--", "file", "permissions"])

        assert sub_file.exit_code == 0, f"stderr: {sub_file.stderr}"
        assert "File history:" in _strip_ansi(sub_file.stdout)

        assert sub_stats.exit_code == 0, f"stderr: {sub_stats.stderr}"
        assert "Graph statistics" in _strip_ansi(sub_stats.stdout)

        assert quoted.exit_code == 0, f"stderr: {quoted.stderr}"
        assert "c-file-perms" in _strip_ansi(quoted.stdout)

        assert escaped.exit_code == 0, f"stderr: {escaped.stderr}"
        assert "c-file-perms" in _strip_ansi(escaped.stdout)

        assert opt_first.exit_code == 0, f"stderr: {opt_first.stderr}"
        opt_out = _strip_ansi(opt_first.stdout)
        assert opt_out.count("[mementic:") == 1
        assert "c-file-perms" in opt_out

    def test_compact_mode_includes_decision_title_and_single_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """-c/--compact emits compact pack with decision title, single summary, and no Rich."""
        store = _seed_query_store(tmp_path, monkeypatch)
        monkeypatch.delitem(sys.modules, "mementic.console", raising=False)

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            short = runner.invoke(app, ["query", "-c", "how", "do", "we", "use", "jwt"])
            long = runner.invoke(app, ["query", "jwt", "--compact"])

        assert "mementic.console" not in sys.modules

        assert short.exit_code == 0, f"stderr: {short.stderr}"
        short_out = _strip_ansi(short.stdout)
        assert short_out.count("[mementic:") == 1
        assert "[mementic: 0 of 0 constraints, 1 of 1 decisions | use, jwt]" in short_out
        assert (
            "- [2024-01-01] Use JWT Auth: Token-based authentication for APIs (#use-jwt"
            in short_out
        )
        assert "Search:" not in short_out

        assert long.exit_code == 0, f"stderr: {long.stderr}"
        long_out = _strip_ansi(long.stdout)
        assert long_out.count("[mementic:") == 1
        assert (
            "- [2024-01-01] Use JWT Auth: Token-based authentication for APIs (#use-jwt" in long_out
        )

    def test_default_human_mode_shows_rationale_and_deprecated_successors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Default human mode includes deprecated entries, Rationale, and Superseded By."""
        store = _seed_query_store(tmp_path, monkeypatch)
        _seed_decision(
            store,
            "old-auth",
            title="Old Auth Flow",
            rationale="Cookie-based authentication for APIs",
            created_at="2024-01-01T00:00:00Z",
        )
        store.deprecate("decision", "old-auth", reason="replaced", replaced_by="use-jwt")

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["query", "authentication"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert output.count("[mementic:") == 1
        assert "[mementic: 0 constraints, 2 decisions | authentication]" in output
        assert "Superseded By" in output
        assert "use-jwt (Use JWT Auth)" in output
        assert "Match" not in output
        assert "Rationale" in output
        assert "Token-based authentication for APIs" in output
        assert "Cookie-based authentication for APIs" in output
        # Live entry ranks before deprecated entry on tied BM25 scores.
        rows = [line for line in output.splitlines() if "use-jwt" in line or "old-auth" in line]
        assert rows[0].lstrip("│ ").startswith("use-jwt")
        assert rows[1].lstrip("│ ").startswith("old-auth")

    def test_stop_words_only_returns_clean_empty_with_hint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Stop-word-only queries exit 0 with single summary line and actionable hint."""
        store = _seed_query_store(tmp_path, monkeypatch)

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            human = runner.invoke(app, ["query", "how", "do", "we", "the"])
            compact = runner.invoke(app, ["query", "-c", "how", "do", "we", "the"])

        assert human.exit_code == 0, f"stderr: {human.stderr}"
        h_out = _strip_ansi(human.stdout)
        assert h_out.count("[mementic:") == 1
        assert "0 constraints, 0 decisions" in h_out
        assert "No searchable terms left after removing common stop words." in h_out

        assert compact.exit_code == 0, f"stderr: {compact.stderr}"
        c_out = _strip_ansi(compact.stdout)
        assert c_out.count("[mementic:") == 1
        assert "[mementic: 0 of 0 constraints, 0 of 0 decisions |" in c_out
        assert "No searchable terms left after removing common stop words." in c_out

    def test_hidden_aliases_keywords_and_search_work(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Hidden keywords and search aliases continue forwarding to the unified engine."""
        store = _seed_query_store(tmp_path, monkeypatch)

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            kw = runner.invoke(app, ["query", "keywords", "jwt", "-c"])
            srch = runner.invoke(app, ["query", "search", "stateless"])

        assert kw.exit_code == 0, f"stderr: {kw.stderr}"
        kw_out = _strip_ansi(kw.stdout)
        assert kw_out.count("[mementic:") == 1
        assert "use-jwt" in kw_out

        assert srch.exit_code == 0, f"stderr: {srch.stderr}"
        srch_out = _strip_ansi(srch.stdout)
        assert srch_out.count("[mementic:") == 1
        assert "c-stateless" in srch_out

    def test_missing_terms_does_not_leak_internal_command_name(self) -> None:
        """Missing terms and help/option errors never leak the hidden ``_query`` name."""
        compact_empty = runner.invoke(app, ["query", "-c"])
        compact_help = runner.invoke(app, ["query", "-c", "--help"])
        unknown_opt = runner.invoke(app, ["query", "--unknown-flag", "jwt"])

        output = _strip_ansi(compact_empty.output)
        assert compact_empty.exit_code == 2
        assert "_query" not in output
        assert "--json" not in output
        assert "Usage: mementic query [-c/--compact] <topic or question>" in output

        assert compact_help.exit_code == 0
        assert "_query" not in _strip_ansi(compact_help.output)

        assert unknown_opt.exit_code == 2
        assert "_query" not in _strip_ansi(unknown_opt.output)

    @pytest.mark.parametrize(
        "args",
        [
            ["query", "--json", "jwt"],
            ["query", "keywords", "--json", "jwt"],
            ["query", "file", "src/auth.py", "--json"],
        ],
    )
    def test_json_flag_rejected_on_query_commands(self, args: list[str]) -> None:
        """``--json`` is retired from query, query keywords, and query file."""
        result = runner.invoke(app, args)
        assert result.exit_code == 2
        assert "No such option: --json" in _strip_ansi(result.stderr or result.output)

    @pytest.mark.parametrize(
        "args",
        [
            ["query", "--max-tokens", "100", "jwt"],
            ["query", "-c", "--max-tokens", "100", "jwt"],
            ["query", "keywords", "--max-tokens", "100", "jwt"],
            ["query", "file", "src/auth.py", "--max-tokens", "100"],
            ["query", "files", "src/auth.py", "--max-tokens", "100"],
        ],
    )
    def test_max_tokens_flag_rejected_on_query_commands(self, args: list[str]) -> None:
        """``--max-tokens`` is retired from all query commands without opening the store."""
        with patch("mementic.cli.context.resolve_store") as mock_resolve_store:
            result = runner.invoke(app, args)

        assert result.exit_code == 2
        output = _strip_ansi(result.stderr or result.output)
        assert "No such option: --max-tokens" in output
        assert "_query" not in output
        mock_resolve_store.assert_not_called()


class TestQueryHelp:
    """Tests for ``mementic query --help``, bare ``mementic query``, and subcommand help."""

    _HELP_ENV: dict[str, str] = {"COLUMNS": "160"}

    def test_query_help_displays_free_text_usage_compact_flag_and_subcommands(self) -> None:
        """``mementic query --help`` documents free-text usage, ``-c/--compact``, and commands."""
        result = runner.invoke(app, ["query", "--help"], prog_name="mementic", env=self._HELP_ENV)

        assert result.exit_code == 0
        output = _strip_ansi(result.output)
        assert "mementic query [OPTIONS] <topic or question>" in output
        assert "mementic query COMMAND [ARGS]..." in output
        assert "[TERMS]..." not in output
        arguments_section = output.split("Arguments", maxsplit=1)[1].split("Options", maxsplit=1)[0]
        assert "terms" in arguments_section
        assert "<topic or question>" in arguments_section
        assert re.search(r"(?<!\S)--compact(?!\S)", output)
        assert re.search(r"(?<!\S)-c(?!\S)", output)
        assert "--help" in output
        assert "Agent-friendly output: summary line plus undecorated pack text" in output
        commands_section = output.split("Commands", maxsplit=1)[1]
        for subcommand in ("file", "files", "stats"):
            assert re.search(rf"(?m)^[│|\s]+{re.escape(subcommand)}\s+", commands_section)
        for hidden in ("_query", "keywords", "search"):
            assert hidden not in output

    def test_query_unknown_option_error_uses_topic_metavar_without_leaking_internal_command(
        self,
    ) -> None:
        """Unknown-option errors use ``<topic or question>`` and hide ``_query``/``[TERMS]...``."""
        result = runner.invoke(
            app, ["query", "--bogus", "x"], prog_name="mementic", env=self._HELP_ENV
        )

        assert result.exit_code == 2
        output = _strip_ansi(result.output)
        usage_line = next(line for line in output.splitlines() if line.startswith("Usage: "))
        assert "mementic query [OPTIONS]" in usage_line
        assert "<topic or question>" in usage_line
        assert "_query" not in output
        assert "[TERMS]..." not in output

    def test_query_no_args_exits_cleanly_without_leaking_internal_command(self) -> None:
        """Bare ``mementic query`` exits 2 with both usage lines and never leaks ``_query``."""
        result = runner.invoke(app, ["query"], prog_name="mementic", env=self._HELP_ENV)

        assert result.exit_code == 2
        output = _strip_ansi(result.output)
        assert "mementic query [OPTIONS] <topic or question>" in output
        assert "mementic query COMMAND [ARGS]..." in output
        assert "_query" not in output

    @pytest.mark.parametrize("subcommand", ["file", "files", "stats"])
    def test_query_subcommand_help_works(self, subcommand: str) -> None:
        """Each visible query subcommand renders its own ``--help`` cleanly."""
        result = runner.invoke(
            app, ["query", subcommand, "--help"], prog_name="mementic", env=self._HELP_ENV
        )

        assert result.exit_code == 0
        output = _strip_ansi(result.output)
        assert f"mementic query {subcommand}" in output
        assert "_query" not in output

    @pytest.mark.parametrize(
        "args",
        [
            ["query", "jwt"],
            ["query", "-c", "jwt"],
            ["query", "jwt", "-c"],
        ],
    )
    def test_query_free_text_and_compact_flag_positions_work(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
    ) -> None:
        """Free-text queries work without ``-c`` and with ``-c`` before or after terms."""
        store = _seed_query_store(tmp_path, monkeypatch)

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, args)

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert output.count("[mementic:") == 1
        assert "use-jwt" in output


class TestQueryStalenessAndDates:
    """Tests for query -c staleness ranking by type, UTC decision dates, and human table."""

    def test_query_compact_downranks_stale_entries_by_type_and_prefixes_decision_dates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query -c ranks valid/pathless ahead of stale per type and prefixes decision dates."""
        monkeypatch.chdir(tmp_path)
        live_file = tmp_path / "src" / "live.py"
        live_file.parent.mkdir(parents=True, exist_ok=True)
        live_file.write_text("# live\n", encoding="utf-8")

        store = _make_store()
        _seed_decision(
            store,
            "d-dead",
            title="Argon2 dead",
            rationale="Argon2 hashing policy",
            created_at="2026-10-20T00:00:00Z",
            paths=["src/gone.py"],
        )
        _seed_decision(
            store,
            "d-partial",
            title="Argon2 part",
            rationale="Argon2 hashing policy",
            created_at="2026-10-19T23:00:00-02:00",
            paths=["src/live.py", "src/gone.py"],
        )
        _seed_decision(
            store,
            "d-live",
            title="Argon2 live",
            rationale="Argon2 hashing policy",
            created_at="2026-10-18T00:00:00Z",
            paths=["src/live.py"],
        )
        _seed_decision(
            store,
            "d-pathless",
            title="Argon2 none",
            rationale="Argon2 hashing policy",
            created_at="2026-10-17T00:00:00Z",
            paths=[],
        )

        _seed_constraint(
            store,
            "c-dead",
            description="Argon2 dead rule",
            created_at="2026-10-20T00:00:00Z",
            paths=["src/gone.py"],
        )
        _seed_constraint(
            store,
            "c-partial",
            description="Argon2 part rule",
            created_at="2026-10-19T00:00:00Z",
            paths=["src/live.py", "src/gone.py"],
        )
        _seed_constraint(
            store,
            "c-live",
            description="Argon2 live rule",
            created_at="2026-10-18T00:00:00Z",
            paths=["src/live.py"],
        )
        _seed_constraint(
            store,
            "c-pathless",
            description="Argon2 none rule",
            created_at="2026-10-17T00:00:00Z",
            paths=[],
        )

        paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)
        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            result = runner.invoke(app, ["query", "-c", "argon2"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        lines = output.splitlines()
        constraint_lines = [ln for ln in lines if "(#c-" in ln]
        decision_lines = [ln for ln in lines if "(#d-" in ln]

        assert constraint_lines == [
            "- Argon2 part rule (#c-partial, bound: src/live.py, src/gone.py (missing))",
            "- Argon2 live rule (#c-live, bound: src/live.py)",
            "- Argon2 none rule (#c-pathless)",
            "- Argon2 dead rule (#c-dead, bound: src/gone.py (missing))",
        ]
        assert decision_lines == [
            "- [2026-10-18] Argon2 live: Argon2 hashing policy (#d-live, affects: src/live.py)",
            "- [2026-10-17] Argon2 none: Argon2 hashing policy (#d-pathless)",
            (
                "- [2026-10-20] Argon2 part: Argon2 hashing policy"
                " (#d-partial, affects: src/live.py, src/gone.py (missing))"
            ),
            (
                "- [2026-10-20] Argon2 dead: Argon2 hashing policy"
                " (#d-dead, affects: src/gone.py (missing))"
            ),
        ]

    def test_human_query_table_output_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Default human query table does not inject compact [YYYY-MM-DD] date prefixes."""
        store = _seed_query_store(tmp_path, monkeypatch)
        _seed_decision(
            store,
            "d-dated",
            title="Use OAuth",
            rationale="Delegated authentication for clients",
            created_at="2026-10-19T12:00:00Z",
            paths=["src/auth.py"],
        )

        with patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)):
            result = runner.invoke(app, ["query", "authentication"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert "d-dated" in output
        assert "Use OAuth" in output
        assert "Delegated authentication for clients" in output
        assert "[2026-10-19]" not in output
        assert "[2024-01-01]" not in output


class TestKeywordHeaderOmission:
    """End-to-end CLI verification for Spec 64 keyword-pack header omission."""

    def test_query_compact_omits_redundant_header(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """query -c omits the redundant header while keeping [mementic: ...] summary."""
        monkeypatch.chdir(tmp_path)
        store = _make_store()
        _seed_constraint(
            store,
            "c-cache",
            description="All caching adapters must expose bounded TTL configuration",
            created_at="2026-10-20T00:00:00Z",
        )
        _seed_decision(
            store,
            "d-cache",
            title="Redis cluster caching",
            rationale="Use Redis cluster for shared low-latency caching across workers",
            created_at="2026-10-20T00:00:00Z",
        )
        paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            result = runner.invoke(app, ["query", "-c", "caching"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert output.count("[mementic:") == 1
        assert "[mementic: 1 of 1 constraints, 1 of 1 decisions | caching]" in output
        assert "## Architectural Context for:" not in output
        assert "### Constraints (MUST follow)" in output
        assert "### Relevant Decisions" in output
        assert "(#c-cache)" in output
        assert "(#d-cache)" in output

    def test_query_keywords_panel_omits_redundant_header(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Non-compact query keywords omits the redundant header and keeps the Rich panel title."""
        monkeypatch.chdir(tmp_path)
        store = _make_store()
        _seed_constraint(
            store,
            "c-cache",
            description="All caching adapters must expose bounded TTL configuration",
            created_at="2026-10-20T00:00:00Z",
        )
        _seed_decision(
            store,
            "d-cache",
            title="Redis cluster caching",
            rationale="Use Redis cluster for shared low-latency caching across workers",
            created_at="2026-10-20T00:00:00Z",
        )
        paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

        with (
            patch("mementic.cli.context.resolve_paths", return_value=paths),
            patch("mementic.cli.context.resolve_store", return_value=nullcontext(store)),
        ):
            result = runner.invoke(app, ["query", "keywords", "caching"])

        assert result.exit_code == 0, f"stderr: {result.stderr}"
        output = _strip_ansi(result.stdout)
        assert output.count("[mementic:") == 1
        assert "[mementic: 1 of 1 constraints, 1 of 1 decisions | caching]" in output
        assert "Context pack: caching" in output
        assert "Architectural Context for:" not in output
        assert "Constraints (MUST follow)" in output
        assert "Relevant Decisions" in output
        assert "(#c-cache)" in output
        assert "(#d-cache)" in output
