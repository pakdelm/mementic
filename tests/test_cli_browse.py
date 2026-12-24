"""CLI tests for flat ``list`` and ``history`` paging, filtering, and compact TSV output."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.models import Rule
from mementic.store import RuleStore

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


def _init_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RuleStore:
    """Create a rules-only project in ``tmp_path`` and chdir into it."""
    monkeypatch.chdir(tmp_path)
    _ok("init", "--rules-only")
    return RuleStore(tmp_path / ".mementic" / "rules", tmp_path / ".mementic" / "archive")


def _seed_rules(store: RuleStore, count: int) -> None:
    """Seed ``count`` ordered active rules."""
    for index in range(1, count + 1):
        store.write_rule(
            Rule(
                id=f"rule-{index:02d}",
                kind="rule" if index % 2 == 1 else "rejected",
                statement=f"Rule statement {index:02d}",
                why=f"Why {index:02d}",
                created_at=f"2026-01-01T00:{index:02d}:00Z",
            )
        )


def _seed_archived(store: RuleStore, count: int) -> None:
    """Seed ``count`` ordered archived rules."""
    for index in range(1, count + 1):
        store.write_rule(
            Rule(
                id=f"archived-{index:02d}",
                kind="rule" if index % 2 == 1 else "rejected",
                statement=f"Archived statement {index:02d}",
                why=f"Why {index:02d}",
                created_at="2026-01-01",
                archived=True,
                deprecated_at=f"2026-02-01T00:{index:02d}:00Z",
                deprecated_reason=f"reason {index:02d}",
            )
        )


def test_list_filters_by_kind_and_archived(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``mementic list`` supports ``--kind rule|rejected``, ``--archived``, paging, and ``-c``."""
    _init_project(tmp_path, monkeypatch)
    _ok("add", "Use dataclasses internally", "--why", "Lightweight", "--id", "use-dataclasses")
    _ok(
        "reject",
        "Use global mutable singleton",
        "--why",
        "Breaks test isolation",
        "--instead",
        "Inject dependencies",
        "--id",
        "no-global-singleton",
    )
    _ok("add", "Legacy rule", "--why", "Old", "--id", "legacy-rule")
    _ok("deprecate", "legacy-rule", "-r", "superseded")

    # Default active list includes both rule and rejected, excludes archived.
    active_tsv = _text(_ok("list", "-c")).strip().splitlines()
    assert len(active_tsv) == 2
    assert any(line.startswith("rule\tuse-dataclasses\t") for line in active_tsv)
    assert any(line.startswith("rejected\tno-global-singleton\t") for line in active_tsv)
    assert all("legacy-rule" not in line for line in active_tsv)

    # --kind rule
    only_rules = _text(_ok("list", "--kind", "rule", "-c")).strip().splitlines()
    assert len(only_rules) == 1
    assert only_rules[0].startswith("rule\tuse-dataclasses\t")

    # --kind rejected
    only_rejected = _text(_ok("list", "--kind", "rejected", "-c")).strip().splitlines()
    assert len(only_rejected) == 1
    assert only_rejected[0].startswith("rejected\tno-global-singleton\t")

    # --archived
    archived_tsv = _text(_ok("list", "--archived", "-c")).strip().splitlines()
    assert len(archived_tsv) == 1
    fields = archived_tsv[0].split("\t")
    assert fields[0] == "rule"
    assert fields[1] == "legacy-rule"
    assert fields[4] == "superseded"

    # Invalid --kind exits 1.
    bad = _run("list", "--kind", "bogus")
    assert bad.exit_code == 1
    assert "Invalid kind" in _text(bad)

    # Legacy subcommands are retired (extra positional arg rejected).
    for legacy in ("decisions", "constraints", "entities"):
        assert _run("list", legacy).exit_code != 0


