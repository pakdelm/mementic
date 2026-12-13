"""CLI tests for list and history paging, untruncated slugs, and compact TSV output."""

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
    """Seed ``count`` ordered decisions."""
    with MementicStore(db_path=db_path) as store:
        for index in range(1, count + 1):
            store.add_decision(
                entry_id=f"decision-{index:02d}",
                title=f"Decision {index:02d}",
                rationale=f"Rationale {index:02d}",
                created_at=f"2026-01-01T00:{index:02d}:00+00:00",
            )


def _seed_constraints(db_path: Path, count: int) -> None:
    """Seed ``count`` ordered constraints."""
    with MementicStore(db_path=db_path) as store:
        for index in range(1, count + 1):
            store.add_constraint(
                entry_id=f"constraint-{index:02d}",
                description=f"Constraint {index:02d}",
                created_at=f"2026-01-01T00:{index:02d}:00+00:00",
            )


def _seed_entities(db_path: Path, count: int) -> None:
    """Seed one decision referencing ``count`` ordered entity paths."""
    paths = [f"src/mod_{index:02d}.py" for index in range(1, count + 1)]
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="entity-holder",
            title="Entity holder",
            rationale="Track paths",
            paths=paths,
            created_at="2026-01-01T00:00:00+00:00",
        )


def _seed_deprecations(db_path: Path, count: int) -> None:
    """Seed ``count`` decisions and deprecate them in timestamp order."""
    with MementicStore(db_path=db_path) as store:
        for index in range(1, count + 1):
            entry_id = f"dep-{index:02d}"
            store.add_decision(
                entry_id=entry_id,
                title=f"Dep {index:02d}",
                rationale=f"Rationale {index:02d}",
                created_at=f"2026-01-01T00:{index:02d}:00+00:00",
            )
            store.deprecate(
                "decision",
                entry_id,
                reason=f"reason-{index:02d}",
            )


def test_list_decisions_paginates_forty_five_entries_newest_first_with_footers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list decisions steps newest-first with -n/--n and --offset and emits exact footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 45)

    first = _text(_ok("list", "decisions"))
    assert "Decisions (20 of 45)" in first
    assert "decision-45" in first
    assert "decision-26" in first
    assert "decision-25" not in first
    assert "Showing 1-20 of 45. Next: mementic list decisions -n 20 --offset 20" in first

    second = _text(_ok("list", "decisions", "-n", "20", "--offset", "20"))
    assert "Decisions (20 of 45)" in second
    assert "decision-25" in second
    assert "decision-06" in second
    assert "decision-26" not in second
    assert "Showing 21-40 of 45. Next: mementic list decisions -n 20 --offset 40" in second

    last = _text(_ok("list", "decisions", "--n", "20", "--offset", "40"))
    assert "Decisions (5 of 45)" in last
    assert "decision-05" in last
    assert "decision-01" in last
    assert "Showing 41-45 of 45." in last
    assert "Next:" not in last


def test_list_constraints_paginates_newest_first_with_footers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list constraints pages newest-first with exact next-page footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_constraints(db_path, 25)

    first = _text(_ok("list", "constraints"))
    assert "Constraints (20 of 25)" in first
    assert "constraint-25" in first
    assert "constraint-06" in first
    assert "constraint-05" not in first
    assert "Showing 1-20 of 25. Next: mementic list constraints -n 20 --offset 20" in first

    last = _text(_ok("list", "constraints", "--offset", "20"))
    assert "Constraints (5 of 25)" in last
    assert "constraint-05" in last
    assert "constraint-01" in last
    assert "Showing 21-25 of 25." in last
    assert "Next:" not in last


