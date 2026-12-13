"""CLI tests for mementic log paging, untruncated slugs, and compact TSV output."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.store import MementicStore

runner = CliRunner()

_CONSOLE_ENV = {"COLUMNS": "160"}
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _strip_ansi(value: str) -> str:
    """Strip ANSI escape codes so assertions are terminal-independent."""
    return _ANSI_RE.sub("", value)


def _text(result: Result) -> str:
    """Return ANSI-stripped combined stdout and stderr for a CLI invocation."""
    streams = [result.output]
    try:
        streams.append(result.stderr)
    except ValueError:
        pass
    return _strip_ansi("\n".join(streams))


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force Rich console width to 160 so panels do not wrap under test runner defaults."""
    monkeypatch.setattr("mementic.console.console._width", 160)


def _run(*args: str) -> Result:
    """Invoke the CLI app with the given argument vector."""
    return runner.invoke(app, list(args), env=_CONSOLE_ENV)


def _ok(*args: str) -> Result:
    """Invoke the CLI app and assert exit code 0."""
    result = _run(*args)
    assert result.exit_code == 0, f"command {list(args)} failed:\n{_text(result)}"
    return result


def _init_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a graph-only project in ``tmp_path`` and chdir into it."""
    monkeypatch.chdir(tmp_path)
    _ok("init", "--graph-only")
    return tmp_path / ".mementic" / "graph.db"


def _seed_decisions(db_path: Path, count: int) -> None:
    """Populate ``count`` decisions so the audit log has ``count`` ordered entries."""
    with MementicStore(db_path=db_path) as store:
        for index in range(1, count + 1):
            store.add_decision(
                entry_id=f"decision-{index:02d}",
                title=f"Decision {index:02d}",
                rationale=f"Rationale {index:02d}",
                created_at=f"2026-01-01T00:{index:02d}:00+00:00",
            )


def test_log_paginates_forty_five_entries_newest_first_with_footers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Paging with default -n 20 and --offset steps newest-first with exact next-page footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 45)

    first_page = _text(_ok("log"))
    assert "Audit log (20 of 45)" in first_page
    assert "decision-45" in first_page
    assert "decision-26" in first_page
    assert "decision-25" not in first_page
    assert "Showing 1-20 of 45. Next: mementic log -n 20 --offset 20" in first_page

    second_page = _text(_ok("log", "-n", "20", "--offset", "20"))
    assert "Audit log (20 of 45)" in second_page
    assert "decision-25" in second_page
    assert "decision-06" in second_page
    assert "decision-26" not in second_page
    assert "Showing 21-40 of 45. Next: mementic log -n 20 --offset 40" in second_page

    last_page = _text(_ok("log", "--n", "20", "--offset", "40"))
    assert "Audit log (5 of 45)" in last_page
    assert "decision-05" in last_page
    assert "decision-01" in last_page
    assert "Showing 41-45 of 45." in last_page
    assert "Next:" not in last_page


def test_log_n_zero_returns_all_entries_without_next_footer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passing -n 0 shows every audit entry with no pagination footer."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 25)

    output = _text(_ok("log", "-n", "0"))

    assert "Audit log (25 of 25)" in output
    assert "decision-25" in output
    assert "decision-01" in output
    assert "Showing " not in output
    assert "Next:" not in output


def test_log_n_zero_with_offset_shows_remaining_entries_and_range_footer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passing -n 0 with --offset > 0 prints remaining entries and a range-only footer."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 25)

    output = _text(_ok("log", "-n", "0", "--offset", "20"))

    assert "Audit log (5 of 25)" in output
    assert "decision-05" in output
    assert "decision-01" in output
    assert "decision-06" not in output
    assert "Showing 21-25 of 25." in output
    assert "Next:" not in output


def test_log_offset_beyond_total_prints_range_hint_and_exits_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When offset >= total on a non-empty log, log avoids the empty-store message."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 3)

    output = _text(_ok("log", "--offset", "10"))

    assert "No changes recorded yet." not in output
    assert "No entries at offset 10 (3 total)." in output


def test_log_does_not_ellipsize_long_rule_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Long slugs in the Rule ID column render in full without ellipsis truncation."""
    db_path = _init_project(tmp_path, monkeypatch)
    long_slug = "this-is-a-very-long-decision-slug-identifier-for-cli-log-rendering"
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id=long_slug,
            title="Long slug decision",
            rationale="Verify Rule ID column never truncates",
            created_at="2026-01-01T00:00:00+00:00",
        )

    output = _text(_ok("log"))

    assert long_slug in output
    assert f"{long_slug[:15]}..." not in output


