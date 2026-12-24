"""Tests for the batched ``mementic query files`` subcommand.

The tests drive the real Typer app through ``typer.testing.CliRunner`` against
an isolated temporary project that owns its own ``.mementic/rules/``. The
single-path parity test compares ``query files`` with ``query file`` on the
same store so the merged contract stays pinned to the single-file command.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import TracebackType
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.store import RuleStore
from mementic.text import MAX_ENTITY_LIST_CHARS, truncate_entity_list

runner = CliRunner()

_CONSOLE_ENV = {"COLUMNS": "160"}

_MODULE_PATH = Path(__file__).resolve().parents[1] / "mementic" / "cli" / "query_files.py"

_SUMMARY_COUNTS = re.compile(r"\[mementic: (\d+) rules \|")
_MATCHED_SUFFIX = re.compile(r" \(matched: [^)]*\)$")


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


def _init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a rules-only project rooted at ``tmp_path``."""
    monkeypatch.chdir(tmp_path)
    result = _run("init", "--rules-only")
    assert result.exit_code == 0, _text(result)


def _write(tmp_path: Path, relative: str) -> None:
    """Create a small file on disk so scope paths are marked live."""
    target = tmp_path / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x = 1", encoding="utf-8")


def _add_rule(*scopes: str, statement: str = "Scoped Rule", why: str = "Reason") -> None:
    """Add an active rule scoped to every path in ``scopes``."""
    args = ["add", statement, "--why", why]
    for scope in scopes:
        args.extend(["-e", scope])
    _ok(*args)


def _reject_rule(
    *scopes: str,
    proposal: str = "Rejected Proposal",
    why: str = "Too risky",
    instead: str = "Safer path",
) -> None:
    """Add an active rejected rule scoped to every path in ``scopes``."""
    args = ["reject", proposal, "--why", why, "--instead", instead]
    for scope in scopes:
        args.extend(["-e", scope])
    _ok(*args)


def _summary_count(text: str) -> int:
    """Extract the rule count from the summary line."""
    match = _SUMMARY_COUNTS.search(text)
    assert match is not None, f"no summary line in:\n{text}"
    return int(match.group(1))


def _rule_lines(text: str) -> list[str]:
    """Return rendered rule bullet lines."""
    return [line for line in text.splitlines() if line.startswith("- ") and "(#" in line]


def _strip_matched(line: str) -> str:
    """Remove the merged pack's ``(matched: ...)`` annotation from a line."""
    return _MATCHED_SUFFIX.sub("", line)


def _unmatched_lines(text: str) -> list[str]:
    """Return the bullet lines under the ``### Unmatched paths`` section."""
    lines = text.splitlines()
    if "### Unmatched paths" not in lines:
        return []
    start = lines.index("### Unmatched paths")
    return [line for line in lines[start + 1 :] if line.startswith("- ")]


def _summary_line(text: str) -> str:
    """Return the single ``[mementic: ...]`` line."""
    lines = [line for line in text.splitlines() if "[mementic:" in line]
    assert len(lines) == 1, f"expected exactly one summary line in:\n{text}"
    return lines[0]


@pytest.mark.parametrize("existing", [True, False], ids=["existing", "missing"])
def test_single_path_parity_existing_and_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    """``query files <path>`` matches ``query file <path>`` for one path."""
    _init(tmp_path, monkeypatch)
    path = "src/a.py" if existing else "src/gone.py"
    if existing:
        _write(tmp_path, path)
    _add_rule(path, statement="Parity Rule")
    _reject_rule(path, proposal="Parity Rejected")

    file_text = _text(_ok("query", "file", path, "-c"))
    files_text = _text(_ok("query", "files", path, "-c"))

    assert _summary_count(files_text) == _summary_count(file_text) == 2
    assert sorted(_strip_matched(line) for line in _rule_lines(files_text)) == sorted(
        _rule_lines(file_text)
    )
    if not existing:
        assert "(missing)" in files_text
        assert "(missing)" in file_text


def test_two_paths_sharing_rule_deduplicates_entry_with_ordered_matched_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rule scoped to both queried paths appears once, in argument order."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/a.py")
    _write(tmp_path, "src/b.py")
    _add_rule("src/a.py", "src/b.py", statement="Shared rule")
    _reject_rule("src/a.py", "src/b.py", proposal="Shared rejected")

    text = _text(_ok("query", "files", "src/a.py", "src/b.py", "-c"))

    shared_rules = [line for line in text.splitlines() if "Shared rule" in line]
    shared_rejected = [line for line in text.splitlines() if "Shared rejected" in line]
    assert len(shared_rules) == 1
    assert shared_rules[0].endswith("(matched: src/a.py, src/b.py)")
    assert len(shared_rejected) == 1
    assert shared_rejected[0].endswith("(matched: src/a.py, src/b.py)")