def test_list_entities_paginates_newest_first_with_footers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list entities pages newest-first with exact next-page footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_entities(db_path, 25)

    first = _text(_ok("list", "entities"))
    assert "Entities (20 of 25)" in first
    assert "src/mod_25.py" in first
    assert "src/mod_06.py" in first
    assert "src/mod_05.py" not in first
    assert "Showing 1-20 of 25. Next: mementic list entities -n 20 --offset 20" in first

    last = _text(_ok("list", "entities", "--offset", "20"))
    assert "Entities (5 of 25)" in last
    assert "src/mod_05.py" in last
    assert "src/mod_01.py" in last
    assert "Showing 21-25 of 25." in last
    assert "Next:" not in last


def test_history_without_id_paginates_newest_first_with_footers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """history without ID pages newest-first with exact next-page footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_deprecations(db_path, 25)

    first = _text(_ok("history"))
    assert "Deprecation history (20 of 25)" in first
    assert "dep-25" in first
    assert "dep-06" in first
    assert "dep-05" not in first
    assert "Showing 1-20 of 25. Next: mementic history -n 20 --offset 20" in first

    last = _text(_ok("history", "--offset", "20"))
    assert "Deprecation history (5 of 25)" in last
    assert "dep-05" in last
    assert "dep-01" in last
    assert "Showing 21-25 of 25." in last
    assert "Next:" not in last


def test_history_with_id_paginates_chain_and_preserves_resolved_id_in_footer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """history <id> pages long replacement chains and keeps resolved ID in the footer."""
    db_path = _init_project(tmp_path, monkeypatch)
    with MementicStore(db_path=db_path) as store:
        for index in range(1, 27):
            store.add_decision(
                entry_id=f"chain-{index:02d}",
                title=f"Chain {index:02d}",
                rationale="Step",
                created_at=f"2026-01-01T00:{index:02d}:00+00:00",
            )
        for index in range(1, 26):
            store.deprecate(
                "decision",
                f"chain-{index:02d}",
                replaced_by=f"chain-{index + 1:02d}",
                reason=f"step-{index:02d}",
            )

    first = _text(_ok("history", "chain-01"))
    assert "History: chain-01" in first
    assert "step-01" in first
    assert "step-20" in first
    assert "step-21" not in first
    assert "Showing 1-20 of 25. Next: mementic history chain-01 -n 20 --offset 20" in first

    last = _text(_ok("history", "chain-01", "--offset", "20"))
    assert "step-21" in last
    assert "step-25" in last
    assert "Showing 21-25 of 25." in last
    assert "Next:" not in last


@pytest.mark.parametrize(
    ("seeder", "cmd", "expected_marker"),
    [
        (_seed_decisions, ("list", "decisions", "-n", "0"), "Decisions (25 of 25)"),
        (_seed_constraints, ("list", "constraints", "-n", "0"), "Constraints (25 of 25)"),
        (_seed_entities, ("list", "entities", "-n", "0"), "Entities (25 of 25)"),
        (_seed_deprecations, ("history", "-n", "0"), "Deprecation history (25 of 25)"),
    ],
)
def test_n_zero_returns_all_entries_without_footer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seeder: object,
    cmd: tuple[str, ...],
    expected_marker: str,
) -> None:
    """Passing -n 0 shows all entries and omits the pagination footer."""
    db_path = _init_project(tmp_path, monkeypatch)
    assert callable(seeder)
    seeder(db_path, 25)

    output = _text(_ok(*cmd))

    assert expected_marker in output
    assert "Showing " not in output
    assert "Next:" not in output


def test_list_decisions_n_zero_with_offset_emits_range_only_footer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passing -n 0 with --offset > 0 displays remaining items and a range-only footer."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 25)

    output = _text(_ok("list", "decisions", "-n", "0", "--offset", "20"))

    assert "Decisions (5 of 25)" in output
    assert "decision-05" in output
    assert "decision-06" not in output
    assert "Showing 21-25 of 25." in output
    assert "Next:" not in output


@pytest.mark.parametrize(
    ("seeder", "cmd", "empty_msg"),
    [
        (_seed_decisions, ("list", "decisions", "--offset", "10"), "No decisions found."),
        (_seed_constraints, ("list", "constraints", "--offset", "10"), "No constraints found."),
        (_seed_entities, ("list", "entities", "--offset", "10"), "No entities found."),
        (_seed_deprecations, ("history", "--offset", "10"), "No deprecation history recorded yet."),
    ],
)
def test_offset_beyond_total_prints_range_hint_not_empty_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seeder: object,
    cmd: tuple[str, ...],
    empty_msg: str,
) -> None:
    """When offset >= total on non-empty results, Rich output prints the offset hint."""
    db_path = _init_project(tmp_path, monkeypatch)
    assert callable(seeder)
    seeder(db_path, 3)

    output = _text(_ok(*cmd))

    assert empty_msg not in output
    assert "No entries at offset 10 (3 total)." in output


def test_list_decisions_filtered_status_uses_filtered_total_and_preserves_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--status filter sets page total to the filtered count and keeps --status in Next."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 30)
    with MementicStore(db_path=db_path) as store:
        for index in range(1, 26):
            store.deprecate("decision", f"decision-{index:02d}")

    output = _text(_ok("list", "decisions", "--status", "deprecated"))

    assert "Decisions (20 of 25)" in output
    assert (
        "Showing 1-20 of 25. Next: mementic list decisions --status deprecated -n 20 --offset 20"
        in output
    )


def test_list_constraints_filtered_status_uses_filtered_total_and_preserves_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list constraints --status uses filtered total and preserves --status in Next."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_constraints(db_path, 30)
    with MementicStore(db_path=db_path) as store:
        for index in range(1, 26):
            store.deprecate("constraint", f"constraint-{index:02d}")

    output = _text(_ok("list", "constraints", "--status", "deprecated"))

    assert "Constraints (20 of 25)" in output
    assert (
        "Showing 1-20 of 25. Next: mementic list constraints --status deprecated -n 20 --offset 20"
        in output
    )


def test_list_entities_stale_uses_filtered_total_and_preserves_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list entities --stale uses stale count as total and preserves --stale in Next."""
    db_path = _init_project(tmp_path, monkeypatch)
    live_file = tmp_path / "live.py"
    live_file.write_text("# ok\n", encoding="utf-8")
    stale_paths = [f"missing_{index:02d}.py" for index in range(1, 26)]
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="mixed-paths",
            title="Mixed",
            rationale="Test stale filtering",
            paths=["live.py", *stale_paths],
            created_at="2026-01-01T00:00:00+00:00",
        )

    output = _text(_ok("list", "entities", "--stale"))

    assert "Entities (20 of 25)" in output
    assert "live.py" not in output
    assert "Showing 1-20 of 25. Next: mementic list entities --stale -n 20 --offset 20" in output