def test_history_reads_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``mementic history`` lists archived rules and resolves active or archived rules by prefix."""
    _init_project(tmp_path, monkeypatch)
    _ok("add", "Keep API stateless", "--why", "Scales horizontally", "--id", "keep-api-stateless")
    _ok("add", "Legacy XML protocol", "--why", "Old clients", "--id", "legacy-xml-protocol")
    _ok("deprecate", "legacy-xml-protocol", "-r", "replaced by JSON")

    # Listing archived rules (default and compact).
    rich_all = _text(_ok("history"))
    assert "Archived rules (1 of 1)" in rich_all
    assert "legacy-xml-protocol" in rich_all
    assert "replaced by JSON" in rich_all
    assert "keep-api-stateless" not in rich_all

    compact_all = _text(_ok("history", "-c")).strip().splitlines()
    assert len(compact_all) == 1
    assert "legacy-xml-protocol" in compact_all[0]
    assert "replaced by JSON" in compact_all[0]

    # Resolving an archived rule by unique case-insensitive prefix.
    archived_detail = _text(_ok("history", "LEG"))
    assert "History: legacy-xml-protocol" in archived_detail
    assert "archived" in archived_detail
    assert "replaced by JSON" in archived_detail

    # Resolving an active rule by unique prefix.
    active_detail = _text(_ok("history", "keep-api"))
    assert "History: keep-api-stateless" in active_detail
    assert "active" in active_detail
    assert "Scales horizontally" in active_detail

    # Compact single-rule output.
    compact_one = _text(_ok("history", "leg", "-c")).strip().splitlines()
    assert len(compact_one) == 1
    assert compact_one[0].startswith("archived\trule\tlegacy-xml-protocol\t")


def test_list_paginates_forty_five_entries_newest_first_with_footers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init_project(tmp_path, monkeypatch)
    _seed_rules(store, 45)

    first_page = _text(_ok("list"))
    assert "Rules (20 of 45)" in first_page
    assert "rule-45" in first_page
    assert "rule-26" in first_page
    assert "rule-25" not in first_page
    assert first_page.index("rule-45") < first_page.index("rule-26")
    assert "Showing 1-20 of 45. Next: mementic list -n 20 --offset 20" in first_page

    second_page = _text(_ok("list", "-n", "20", "--offset", "20"))
    assert "Rules (20 of 45)" in second_page
    assert "rule-25" in second_page
    assert "rule-06" in second_page
    assert "Showing 21-40 of 45. Next: mementic list -n 20 --offset 40" in second_page

    third_page = _text(_ok("list", "-n", "20", "--offset", "40"))
    assert "Rules (5 of 45)" in third_page
    assert "rule-05" in third_page
    assert "rule-01" in third_page
    assert "Showing 41-45 of 45." in third_page
    assert "Next:" not in third_page


def test_list_archived_orders_by_deprecated_at_descending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``list --archived`` orders by ``deprecated_at`` descending, not ``created_at``."""
    store = _init_project(tmp_path, monkeypatch)
    # Created earlier, deprecated later -> must appear first.
    store.write_rule(
        Rule(
            id="older-created-newer-deprecated",
            kind="rule",
            statement="Created first, deprecated last",
            why="Why",
            created_at="2025-01-01",
            archived=True,
            deprecated_at="2026-12-20",
            deprecated_reason="retired later",
        )
    )
    # Created later, deprecated earlier -> must appear second.
    store.write_rule(
        Rule(
            id="newer-created-older-deprecated",
            kind="rule",
            statement="Created last, deprecated first",
            why="Why",
            created_at="2026-06-01",
            archived=True,
            deprecated_at="2026-07-01",
            deprecated_reason="retired earlier",
        )
    )

    compact_rows = _text(_ok("list", "--archived", "-c")).strip().splitlines()
    ids = [row.split("\t")[1] for row in compact_rows]
    assert ids == ["older-created-newer-deprecated", "newer-created-older-deprecated"]


def test_history_paginates_newest_first_with_footers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init_project(tmp_path, monkeypatch)
    _seed_archived(store, 25)

    first_page = _text(_ok("history"))
    assert "Archived rules (20 of 25)" in first_page
    assert "archived-25" in first_page
    assert "archived-06" in first_page
    assert "archived-05" not in first_page
    assert first_page.index("archived-25") < first_page.index("archived-06")
    assert "Showing 1-20 of 25. Next: mementic history -n 20 --offset 20" in first_page

    second_page = _text(_ok("history", "-n", "20", "--offset", "20"))
    assert "Archived rules (5 of 25)" in second_page
    assert "Showing 21-25 of 25." in second_page
    assert "Next:" not in second_page