def test_ten_paths_summary_line_truncates_at_three_with_plus_seven_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten queried paths report three paths plus a ``(+7 more)`` suffix."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "p0.py")
    _add_rule("p0.py", statement="First Path Rule")
    paths = [f"p{index}.py" for index in range(10)]

    text = _text(_ok("query", "files", *paths, "-c"))

    assert "## Files queried (10)" in text
    summary = _summary_line(text)
    assert "10 paths: p0.py, p1.py, p2.py (+7 more)" in summary


def test_unmatched_path_and_rejected_only_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only paths matching zero active rules are listed as unmatched."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/bound.py")
    _write(tmp_path, "src/rejected_only.py")
    _add_rule("src/bound.py", statement="Bound Rule")
    _reject_rule("src/rejected_only.py", proposal="Rejected Only")

    text = _text(
        _ok(
            "query",
            "files",
            "src/bound.py",
            "src/ghost.py",
            "src/rejected_only.py",
            "-c",
        )
    )

    assert _unmatched_lines(text) == ["- src/ghost.py"]


def test_duplicate_paths_and_qualifiers_counted_once_first_occurrence_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repeated and qualified paths collapse to their first occurrence."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/a.py")
    _write(tmp_path, "src/b.py")
    _add_rule("src/a.py", "src/b.py", statement="Dedup rule")

    text = _text(
        _ok(
            "query",
            "files",
            "src/a.py",
            "src/b.py",
            "src/a.py",
            "src/a.py:12",
            "-c",
        )
    )

    assert "2 paths: src/a.py, src/b.py" in _summary_line(text)
    rule_line = next(line for line in text.splitlines() if "Dedup rule" in line)
    assert rule_line.endswith("(matched: src/a.py, src/b.py)")
    matched = rule_line.split("(matched: ", 1)[1].removesuffix(")")
    assert matched.split(", ") == ["src/a.py", "src/b.py"]


def test_rule_bound_to_directory_and_files_rendered_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rule scoped to a directory and its files renders once with all matches."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/a.py")
    _write(tmp_path, "src/b.py")
    _add_rule("src", "src/a.py", "src/b.py", statement="Directory rule")

    text = _text(_ok("query", "files", "src", "src/a.py", "src/b.py", "-c"))

    rule_lines = [line for line in text.splitlines() if "Directory rule" in line]
    assert rule_lines == [
        "- Directory rule | Why: Reason (#directory-rule, scope: src, src/a.py, src/b.py) "
        "(matched: src, src/a.py, src/b.py)"
    ]


def test_all_paths_unmatched_reports_all_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All-unmatched invocations still exit 0 and name every queried path."""
    _init(tmp_path, monkeypatch)
    _add_rule("src/gone.py", statement="Deprecated Rule")
    _ok("deprecate", "deprecated-rule")

    result = _run("query", "files", "src/gone.py", "src/also_gone.py", "-c")

    assert result.exit_code == 0, _text(result)
    text = _text(result)
    assert _summary_count(text) == 0
    assert _unmatched_lines(text) == ["- src/gone.py", "- src/also_gone.py"]


@pytest.mark.parametrize("flag", ["-c", "--compact"])
def test_default_output_renders_rich_panel_and_compact_omits_panel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    """Default mode renders a Rich panel; compact mode prints undecorated markdown."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/a.py")
    _add_rule("src/a.py", statement="Panel Rule")

    default_result = _ok("query", "files", "src/a.py")
    default_text = _text(default_result)
    assert len([line for line in default_text.splitlines() if "[mementic:" in line]) == 1
    assert "Files rules:" in default_text
    assert "Panel Rule" in default_text

    compact_result = _ok("query", "files", "src/a.py", flag)
    compact_text = _text(compact_result)
    assert len([line for line in compact_text.splitlines() if "[mementic:" in line]) == 1
    assert "Files rules:" not in compact_text
    assert "## Files queried (1)" in compact_text
    assert "Panel Rule" in compact_text
    assert "\u256d" not in compact_text