def test_rich_tables_never_ellipsize_long_slugs_successors_or_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list and history Rich tables render full slugs, successors, and paths without ellipsis."""
    db_path = _init_project(tmp_path, monkeypatch)
    long_dec = "long-decision-slug-over-twenty-four-chars-01"
    long_succ = "long-successor-slug-over-twenty-four-chars-02"
    long_con = "long-constraint-slug-over-thirty-characters-03"
    long_path = "packages/deeply/nested/subsystem/module_with_a_very_long_filename.py"
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id=long_dec,
            title="Long title over twenty four chars",
            rationale="Old",
            paths=[long_path],
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_decision(
            entry_id=long_succ,
            title="Successor",
            rationale="New",
            created_at="2026-01-01T01:00:00+00:00",
        )
        store.add_constraint(
            entry_id=long_con,
            description="Constraint description over thirty six chars",
            enforced_by=long_succ,
            created_at="2026-01-01T02:00:00+00:00",
        )
        store.deprecate("decision", long_dec, replaced_by=long_succ, reason="migrated")

    dec_out = _text(_ok("list", "decisions", "--status", "deprecated"))
    con_out = _text(_ok("list", "constraints"))
    ent_out = _text(_ok("list", "entities"))
    hist_all_out = _text(_ok("history"))
    hist_id_out = _text(_ok("history", long_dec))

    assert long_dec in dec_out and long_succ in dec_out
    assert "..." not in dec_out
    assert long_con in con_out and long_succ in con_out
    assert "..." not in con_out
    assert long_path in ent_out
    assert "..." not in ent_out
    assert long_dec in hist_all_out
    assert "..." not in hist_all_out
    assert long_dec in hist_id_out and long_succ in hist_id_out
    assert "..." not in hist_id_out


def test_rich_tables_fold_rather_than_ellipsize_on_narrow_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When a slug exceeds column space on narrow terminals, Rich folds without ellipsis."""
    monkeypatch.setattr("mementic.console.console._width", 80)
    db_path = _init_project(tmp_path, monkeypatch)
    long_dec = "very-long-decision-slug-identifier-that-must-fold-never-ellipsize"
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id=long_dec,
            title="Short",
            rationale="Old",
            created_at="2026-01-01T00:00:00+00:00",
        )

    output = _text(_ok("list", "decisions"))

    assert "..." not in output
    data_lines = [line for line in output.splitlines() if line.startswith("│") and "ID" not in line]
    id_only = re.sub(r"(\[OK\]|2026-01-01|Short|[│\s─]+)", "", "".join(data_lines))
    assert id_only == long_dec