def test_log_compact_emits_fixed_position_tsv_without_panels_or_ansi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mementic log -c emits 4-column plain TSV rows with sanitized, single-line summaries."""
    db_path = _init_project(tmp_path, monkeypatch)
    long_slug = "this-is-a-very-long-decision-slug-identifier-for-compact-tsv-mode"
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="first-entry",
            title="[tag] First\nline\twith\u2014dash",
            rationale="Initial rationale",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_decision(
            entry_id=long_slug,
            title="Second entry",
            rationale="Second rationale",
            created_at="2026-01-01T01:00:00+00:00",
        )

    result = _ok("log", "-c")

    assert "\x1b[" not in result.stdout
    assert "Audit log" not in result.stdout
    assert "Showing" not in result.stdout
    assert r"\[tag]" not in result.stdout
    lines = result.stdout.splitlines()
    assert len(lines) == 2

    newest_cols = lines[0].split("\t")
    oldest_cols = lines[1].split("\t")
    assert len(newest_cols) == 4
    assert newest_cols[1:] == ["add", long_slug, "Second entry"]
    assert len(oldest_cols) == 4
    assert oldest_cols[1:] == ["add", "first-entry", "[tag] First line with--dash"]
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", newest_cols[0])


def test_log_compact_supports_n_and_offset_and_long_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mementic log --compact respects -n and --offset without emitting footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 5)

    result = _ok("log", "--compact", "-n", "2", "--offset", "1")
    lines = result.stdout.splitlines()

    assert len(lines) == 2
    assert lines[0].split("\t")[2] == "decision-04"
    assert lines[1].split("\t")[2] == "decision-03"


@pytest.mark.parametrize(
    ("seed_count", "extra_args"),
    [
        (0, ("-c",)),
        (3, ("-c", "--offset", "10")),
    ],
)
def test_log_compact_empty_results_emit_zero_lines_and_exit_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seed_count: int,
    extra_args: tuple[str, ...],
) -> None:
    """Compact log emits zero lines and exits 0 when empty or offset >= total."""
    db_path = _init_project(tmp_path, monkeypatch)
    if seed_count:
        _seed_decisions(db_path, seed_count)

    result = _ok("log", *extra_args)

    assert result.stdout == ""


def test_log_compact_does_not_import_rich(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Running mementic log -c skips importing rich and mementic.console."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 1)
    code = (
        "import sys\n"
        "from typer.testing import CliRunner\n"
        "from mementic.cli import app\n"
        "result = CliRunner().invoke(app, ['log', '-c'])\n"
        "assert result.exit_code == 0, result.output\n"
        "assert 'decision-01' in result.stdout, result.stdout\n"
        "loaded = [m for m in sys.modules if m == 'rich' or m.startswith('rich.') or m == 'mementic.console']\n"
        "assert loaded == [], loaded\n"
    )

    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    "bad_args",
    [
        ("log", "-n", "-1"),
        ("log", "--offset", "-1"),
    ],
)
def test_log_rejects_negative_paging_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_args: tuple[str, ...],
) -> None:
    """Negative -n or --offset exits with a non-zero validation error."""
    _init_project(tmp_path, monkeypatch)

    result = _run(*bad_args)

    assert result.exit_code != 0


def test_log_help_documents_paging_and_compact_flags() -> None:
    """mementic log --help lists --n (0 for all), --offset, and -c/--compact."""
    output = _text(_ok("log", "--help"))

    assert "--n" in output
    assert "--offset" in output
    assert "--compact" in output
    assert "-c" in output