def test_opens_store_once_inside_context_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ten-path invocation opens, enters, and exits the store exactly once."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "p0.py")
    _add_rule("p0.py", statement="Store Rule")
    paths = [f"p{index}.py" for index in range(10)]

    counts = {"opens": 0, "enters": 0, "exits": 0}
    original_init = RuleStore.__init__
    original_enter = RuleStore.__enter__
    original_exit = RuleStore.__exit__

    def counting_init(self: RuleStore, *args: Any, **kwargs: Any) -> None:
        counts["opens"] += 1
        original_init(self, *args, **kwargs)

    def counting_enter(self: RuleStore) -> RuleStore:
        counts["enters"] += 1
        return original_enter(self)

    def counting_exit(
        self: RuleStore,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        counts["exits"] += 1
        original_exit(self, exc_type, exc_value, traceback)

    monkeypatch.setattr(RuleStore, "__init__", counting_init)
    monkeypatch.setattr(RuleStore, "__enter__", counting_enter)
    monkeypatch.setattr(RuleStore, "__exit__", counting_exit)

    _ok("query", "files", *paths, "-c")

    assert counts == {"opens": 1, "enters": 1, "exits": 1}


def test_no_staleness_or_hashing_imports_or_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The module imports no staleness/hashing helpers and prints no markers."""
    tree = ast.parse(_MODULE_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any("hash" in name or "stale" in name for name in imported), imported

    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/a.py")
    _add_rule("src/a.py", statement="Marker Rule")
    text = _text(_ok("query", "files", "src/a.py", "-c")).lower()
    assert "stale" not in text
    assert "hash" not in text


def test_ancestor_directory_rules_match_without_sibling_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``query files`` matches ancestor directory rules without sibling leaks."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/auth/login.py")
    _write(tmp_path, "src/auth_legacy.py")
    _add_rule("src/auth", statement="Auth dir rule")
    _add_rule("src/auth/", statement="Auth slash rule")
    _reject_rule("src/auth", proposal="Auth Dir Rejected")

    text = _text(_ok("query", "files", "src/auth/login.py", "src/auth_legacy.py", "-c"))

    assert _summary_count(text) == 3
    auth_lines = [line for line in text.splitlines() if "Auth dir rule" in line]
    auth_slash_lines = [line for line in text.splitlines() if "Auth slash rule" in line]
    rejected_lines = [line for line in text.splitlines() if "Auth Dir Rejected" in line]
    assert len(auth_lines) == 1
    assert auth_lines[0].endswith("(matched: src/auth/login.py)")
    assert len(auth_slash_lines) == 1
    assert auth_slash_lines[0].endswith("(matched: src/auth/login.py)")
    assert len(rejected_lines) == 1
    assert rejected_lines[0].endswith("(matched: src/auth/login.py)")
    assert _unmatched_lines(text) == ["- src/auth_legacy.py"]


def test_multi_ancestor_rule_rendered_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rule scoped to multiple ancestors renders once for a nested file."""
    _init(tmp_path, monkeypatch)
    _write(tmp_path, "src/auth/login.py")
    _add_rule("src", "src/auth", statement="Multi ancestor rule")

    text = _text(_ok("query", "files", "src/auth/login.py", "-c"))

    assert _summary_count(text) == 1
    lines = [line for line in text.splitlines() if "Multi ancestor rule" in line]
    assert len(lines) == 1
    assert lines[0].endswith("(matched: src/auth/login.py)")


def test_query_file_and_files_truncate_long_scope_paths_and_preserve_matched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``query file`` and ``query files`` truncate ``scope:`` while keeping ``matched:`` intact."""
    _init(tmp_path, monkeypatch)
    paths = [f"src/very/deep/module/path_{index:02d}.py" for index in range(1, 6)]
    assert len(", ".join(paths)) > MAX_ENTITY_LIST_CHARS
    for path in paths:
        _write(tmp_path, path)
    _add_rule(*paths, statement="Wide scope rule")

    expected_scope = truncate_entity_list(paths)
    assert expected_scope.endswith("...")

    file_text = _text(_ok("query", "file", paths[0], "-c"))
    file_lines = [line for line in file_text.splitlines() if "Wide scope rule" in line]
    assert len(file_lines) == 1
    assert f"scope: {expected_scope})" in file_lines[0]
    assert paths[-1] not in file_lines[0]

    files_text = _text(_ok("query", "files", *paths, "-c"))
    files_lines = [line for line in files_text.splitlines() if "Wide scope rule" in line]
    assert len(files_lines) == 1
    expected_matched = ", ".join(paths)
    assert f"scope: {expected_scope}) (matched: {expected_matched})" in files_lines[0]
    matched_portion = files_lines[0].split("(matched: ", 1)[1].removesuffix(")")
    assert "..." not in matched_portion
    assert matched_portion.split(", ") == paths