def test_query_search_never_ellipsizes_slugs_or_columns_on_narrow_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Human mementic query folds long IDs, titles, rationales, descriptions, and successors."""
    monkeypatch.setattr("mementic.console.console._width", 80)
    db_path = _init_project(tmp_path, monkeypatch)
    dec_id = "dec-query-fold-slug-exactly-forty-chars1"
    dec_succ_id = "dec-succ-fold-slug-exactly-forty-chars02"
    con_id = "con-query-fold-slug-exactly-forty-chars3"
    con_succ_id = "con-succ-fold-slug-exactly-forty-chars04"
    dec_title = "DecisionTitleTokenForFoldCheck"
    dec_rationale = "queryfoldtoken decision rationale payload"
    con_desc = "queryfoldtoken constraint description payload"
    dec_succ_title = "DecSuccessorLabel"
    con_succ_title = "ConSuccessorLabel"

    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id=dec_id,
            title=dec_title,
            rationale=dec_rationale,
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_decision(
            entry_id=dec_succ_id,
            title=dec_succ_title,
            rationale="Successor rationale",
            created_at="2026-01-01T01:00:00+00:00",
        )
        store.deprecate("decision", dec_id, replaced_by=dec_succ_id, reason="superseded")
        store.add_constraint(
            entry_id=con_id,
            description=con_desc,
            created_at="2026-01-01T02:00:00+00:00",
        )
        store.add_decision(
            entry_id=con_succ_id,
            title=con_succ_title,
            rationale="Constraint successor rationale",
            created_at="2026-01-01T03:00:00+00:00",
        )
        store.deprecate("constraint", con_id, replaced_by=con_succ_id, reason="superseded")

    result = runner.invoke(app, ["query", "queryfoldtoken"], env={"COLUMNS": "80"})
    assert result.exit_code == 0, _text(result)
    output = _text(result)

    assert "…" not in output
    assert "..." not in output
    assert "Match" not in output
    assert "Rationale" in output

    lines = output.splitlines()

    def _extract_columns(section_heading: str, headers: tuple[str, ...]) -> list[str]:
        start = next(i for i, line in enumerate(lines) if section_heading in line)
        header_line = lines[start + 1]
        starts = [header_line.index(name) for name in headers]
        ends = [*starts[1:], header_line.rindex("│")]
        body_lines: list[str] = []
        for line in lines[start + 3 :]:
            if not line.startswith("│") or not line.strip("│ "):
                break
            body_lines.append(line)
        return [
            " ".join(
                line[col_start:col_end].strip()
                for line in body_lines
                if line[col_start:col_end].strip()
            )
            for col_start, col_end in zip(starts, ends, strict=True)
        ]

    dec_cols = _extract_columns("Decisions (1)", ("ID", "Title", "Rationale", "Superseded By"))
    assert re.sub(r"\s+", "", dec_cols[0]) == dec_id
    assert re.sub(r"\s+", "", dec_cols[1]) == dec_title
    assert dec_cols[2] == dec_rationale
    assert re.sub(r"\s+", "", dec_cols[3]) == f"{dec_succ_id}({dec_succ_title})"

    con_cols = _extract_columns("Constraints (1)", ("ID", "Description", "Superseded By"))
    assert re.sub(r"\s+", "", con_cols[0]) == con_id
    assert con_cols[1] == con_desc
    assert re.sub(r"\s+", "", con_cols[2]) == f"{con_succ_id}({con_succ_title})"


def test_list_decisions_accepted_preserves_status_flag_in_footer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list decisions --status accepted uses live count and keeps --status accepted in Next."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_decisions(db_path, 26)
    with MementicStore(db_path=db_path) as store:
        store.deprecate("decision", "decision-01")

    output = _text(_ok("list", "decisions", "--status", "accepted"))

    assert "Decisions (20 of 25)" in output
    assert (
        "Showing 1-20 of 25. Next: mementic list decisions --status accepted -n 20 --offset 20"
        in output
    )


def test_list_decisions_compact_emits_fixed_tsv_columns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list decisions -c emits status, id, date, title (and superseded_by when deprecated)."""
    db_path = _init_project(tmp_path, monkeypatch)
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="first-decision",
            title="[tag] First\nline\twith\u2014dash",
            rationale="R1",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_decision(
            entry_id="second-decision",
            title="Second decision",
            rationale="R2",
            created_at="2026-01-02T00:00:00+00:00",
        )
        store.deprecate("decision", "first-decision")

    all_res = _ok("list", "decisions", "-c")
    assert "\x1b[" not in all_res.stdout
    assert "Decisions (" not in all_res.stdout
    assert r"\[tag]" not in all_res.stdout
    rows = [line.split("\t") for line in all_res.stdout.splitlines()]
    assert rows == [
        ["ok", "second-decision", "2026-01-02", "Second decision"],
        ["deprecated", "first-decision", "2026-01-01", "[tag] First line with--dash"],
    ]

    dep_res = _ok("list", "decisions", "--status", "deprecated", "--compact")
    dep_rows = [line.split("\t") for line in dep_res.stdout.splitlines()]
    assert dep_rows == [
        ["deprecated", "first-decision", "2026-01-01", "[tag] First line with--dash", "none"]
    ]