def test_n_zero_returns_all_entries_without_footer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init_project(tmp_path, monkeypatch)
    _seed_rules(store, 25)

    output = _text(_ok("list", "-n", "0"))
    assert "Rules (25 of 25)" in output
    assert "Showing " not in output
    assert "Next:" not in output


def test_offset_beyond_total_prints_range_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init_project(tmp_path, monkeypatch)
    _seed_rules(store, 3)

    output = _text(_ok("list", "--offset", "10"))
    assert "No entries at offset 10 (3 total)." in output
    assert "No rules found." not in output


def test_list_filtered_kind_preserves_flag_in_footer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init_project(tmp_path, monkeypatch)
    _seed_rules(store, 10)  # 5 rule, 5 rejected

    output = _text(_ok("list", "--kind", "rejected", "-n", "2"))
    assert "Rules (2 of 5)" in output
    assert "Showing 1-2 of 5. Next: mementic list --kind rejected -n 2 --offset 2" in output


def test_rich_tables_never_ellipsize_long_slugs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path, monkeypatch)
    long_slug = "keep-all-cli-rendering-via-console-help"
    _ok("add", "Use console helpers", "--why", "Consistency", "--id", long_slug)

    output = _text(_ok("list"))
    assert long_slug in output
    assert "\u2026" not in output


def test_compact_empty_or_past_end_emits_zero_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _init_project(tmp_path, monkeypatch)
    assert _text(_ok("list", "-c")).strip() == ""
    assert _text(_ok("history", "-c")).strip() == ""

    _seed_rules(store, 3)
    assert _text(_ok("list", "--offset", "10", "-c")).strip() == ""


def test_compact_browsing_does_not_import_rich(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running ``list -c`` and ``history -c`` skips importing rich and mementic.console."""
    store = _init_project(tmp_path, monkeypatch)
    _seed_rules(store, 2)
    _seed_archived(store, 2)

    for argv in (["list", "-c"], ["list", "--archived", "-c"], ["history", "-c"]):
        code = (
            "import os, sys\n"
            f"os.chdir({str(tmp_path)!r})\n"
            "from typer.testing import CliRunner\n"
            "from mementic.cli import app\n"
            f"result = CliRunner().invoke(app, {argv!r})\n"
            "assert result.exit_code == 0, result.output\n"
            "assert 'rich' not in sys.modules, 'rich was imported'\n"
            "assert 'mementic.console' not in sys.modules, 'mementic.console was imported'\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, f"{argv}: {proc.stderr}"


@pytest.mark.parametrize(
    "args",
    [
        ["list", "-n", "-1"],
        ["list", "--offset", "-1"],
        ["history", "-n", "-1"],
        ["history", "--offset", "-1"],
    ],
)
def test_browse_rejects_negative_paging_options(args: list[str]) -> None:
    result = _run(*args)
    assert result.exit_code == 2


def test_browse_help_documents_flags() -> None:
    list_help = _text(_ok("list", "--help"))
    for token in ("--kind", "--archived", "--limit", "-n", "--offset", "-o", "--compact"):
        assert token in list_help

    history_help = _text(_ok("history", "--help"))
    for token in ("--limit", "-n", "--offset", "-o", "--compact", "prefix"):
        assert token in history_help

    assert _ok("list", "--limit", "1", "-o", "0", "-c").exit_code == 0
    assert _ok("history", "--limit", "1", "-o", "0", "-c").exit_code == 0


def test_list_orders_same_day_active_rules_by_id_ascending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Active rules created on the same day sort newest-first with ascending ID tie-break."""
    store = _init_project(tmp_path, monkeypatch)
    for rid, created in (
        ("oldest-rule", "2026-12-20"),
        ("z-same-day", "2026-12-24"),
        ("a-same-day", "2026-12-24"),
        ("m-same-day", "2026-12-24"),
    ):
        store.write_rule(
            Rule(
                id=rid,
                kind="rule",
                statement=f"Statement for {rid}",
                why="Why",
                created_at=created,
            )
        )

    compact_rows = _text(_ok("list", "-c")).strip().splitlines()
    ids = [row.split("\t")[1] for row in compact_rows]
    assert ids == ["a-same-day", "m-same-day", "z-same-day", "oldest-rule"]