def test_list_constraints_compact_emits_fixed_tsv_columns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list constraints -c emits status, id, enforced_by, description (+ superseded_by)."""
    db_path = _init_project(tmp_path, monkeypatch)
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="use-sqlite",
            title="Use SQLite",
            rationale="Local",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_constraint(
            entry_id="c-no-enforcer",
            description="No\tenforcer",
            created_at="2026-01-01T01:00:00+00:00",
        )
        store.add_constraint(
            entry_id="c-enforced",
            description="Keep WAL mode",
            enforced_by="use-sqlite",
            created_at="2026-01-01T02:00:00+00:00",
        )
        store.deprecate("constraint", "c-no-enforcer", replaced_by="c-enforced")

    all_res = _ok("list", "constraints", "-c")
    assert "\x1b[" not in all_res.stdout
    assert "via " not in all_res.stdout
    rows = [line.split("\t") for line in all_res.stdout.splitlines()]
    assert rows == [
        ["ok", "c-enforced", "use-sqlite", "Keep WAL mode"],
        ["deprecated", "c-no-enforcer", "", "No enforcer"],
    ]

    dep_res = _ok("list", "constraints", "--status", "deprecated", "-c")
    dep_rows = [line.split("\t") for line in dep_res.stdout.splitlines()]
    assert dep_rows == [["deprecated", "c-no-enforcer", "", "No enforcer", "c-enforced"]]


def test_list_entities_compact_emits_status_and_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """list entities -c emits ok/stale status and path as 2-column TSV."""
    db_path = _init_project(tmp_path, monkeypatch)
    (tmp_path / "present.py").write_text("# exists\n", encoding="utf-8")
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="paths-dec",
            title="Paths",
            rationale="Test entities",
            paths=["present.py", "missing.py"],
            created_at="2026-01-01T00:00:00+00:00",
        )

    result = _ok("list", "entities", "-c")

    assert "\x1b[" not in result.stdout
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    assert rows == [
        ["stale", "missing.py"],
        ["ok", "present.py"],
    ]


def test_history_compact_emits_utc_four_column_tsv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """history -c and history <id> -c emit 4-column UTC TSV rows without panels or ANSI."""
    db_path = _init_project(tmp_path, monkeypatch)
    with MementicStore(db_path=db_path) as store:
        store.add_decision(
            entry_id="old-a",
            title="Old A",
            rationale="R1",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.add_decision(
            entry_id="new-b",
            title="New B",
            rationale="R2",
            created_at="2026-01-01T01:00:00+00:00",
        )
        monkeypatch.setattr("mementic.store.utc_now", lambda: "2026-01-02T05:30:00+02:00")
        store.deprecate(
            "decision",
            "old-a",
            replaced_by="new-b",
            reason="replaced\twith\nnew",
        )
        monkeypatch.setattr("mementic.store.utc_now", lambda: "2026-01-03T04:00:00+00:00")
        store.deprecate("decision", "new-b")

    all_res = _ok("history", "-c")
    assert "\x1b[" not in all_res.stdout
    assert "Deprecation history" not in all_res.stdout
    all_rows = [line.split("\t") for line in all_res.stdout.splitlines()]
    assert all_rows == [
        ["2026-01-03 04:00", "new-b", "none", ""],
        ["2026-01-02 03:30", "old-a", "new-b", "replaced with new"],
    ]

    id_res = _ok("history", "old-a", "-c")
    assert "\x1b[" not in id_res.stdout
    assert "History:" not in id_res.stdout
    id_rows = [line.split("\t") for line in id_res.stdout.splitlines()]
    assert id_rows == [
        ["2026-01-02 03:30", "old-a", "new-b", "replaced with new"],
        ["2026-01-03 04:00", "new-b", "none", ""],
    ]


@pytest.mark.parametrize(
    ("seeder", "cmd", "expected_col", "expected_values"),
    [
        (
            _seed_decisions,
            ("list", "decisions", "--compact", "-n", "2", "--offset", "1"),
            1,
            ["decision-04", "decision-03"],
        ),
        (
            _seed_constraints,
            ("list", "constraints", "--compact", "-n", "2", "--offset", "1"),
            1,
            ["constraint-04", "constraint-03"],
        ),
        (
            _seed_entities,
            ("list", "entities", "--compact", "-n", "2", "--offset", "1"),
            1,
            ["src/mod_04.py", "src/mod_03.py"],
        ),
        (
            _seed_deprecations,
            ("history", "--compact", "-n", "2", "--offset", "1"),
            1,
            ["dep-04", "dep-03"],
        ),
    ],
)
def test_compact_paging_respects_n_and_offset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seeder: object,
    cmd: tuple[str, ...],
    expected_col: int,
    expected_values: list[str],
) -> None:
    """Compact browsing commands honor --n and --offset newest-first without footers."""
    db_path = _init_project(tmp_path, monkeypatch)
    assert callable(seeder)
    seeder(db_path, 5)

    result = _ok(*cmd)

    assert "Showing" not in result.stdout
    assert [
        line.split("\t")[expected_col] for line in result.stdout.splitlines()
    ] == expected_values


@pytest.mark.parametrize(
    ("seed", "cmd"),
    [
        (False, ("list", "decisions", "-c")),
        (False, ("list", "constraints", "-c")),
        (False, ("list", "entities", "-c")),
        (False, ("history", "-c")),
        (False, ("history", "missing-id", "-c")),
        (True, ("list", "decisions", "-c", "--offset", "99")),
        (True, ("list", "constraints", "-c", "--offset", "99")),
        (True, ("list", "entities", "-c", "--offset", "99")),
        (True, ("history", "-c", "--offset", "99")),
    ],
)
def test_compact_empty_or_past_end_emits_zero_lines_and_exits_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seed: bool,
    cmd: tuple[str, ...],
) -> None:
    """Compact browsing commands emit zero lines and exit 0 when empty or offset >= total."""
    db_path = _init_project(tmp_path, monkeypatch)
    if seed:
        _seed_decisions(db_path, 2)
        _seed_constraints(db_path, 2)
        _seed_entities(db_path, 2)
        _seed_deprecations(db_path, 2)

    result = _ok(*cmd)

    assert result.stdout == ""


@pytest.mark.parametrize(
    "args",
    [
        ["list", "decisions", "-c"],
        ["list", "constraints", "-c"],
        ["list", "entities", "-c"],
        ["history", "-c"],
    ],
)
def test_compact_browsing_does_not_import_rich(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
) -> None:
    """Running list/history with -c skips importing rich and mementic.console."""
    db_path = _init_project(tmp_path, monkeypatch)
    _seed_deprecations(db_path, 1)
    _seed_constraints(db_path, 1)
    _seed_entities(db_path, 1)
    code = (
        "import sys\n"
        "from typer.testing import CliRunner\n"
        "from mementic.cli import app\n"
        f"result = CliRunner().invoke(app, {args!r})\n"
        "assert result.exit_code == 0, result.output\n"
        "assert result.stdout.strip(), result.stdout\n"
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
        ("list", "decisions", "-n", "-1"),
        ("list", "decisions", "--offset", "-1"),
        ("list", "constraints", "-n", "-1"),
        ("list", "constraints", "--offset", "-1"),
        ("list", "entities", "-n", "-1"),
        ("list", "entities", "--offset", "-1"),
        ("history", "-n", "-1"),
        ("history", "--offset", "-1"),
    ],
)
def test_browse_rejects_negative_paging_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_args: tuple[str, ...],
) -> None:
    """Negative -n or --offset exits with a non-zero validation error."""
    _init_project(tmp_path, monkeypatch)

    result = _run(*bad_args)

    assert result.exit_code != 0


@pytest.mark.parametrize(
    "help_args",
    [
        ("list", "decisions", "--help"),
        ("list", "constraints", "--help"),
        ("list", "entities", "--help"),
        ("history", "--help"),
        ("log", "--help"),
    ],
)
def test_browse_help_documents_paging_and_compact_flags(
    help_args: tuple[str, ...],
) -> None:
    """--help on browsing commands documents -n/--n (0 for all), --offset, and -c/--compact."""
    output = _text(_ok(*help_args))
    normalized = re.sub(r"[│\s]+", " ", output)

    assert "-n" in output
    assert "--n" in output
    assert "0 for all" in normalized
    assert "--offset" in output
    assert "--compact" in output
    assert "-c" in output


@pytest.mark.parametrize(
    ("help_args", "expected_flags", "min_prefix_mentions"),
    [
        (("deprecate", "--help"), ("--replaced-by",), 2),
        (("add", "constraint", "--help"), ("--decision-id",), 1),
        (("history", "--help"), (), 1),
    ],
)
def test_help_documents_unique_slug_prefix_resolution(
    help_args: tuple[str, ...],
    expected_flags: tuple[str, ...],
    min_prefix_mentions: int,
) -> None:
    """--help on deprecate, add constraint, and history documents unique slug-prefix resolution."""
    output = _text(_ok(*help_args))
    normalized = re.sub(r"[│\s]+", " ", output)

    for flag in expected_flags:
        assert flag in normalized
    assert normalized.count("unique prefix") >= min_prefix_mentions
    assert normalized.count("min 3 chars") >= min_prefix_mentions
