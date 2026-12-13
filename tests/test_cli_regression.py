"""End-to-end regression gate for the mementic CLI command surface.

Every test drives the real Typer app through ``typer.testing.CliRunner``
against an isolated temporary project directory (its own
``.mementic/graph.db``), never a shared or mocked store. MementicStore is
opened directly only to assert resulting state, never to seed it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.paths import graph_db_path, resolve_base_dir
from mementic.store import MementicStore

runner = CliRunner()


def _strip_ansi(text: str) -> str:
    """Strip ANSI escape sequences so assertions are platform-agnostic."""
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)


def _text(result: Result) -> str:
    """Return combined, ANSI-stripped stdout+stderr of a CLI invocation."""
    streams = [result.output]
    try:
        streams.append(result.stderr)
    except ValueError:
        pass  # stderr mixed into stdout by this click version
    return _strip_ansi("\n".join(streams))


# Wide fixed console so rich never wraps or ellipsizes asserted content,
# regardless of the host terminal size under pytest-xdist workers.
_CONSOLE_ENV = {"COLUMNS": "160"}


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force rich's render width to 160 for every test in this module.

    Pinning ``Console._width`` directly is deterministic across platforms
    and CI runners, where the ``COLUMNS`` environment variable may be
    pre-set, ignored by the runner, or shadowed by terminal detection.
    """
    monkeypatch.setattr("mementic.console.console._width", 160)


def _run(*args: str) -> Result:
    """Invoke the CLI app with the given argument vector."""
    return runner.invoke(app, list(args), env=_CONSOLE_ENV)


def _ok(*args: str) -> Result:
    """Invoke the CLI app, asserting a zero exit code."""
    result = _run(*args)
    assert result.exit_code == 0, f"command {list(args)} failed:\n{_text(result)}"
    return result


def _store() -> MementicStore:
    """Open the project store at the CWD graph database."""
    return MementicStore(db_path=graph_db_path(resolve_base_dir()))


def _decision(entry_id: str):
    """Open the project store read-only and return one decision (or None)."""
    store = _store()
    try:
        return store.get_decision(entry_id)
    finally:
        store.close()


def _constraint(entry_id: str):
    """Open the project store read-only and return one constraint (or None)."""
    store = _store()
    try:
        return store.get_constraint(entry_id)
    finally:
        store.close()


@pytest.fixture()
def bare_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated empty project directory (no store yet)."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture()
def project_dir(bare_dir: Path) -> Path:
    """Isolated project directory with an initialized store."""
    _ok("init")
    return bare_dir


@pytest.mark.parametrize(
    "command",
    ["init", "add", "deprecate", "query", "list", "log", "status", "history", "check"],
)
def test_help_lists_top_level_command(command: str) -> None:
    result = _ok("--help")
    assert command in _text(result)


def test_help_does_not_mention_removed_capture_command() -> None:
    result = _ok("--help")
    assert "capture" not in _text(result)


@pytest.mark.parametrize("subcommand", ["decision", "constraint"])
def test_add_help_lists_subcommands(subcommand: str) -> None:
    result = _ok("add", "--help")
    assert subcommand in _text(result)


@pytest.mark.parametrize("subcommand", ["file", "files", "stats"])
def test_query_help_lists_subcommands(subcommand: str) -> None:
    result = _ok("query", "--help")
    output = _text(result)
    assert subcommand in output
    for hidden in ("keywords", "search", "_query"):
        assert hidden not in output


@pytest.mark.parametrize("subcommand", ["decisions", "constraints", "entities"])
def test_list_help_lists_subcommands(subcommand: str) -> None:
    result = _ok("list", "--help")
    assert subcommand in _text(result)


def test_init_fresh_dir_creates_graph_db(bare_dir: Path) -> None:
    result = _ok("init")
    assert "initialized" in _text(result).lower()
    assert (bare_dir / ".mementic" / "graph.db").exists()


def test_init_second_run_is_idempotent(project_dir: Path) -> None:
    result = _ok("init")
    assert "already exists" in _text(result)
    assert (project_dir / ".mementic" / "graph.db").exists()


def test_init_writes_agents_md_enforcement_block(bare_dir: Path) -> None:
    """init always syncs the enforcement block into AGENTS.md."""
    _ok("init")
    agents_md = bare_dir / "AGENTS.md"
    assert agents_md.exists()
    content = agents_md.read_text(encoding="utf-8")
    assert "Mementic Memory" in content
    assert "ALWAYS ACTIVE" in content


def test_init_second_run_updates_section_in_place(bare_dir: Path) -> None:
    """Re-running init updates the section without duplicating it."""
    _ok("init")
    _ok("init")
    content = (bare_dir / "AGENTS.md").read_text(encoding="utf-8")
    assert content.count("<!-- mementic:start -->") == 1
    assert content.count("<!-- mementic:end -->") == 1


def test_add_decision_new_slug_is_accepted(project_dir: Path) -> None:
    result = _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt tokens carry authentication claims")
    assert "added decision use-jwt-auth" in _text(result).lower()
    d = _decision("use-jwt-auth")
    assert d is not None
    # Live entries derive as accepted — no cached status column exists.
    store = _store()
    try:
        assert {x.id for x in store.get_live_decisions()} == {"use-jwt-auth"}
    finally:
        store.close()


def test_add_decision_identical_readd_is_skipped_as_duplicate(
    project_dir: Path,
) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt tokens carry authentication claims")
    result = _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt tokens carry authentication claims")
    output = _text(result)
    assert "skipped" in output.lower()
    assert "duplicate" in output.lower()
    # Original rationale survives untouched.
    d = _decision("use-jwt-auth")
    assert d is not None
    assert "carry" in d.rationale
    assert "rotated" not in d.rationale


def test_add_decision_same_title_new_rationale_deprecates_and_accepts(
    project_dir: Path,
) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt tokens carry authentication claims")
    result = _ok(
        "add",
        "decision",
        "Use Jwt Auth",
        "-r",
        "Rotated keys replace tokens with signed certificates",
    )
    output = _text(result)
    assert "deprecated" in output.lower()
    d = _decision("use-jwt-auth")
    assert d is not None
    assert "certificates" in d.rationale
    # The new incarnation derives as live despite the fresh tombstone row.
    store = _store()
    try:
        assert {x.id for x in store.get_live_decisions()} == {"use-jwt-auth"}
        records = store.get_deprecations_for_entry("decision", "use-jwt-auth")
        assert len(records) == 1
        assert records[0]["replaced_by"] == "use-jwt-auth"
    finally:
        store.close()


@pytest.mark.parametrize(
    ("second_rationale", "expected_outcome"),
    [
        # Identical text: 100% overlap >= threshold -> duplicate skip.
        ("Jwt tokens carry authentication claims across every service boundary", "skipped"),
        # One word changed out of ten: ~82% Jaccard overlap >= threshold
        # -> still a duplicate skip.
        ("Jwt tokens carry authentication claims across every service nightly", "skipped"),
        # Wholly different content -> deprecate old + accept new.
        ("Signed certificates replace bearer tokens entirely", "previous entry deprecated"),
    ],
    ids=["identical-duplicate", "near-duplicate", "changed-content"],
)
def test_add_decision_reports_outcome_per_disposition(
    project_dir: Path,
    second_rationale: str,
    expected_outcome: str,
) -> None:
    _ok(
        "add",
        "decision",
        "Use Jwt Auth",
        "-r",
        "Jwt tokens carry authentication claims across every service boundary",
    )
    result = _ok("add", "decision", "Use Jwt Auth", "-r", second_rationale)
    assert expected_outcome in _text(result).lower()


def test_add_constraint_new_description_is_accepted(project_dir: Path) -> None:
    result = _ok("add", "constraint", "Handlers must remain stateless", "-e", "src/api.py")
    assert "added constraint handlers-must-remain-stateless" in _text(result).lower()
    c = _constraint("handlers-must-remain-stateless")
    assert c is not None


def test_add_constraint_duplicate_description_is_skipped(project_dir: Path) -> None:
    desc = "Handlers must remain stateless"
    _ok("add", "constraint", desc, "-e", "src/api.py")
    result = _ok("add", "constraint", desc, "-e", "src/api.py")
    output = _text(result)
    assert "skipped" in output.lower()
    assert "duplicate" in output.lower()


def test_add_constraint_decision_id_links_constraint_to_decision(
    project_dir: Path,
) -> None:
    _ok(
        "add", "decision", "Adopt Postgres", "-r", "Relational integrity beats document stores here"
    )
    _ok(
        "add",
        "constraint",
        "Schema migrations are mandatory",
        "-e",
        "src/db.py",
        "-d",
        "adopt-postgres",
    )
    c = _constraint("schema-migrations-are-mandatory")
    assert c is not None
    assert c.enforced_by == "adopt-postgres"


def test_add_constraint_dangling_decision_id_fails_cleanly(
    project_dir: Path,
) -> None:
    """FK integrity: a -d referencing no decision errors without traceback."""
    result = _run(
        "add", "constraint", "Orphan rule here", "-e", "src/x.py", "-d", "no-such-decision"
    )
    output = _text(result)
    assert result.exit_code == 1
    assert "Error" in output
    assert "Traceback" not in output


def test_failed_readd_does_not_orphan_tombstone(project_dir: Path) -> None:
    """A constraint that survives a failed re-add stays live.

    Regression: the tombstone used to be committed before the successor
    insert, so a typo'd --decision-id on a re-add killed the original
    entry with no replacement and no revive command.
    """
    _ok("add", "constraint", "Schema migrations are mandatory", "-e", "src/db.py")
    result = _run(
        "add",
        "constraint",
        "Schema migrations must run before deploys",
        "--id",
        "schema-migrations-are-mandatory",
        "-e",
        "src/db.py",
        "-d",
        "no-such-decision",
    )
    output = _text(result)
    assert result.exit_code == 1
    assert "does not exist" in output
    # Original entry is untouched: live, not a tombstone.
    store = _store()
    try:
        assert store.is_deprecated("constraint", "schema-migrations-are-mandatory") is False
        surviving = store.get_constraint("schema-migrations-are-mandatory")
        assert surviving is not None
        assert surviving.description == "Schema migrations are mandatory"
    finally:
        store.close()
    listing = _ok("list", "constraints")
    assert "Schema migrations are mandatory" in _text(listing)


def test_deprecate_decision_by_slug_marks_it_deprecated(project_dir: Path) -> None:
    _ok(
        "add",
        "decision",
        "Use Monolith",
        "-r",
        "Single deployable keeps operations simple early on",
    )
    result = _ok("deprecate", "use-monolith", "-r", "Moved to services")
    assert "Deprecated use-monolith: Moved to services" in _text(result)
    listing = _ok("list", "decisions", "--status", "deprecated")
    assert "use-monolith" in _text(listing)


def test_deprecate_nonexistent_id_fails_cleanly(project_dir: Path) -> None:
    result = _run("deprecate", "no-such-id")
    assert result.exit_code == 1
    assert "not found" in _text(result).lower()


def test_deprecate_already_deprecated_is_graceful(project_dir: Path) -> None:
    _ok(
        "add",
        "decision",
        "Use Monolith",
        "-r",
        "Single deployable keeps operations simple early on",
    )
    _ok("deprecate", "use-monolith")
    result = _ok("deprecate", "use-monolith")
    assert "Skipped use-monolith: already deprecated" in _text(result)
    assert result.exit_code == 0


def test_deprecate_reports_each_result_and_summary(project_dir: Path) -> None:
    """Per-result lines replace the old count-only summary; exit stays 0."""
    _ok("add", "decision", "Alpha Rule", "-r", "Alpha rationale")
    _ok("add", "decision", "Beta Rule", "-r", "Beta rationale")
    result = _run("deprecate", "alpha-rule", "ghost-id", "beta-rule")
    output = _text(result)
    assert "Deprecated alpha-rule." in output
    assert "Deprecated beta-rule." in output
    assert "Error: ghost-id not found" in output
    assert "Summary: 2 deprecated, 1 not found" in output
    assert result.exit_code == 1


def test_deprecate_single_id_skips_summary(project_dir: Path) -> None:
    """A single-ID deprecate prints one line and no summary."""
    _ok("add", "decision", "Solo Rule", "-r", "Solo rationale")
    result = _ok("deprecate", "solo-rule", "-r", "obsolete")
    output = _text(result)
    assert "Deprecated solo-rule: obsolete" in output
    assert "Summary:" not in output
    assert result.exit_code == 0


def test_deprecate_reason_with_markup_characters_renders_literally(
    project_dir: Path,
) -> None:
    """Bracketed reasons print as typed, without Rich escape backslashes."""
    _ok("add", "decision", "Bracket Rule", "-r", "Bracket rationale")
    result = _ok("deprecate", "bracket-rule", "-r", "superseded by [v2] plan")
    output = _text(result)
    assert "superseded by [v2] plan" in output
    assert "\\[" not in output


def test_deprecate_unknown_id_with_markup_characters_renders_literally(
    project_dir: Path,
) -> None:
    """A missing ID with brackets prints as typed on stderr."""
    result = _run("deprecate", "[v2]")
    output = _text(result)
    assert "Error: [v2] not found" in output
    assert "\\[" not in output
    assert result.exit_code == 1


def test_query_search_no_matches_prints_sentence(project_dir: Path) -> None:
    """An empty search prints the echo line and a sentence, not an empty panel."""
    result = _ok("query", "search", "zzqxv")
    output = _text(result)
    assert 'No matches for "zzqxv".' in output
    assert "Search:" not in output


def test_status_reports_empty_graph_as_ok(project_dir: Path) -> None:
    """A freshly initialized graph passes the status check."""
    result = _ok("status")
    output = _text(result)
    assert "2/2 checks passed" in output
    assert "[FAIL]" not in output


def test_status_reports_graph_path_relative_to_cwd(project_dir: Path) -> None:
    """status names the graph relative to the working directory."""
    output = _text(_ok("status"))
    assert ".mementic/graph.db" in output
    assert project_dir.as_posix() not in output


def test_history_marks_empty_reason(project_dir: Path) -> None:
    """A tombstone without a reason shows a placeholder instead of a blank cell."""
    _ok("add", "decision", "Reasonless Rule", "-r", "Reasonless rationale")
    _ok("deprecate", "reasonless-rule")
    result = _ok("history", "reasonless-rule")
    output = _text(result)
    assert "no reason recorded" in output
    assert "2026-" in output  # timestamp uses the log format, not raw ISO
    assert "At (UTC)" in output


def test_entities_mark_live_and_dead_paths(project_dir: Path) -> None:
    """The entities list marks each path with the status icon pattern."""
    target = project_dir / "src" / "live.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1", encoding="utf-8")
    _ok("add", "decision", "Live Binding", "-r", "Live rationale", "-e", "src/live.py")
    _ok("add", "decision", "Dead Binding", "-r", "Dead rationale", "-e", "src/gone.py")
    output = _text(_ok("list", "entities"))
    assert "[OK]" in output
    assert "[FAIL]" in output


def test_log_title_shows_shown_of_total(project_dir: Path) -> None:
    """The log panel title reports shown entries against the total."""
    _ok("add", "decision", "Logged Rule", "-r", "Logged rationale")
    output = _text(_ok("log"))
    assert "Audit log (1 of 1)" in output


def test_log_title_counts_total_when_limit_applies(project_dir: Path) -> None:
    """A limited log run reports shown against total, not against the limit."""
    _ok("add", "decision", "Alpha Rule", "-r", "Alpha rationale")
    _ok("add", "decision", "Beta Rule", "-r", "Beta rationale")
    output = _text(_ok("log", "-n", "1"))
    assert "Audit log (1 of 2)" in output


def test_status_lists_entry_counts(project_dir: Path) -> None:
    """After entries are added the Graph hint shows the counts."""
    _ok("add", "decision", "Counted Rule", "-r", "Counted rationale")
    result = _ok("status")
    output = _text(result)
    assert "1 decisions" in output


def test_query_keywords_returns_matching_seeded_entries(project_dir: Path) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt authentication guards every endpoint")
    _ok("add", "constraint", "Sessions must stay stateless", "-e", "src/session.py")
    result = _ok("query", "keywords", "jwt", "authentication", "stateless")
    output = _text(result)
    assert "use-jwt-auth" in output
    assert "sessions-must-stay-stateless" in output


def test_query_keywords_nonsense_returns_no_matches_without_crash(
    project_dir: Path,
) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt authentication guards every endpoint")
    result = _ok("query", "keywords", "zzqxv", "wblrmp")
    output = _text(result)
    assert "use-jwt-auth" not in output


def test_query_keywords_max_tokens_override_truncates(project_dir: Path) -> None:
    """--max-tokens overrides both section budgets proportionally (Spec 30)."""
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt tokens carry authentication claims")
    _ok("add", "decision", "Jwt Refresh Flow", "-r", "Refresh tokens rotate jwt sessions nightly")
    _ok(
        "add",
        "decision",
        "Jwt Clock Skew",
        "-r",
        "Jwt token validation tolerates minor clock skew only",
    )
    _ok(
        "add",
        "decision",
        "Jwt Key Rotation",
        "-r",
        "Rotate jwt signing tokens before the quarterly audit window",
    )
    _ok(
        "add",
        "decision",
        "Jwt Audience Binding",
        "-r",
        "Every jwt token must pin its audience claim to one service",
    )
    _ok(
        "add",
        "decision",
        "Unrelated Note",
        "-r",
        "Completely different filler topic for corpus diversity",
    )
    full = _ok("query", "keywords", "jwt", "tokens")
    tiny = _ok("query", "keywords", "jwt", "tokens", "--max-tokens", "50")
    full_text = _text(full)
    tiny_text = _text(tiny)
    # Both runs honor the [mementic: ...] echo contract.
    for text in (full_text, tiny_text):
        assert "[mementic:" in text
    # The tiny budget renders fewer pack items than the default budgets
    # even with the min-shown floor: five long jwt decisions cannot all fit.
    assert tiny_text.count("(#") < full_text.count("(#")
    assert "below threshold" in tiny_text


def test_query_keywords_rejects_nonpositive_max_tokens(
    project_dir: Path,
) -> None:
    """--max-tokens < 1 exits non-zero with an actionable message."""
    result = _run("query", "keywords", "jwt", "--max-tokens", "0")
    assert result.exit_code != 0
    output = _text(result)
    assert "--max-tokens" in output
    assert "at least 1" in output


def test_query_file_rejects_nonpositive_max_tokens(project_dir: Path) -> None:
    """--max-tokens < 1 exits non-zero before opening the store."""
    result = _run("query", "file", "src/auth.py", "--max-tokens", "0")
    assert result.exit_code != 0
    assert "--max-tokens" in _text(result)


def test_query_file_finds_seeded_entry_by_path(project_dir: Path) -> None:
    # The file must exist on disk: dead paths are filtered lazily via a
    # filesystem check at read time (Spec 29), no pre-query cleanup scans.
    source = project_dir / "src" / "foo.py"
    source.parent.mkdir(parents=True)
    source.write_text("x = 1", encoding="utf-8")
    _ok(
        "add",
        "decision",
        "Track Auth Flow",
        "-r",
        "Central middleware owns the auth handshake",
        "-e",
        "src/foo.py",
    )
    result = _ok("query", "file", "src/foo.py")
    assert "track-auth-flow" in _text(result)


def test_query_file_unrelated_path_returns_empty(project_dir: Path) -> None:
    _ok(
        "add",
        "decision",
        "Track Auth Flow",
        "-r",
        "Central middleware owns the auth handshake",
        "-e",
        "src/foo.py",
    )
    result = _ok("query", "file", "src/unrelated.py")
    assert result.exit_code == 0
    assert "track-auth-flow" not in _text(result)


def test_query_search_finds_seeded_content_substring(project_dir: Path) -> None:
    _ok("add", "constraint", "Handlers must remain stateless", "-e", "src/api.py")
    result = _ok("query", "search", "stateless")
    output = _text(result)
    assert "handlers-must-remain-stateless" in output
    # No matching decisions -> the Decisions section is omitted entirely.
    assert "Decisions (" not in output


def test_query_stats_runs_clean_on_seeded_graph(project_dir: Path) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt authentication guards every endpoint")
    result = _ok("query", "stats")
    assert "Graph statistics" in _text(result)


def test_cli_command_closes_its_store(
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[MementicStore] = []
    original_close = MementicStore.close

    def tracking_close(self: MementicStore) -> None:
        closed.append(self)
        original_close(self)

    monkeypatch.setattr(MementicStore, "close", tracking_close)
    _ok("query", "stats")
    assert closed


def test_list_decisions_shows_seeded_entry(project_dir: Path) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt authentication guards every endpoint")
    result = _ok("list", "decisions")
    assert "use-jwt-auth" in _text(result)


def test_list_constraints_shows_seeded_entry(project_dir: Path) -> None:
    _ok("add", "constraint", "Handlers must remain stateless", "-e", "src/api.py")
    result = _ok("list", "constraints")
    assert "handlers-must-remain-stateless" in _text(result)


def test_list_entities_shows_entity_created_via_add(project_dir: Path) -> None:
    _ok(
        "add",
        "decision",
        "Track Auth Flow",
        "-r",
        "Central middleware owns the auth handshake",
        "-e",
        "src/foo.py",
    )
    result = _ok("list", "entities")
    assert "src/foo.py" in _text(result)


def test_list_rejects_invalid_status(project_dir: Path) -> None:
    result = _run("list", "decisions", "--status", "bogus")
    assert result.exit_code == 1
    assert "Invalid status" in _text(result)


def test_list_decisions_status_filter_excludes_deprecated(project_dir: Path) -> None:
    _ok(
        "add",
        "decision",
        "Keep Api Stable",
        "-r",
        "Public contract changes require a major version bump",
    )
    _ok(
        "add",
        "decision",
        "Drop Legacy Auth",
        "-r",
        "Legacy basic auth is replaced by token sessions",
    )
    _ok("deprecate", "drop-legacy-auth")
    result = _ok("list", "decisions", "--status", "accepted")
    output = _text(result)
    assert "keep-api-stable" in output
    assert "drop-legacy-auth" not in output


def test_status_healthy_bundle_exits_zero_with_checklist(project_dir: Path) -> None:
    result = _ok("status")
    output = _text(result)
    assert "Status" in output
    assert "checks passed" in output


def test_status_missing_agents_md_reports_failure(project_dir: Path) -> None:
    (project_dir / "AGENTS.md").unlink()
    result = _ok("status")
    assert "No enforcement section" in _text(result)


def test_status_corrupt_store_reports_failure(project_dir: Path) -> None:
    (project_dir / ".mementic" / "graph.db").write_bytes(b"not a database")
    result = _ok("status")
    assert "Could not load graph" in _text(result)


def test_log_lists_changes_newest_first(project_dir: Path) -> None:
    _ok("add", "decision", "Alpha Decision", "-r", "First recorded architectural choice")
    _ok("add", "decision", "Beta Decision", "-r", "Second recorded architectural choice")
    result = _ok("log")
    output = _text(result)
    assert "beta-decision" in output
    assert "alpha-decision" in output
    assert output.index("beta-decision") < output.index("alpha-decision")
    assert "Timestamp (UTC)" in output


def test_log_without_entries_prints_hint_and_exits_zero(project_dir: Path) -> None:
    result = _ok("log")
    assert "No changes recorded yet." in _text(result)


def test_unknown_command_exits_nonzero() -> None:
    result = _run("frobnicate")
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "args",
    [
        ("add", "decision"),
        ("add", "decision", "Title Only"),
        ("add", "constraint"),
        ("query", "file"),
        ("query", "keywords"),
        ("deprecate"),
    ],
    ids=[
        "decision-no-title",
        "decision-no-rationale",
        "constraint-no-description",
        "file-no-path",
        "keywords-no-keywords",
        "deprecate-no-id",
    ],
)
def test_missing_required_arguments_exit_nonzero(
    project_dir: Path,
    args: tuple[str, ...],
) -> None:
    result = _run(*args)
    assert result.exit_code != 0


def test_cross_type_slug_collision_exits_cleanly(project_dir: Path) -> None:
    """A constraint whose slug collides with a decision errors, no traceback."""
    _ok("add", "decision", "Use Postgres Now", "-r", "Proven reliability")
    result = _run("add", "constraint", "Use Postgres Now!", "-e", "src/db.py")
    output = _text(result)
    assert result.exit_code == 1
    assert "Error" in output
    assert "Traceback" not in output


def test_readd_after_deprecate_replaces_tombstone(project_dir: Path) -> None:
    """Deprecated entries never block re-adding; the add replaces them."""
    _ok("add", "decision", "Use Monolith", "-r", "Single deployable simplifies operations")
    _ok("deprecate", "use-monolith")
    result = _ok("add", "decision", "Use Monolith", "-r", "Single deployable simplifies operations")
    output = _text(result)
    assert "replaced deprecated" in output.lower()
    d = _decision("use-monolith")
    assert d is not None
    store = _store()
    try:
        assert {x.id for x in store.get_live_decisions()} == {"use-monolith"}
    finally:
        store.close()


def test_empty_rationale_readd_is_skipped_as_duplicate(project_dir: Path) -> None:
    """Two empty rationales overlap 1.0 → second is a duplicate skip."""
    _ok("add", "decision", "Empty Rationale Case", "-r", "")
    result = _ok("add", "decision", "Empty Rationale Case", "-r", "")
    assert "skipped" in _text(result).lower()


@pytest.mark.parametrize(
    "rationale",
    [
        "使用 JWT 进行身份验证 claims 🎫",
        "Ünïcödé rätionäle with accented characters",
    ],
)
def test_unicode_rationale_round_trips_through_add_and_search(
    project_dir: Path,
    rationale: str,
) -> None:
    """Non-ASCII rationales survive add and are findable via search."""
    _ok("add", "decision", "Unicode Auth", "-r", rationale)
    result = _ok("query", "search", rationale.split()[0])
    assert "Unicode Auth" in _text(result)


def test_query_keywords_prints_mementic_summary_line(project_dir: Path) -> None:
    _ok("add", "decision", "Use Jwt Auth", "-r", "Jwt tokens carry authentication claims")
    # A second unrelated entry keeps the query keyword rare, so its IDF is
    # positive and the pack has a real match to report (Spec 30 Phase 1).
    _ok(
        "add",
        "decision",
        "Unrelated Note",
        "-r",
        "Completely different filler topic for corpus diversity",
    )
    result = _ok("query", "keywords", "jwt", "auth")
    text = _text(result)
    line = next((ln for ln in text.splitlines() if "[mementic:" in ln), None)
    assert line is not None, f"no [mementic: ...] summary line in:\n{text}"
    assert re.search(
        r"\d+ of \d+ constraints, \d+ of \d+ decisions \| .+",
        line,
    ), f"summary line lacks compact shown/matched format: {line}"
    assert "1 of 1 decisions" in line


def test_query_file_prints_mementic_summary_line(project_dir: Path) -> None:
    (project_dir / "src").mkdir()
    (project_dir / "src" / "auth.py").write_text("# auth module\n")
    _ok(
        "add",
        "decision",
        "Guard Auth Module",
        "-r",
        "All requests pass through the auth module",
        "-e",
        "src/auth.py",
    )
    result = _ok("query", "file", "src/auth.py")
    text = _text(result)
    line = next((ln for ln in text.splitlines() if "[mementic:" in ln), None)
    assert line is not None, f"no [mementic: ...] summary line in:\n{text}"
    assert re.search(r"\d+ constraints, \d+ decisions \| src/auth\.py\]", line), (
        f"file summary line lacks compact format: {line}"
    )


def test_query_search_prints_mementic_summary_line(project_dir: Path) -> None:
    _ok("add", "constraint", "Handlers must remain stateless", "-e", "src/api.py")
    result = _ok("query", "search", "stateless")
    text = _text(result)
    line = next((ln for ln in text.splitlines() if "[mementic:" in ln), None)
    assert line is not None, f"no [mementic: ...] summary line in:\n{text}"
    assert re.search(r"\d+ constraints, \d+ decisions \| stateless\]", line), (
        f"search summary line lacks compact format: {line}"
    )


def test_history_without_id_lists_full_table_newest_first(
    project_dir: Path,
) -> None:
    _ok("add", "decision", "First Entry", "-r", "Alpha rationale for history")
    _ok("add", "decision", "Second Entry", "-r", "Beta rationale for history")
    _ok("deprecate", "first-entry", "-r", "obsolete now")
    _ok("deprecate", "second-entry", "-r", "also obsolete")
    output = _text(_ok("history"))
    assert "Deprecation history" in output
    assert "second-entry" in output and "first-entry" in output
    # Newest first: the later tombstone appears before the earlier one.
    assert output.index("second-entry") < output.index("first-entry")


def test_history_with_id_shows_reason_and_successor_chain(
    project_dir: Path,
) -> None:
    _ok("add", "decision", "Legacy Auth", "-r", "Basic auth guards every endpoint")
    _ok("add", "decision", "Token Auth", "-r", "Signed tokens replace basic auth entirely")
    _ok("deprecate", "legacy-auth", "-r", "insecure scheme")
    output = _text(_ok("history", "legacy-auth"))
    assert "legacy-auth" in output
    assert "insecure scheme" in output  # the written reason is echoed back
    assert "none" in output.lower()  # replaced_by NULL renders as none


def test_history_transitive_chain_prints_arrows(project_dir: Path) -> None:
    """Re-add cycles accumulate tombstone rows; history lists them all."""
    _ok("add", "decision", "Cache Layer", "-r", "In-process caching serves reads")
    _ok("deprecate", "cache-layer", "-r", "v1 out")
    # Re-add same slug: replace-path succession tombstone.
    _ok("add", "decision", "Cache Layer", "-r", "Distributed cache tier replaces process memory")
    output = _text(_ok("history", "cache-layer"))
    assert "cache-layer" in output
    assert "v1 out" in output  # prior incarnation's reason still visible
    assert "superseded by re-added entry" in output


def test_history_unknown_id_exits_zero_with_message(project_dir: Path) -> None:
    output = _text(_ok("history", "no-such-id"))
    assert "no-such-id" in output


def test_deprecated_entry_excluded_from_context_pack(project_dir: Path) -> None:
    """Derived liveness: tombstoned entries never reach keyword packs."""
    _ok("add", "decision", "Zebra Protocol", "-r", "Zebra routing handles every packet flow")
    _ok("deprecate", "zebra-protocol", "-r", "superseded")
    result = _ok("query", "keywords", "zebra")
    output = _text(result)
    assert "zebra-protocol" not in output
    # Compact echo (Spec 33 Phase 1): nothing live, nothing shown.
    assert "[mementic: 0 of 0 constraints, 0 of 0 decisions | zebra]" in output


def test_deprecate_with_replaced_by_records_successor(project_dir: Path) -> None:
    """A single successor lands in deprecations.replaced_by and the audit log."""
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "New Rule", "-r", "New rationale")
    result = _ok("deprecate", "old-rule", "--replaced-by", "new-rule", "-r", "moved")

    output = _text(result)
    assert "Deprecated old-rule (superseded by new-rule): moved" in output
    store = _store()
    try:
        records = store.get_deprecations_for_entry("decision", "old-rule")
        assert [record["replaced_by"] for record in records] == ["new-rule"]
        assert [record["reason"] for record in records] == ["moved"]
        assert json.loads(store.get_audit_entries(limit=1)[0]["details"])["replaced_by"] == (
            "new-rule"
        )
    finally:
        store.close()


def test_deprecate_missing_successor_exits_one_without_writing(project_dir: Path) -> None:
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "Other Rule", "-r", "Other rationale")
    store = _store()
    try:
        audit_before = store.count_audit_entries()
    finally:
        store.close()

    result = _run("deprecate", "old-rule", "other-rule", "--replaced-by", "ghost")

    assert result.exit_code == 1
    assert "Error: successor 'ghost' not found" in _text(result)
    store = _store()
    try:
        assert store.is_deprecated("decision", "old-rule") is False
        assert store.is_deprecated("decision", "other-rule") is False
        # The refused batch writes no tombstone for any id in the batch.
        assert store.get_all_deprecations() == []
        assert store.count_audit_entries() == audit_before
    finally:
        store.close()


def test_deprecate_deprecated_successor_exits_one_without_writing(project_dir: Path) -> None:
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "New Rule", "-r", "New rationale")
    _ok("deprecate", "new-rule")
    store = _store()
    try:
        audit_before = store.count_audit_entries()
    finally:
        store.close()

    result = _run("deprecate", "old-rule", "--replaced-by", "new-rule")

    assert result.exit_code == 1
    assert "Error: successor 'new-rule' is deprecated; name a live entry" in _text(result)
    store = _store()
    try:
        assert store.is_deprecated("decision", "old-rule") is False
        assert store.get_deprecations_for_entry("decision", "old-rule") == []
        assert store.count_audit_entries() == audit_before
    finally:
        store.close()


def test_deprecate_self_successor_exits_one_without_writing(project_dir: Path) -> None:
    _ok("add", "decision", "Alpha Rule", "-r", "Alpha rationale")
    _ok("add", "decision", "Beta Rule", "-r", "Beta rationale")
    store = _store()
    try:
        audit_before = store.count_audit_entries()
    finally:
        store.close()

    result = _run("deprecate", "alpha-rule", "beta-rule", "--replaced-by", "beta-rule")

    assert result.exit_code == 1
    assert "Error: successor 'beta-rule' is being deprecated in the same command" in _text(result)
    store = _store()
    try:
        assert store.is_deprecated("decision", "alpha-rule") is False
        assert store.is_deprecated("decision", "beta-rule") is False
        assert store.count_audit_entries() == audit_before
    finally:
        store.close()


def test_deprecate_merge_several_ids_one_successor(project_dir: Path) -> None:
    _ok("add", "decision", "Alpha Rule", "-r", "Alpha rationale")
    _ok("add", "decision", "Beta Rule", "-r", "Beta rationale")
    _ok("add", "decision", "New Rule", "-r", "New rationale")
    result = _ok(
        "deprecate", "alpha-rule", "beta-rule", "--replaced-by", "new-rule", "-r", "merged"
    )

    output = _text(result)
    assert "Deprecated alpha-rule (superseded by new-rule): merged" in output
    assert "Deprecated beta-rule (superseded by new-rule): merged" in output
    assert "Summary: 2 deprecated" in output
    store = _store()
    try:
        alpha = store.get_deprecations_for_entry("decision", "alpha-rule")
        beta = store.get_deprecations_for_entry("decision", "beta-rule")
        assert [record["replaced_by"] for record in alpha] == ["new-rule"]
        assert [record["replaced_by"] for record in beta] == ["new-rule"]
        assert [record["reason"] for record in alpha] == ["merged"]
        assert [record["reason"] for record in beta] == ["merged"]
    finally:
        store.close()


def test_deprecate_plain_output_unchanged(project_dir: Path) -> None:
    """Without --replaced-by the output shape is byte-identical to today."""
    _ok("add", "decision", "Alpha Rule", "-r", "Alpha rationale")
    _ok("add", "decision", "Beta Rule", "-r", "Beta rationale")
    result = _ok("deprecate", "alpha-rule", "beta-rule", "-r", "obsolete")

    output = _text(result)
    assert "Deprecated alpha-rule: obsolete" in output
    assert "Deprecated beta-rule: obsolete" in output
    assert "Summary: 2 deprecated" in output
    assert "superseded" not in output.lower()


def test_deprecate_split_lists_every_successor_in_history(project_dir: Path) -> None:
    """Deprecating one entry twice records both successors for history."""
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "First Rule", "-r", "First rationale")
    _ok("add", "decision", "Second Rule", "-r", "Second rationale")
    _ok("deprecate", "old-rule", "--replaced-by", "first-rule")
    _ok("deprecate", "old-rule", "--replaced-by", "second-rule")

    output = _text(_ok("history", "old-rule"))
    assert "old-rule -> first-rule, second-rule" in output


def test_query_search_shows_successor_id_and_title(project_dir: Path) -> None:
    """A deprecated search hit names its successor and the successor's title."""
    _ok("add", "decision", "Old Rule", "-r", "legacy authentication rationale")
    _ok("add", "decision", "New Rule", "-r", "modern authentication rationale")
    _ok("deprecate", "old-rule", "--replaced-by", "new-rule")

    output = _text(_ok("query", "search", "legacy"))

    assert "[mementic: 0 constraints, 1 decisions | legacy]" in output
    assert "Superseded By" in output
    row = next(line for line in output.splitlines() if "old-rule" in line)
    assert "new-rule (New Rule)" in row


def test_query_search_plain_entry_has_no_successor_cell(project_dir: Path) -> None:
    """A live search hit renders only the ID and title columns."""
    _ok("add", "decision", "Plain Rule", "-r", "unique plaintext marker")

    output = _text(_ok("query", "search", "plaintext"))

    assert "Superseded By" not in output
    assert "(missing)" not in output
    row = next(line for line in output.splitlines() if "plain-rule" in line)
    cells = [cell for cell in re.split(r"\s{2,}", row.strip("│ ").strip()) if cell]
    assert cells == ["plain-rule", "Plain Rule"]


def test_query_search_split_lists_both_successors(project_dir: Path) -> None:
    """Both successors of a split render on the deprecated entry's row."""
    _ok("add", "decision", "Old Rule", "-r", "legacy authentication rationale")
    _ok("add", "decision", "First Rule", "-r", "first replacement")
    _ok("add", "decision", "Second Rule", "-r", "second replacement")
    _ok("deprecate", "old-rule", "--replaced-by", "first-rule")
    _ok("deprecate", "old-rule", "--replaced-by", "second-rule")

    output = _text(_ok("query", "search", "legacy"))

    row = next(line for line in output.splitlines() if "old-rule" in line)
    cells = [cell for cell in re.split(r"\s{2,}", row.strip("│ ").strip()) if cell]
    assert cells == [
        "old-rule",
        "Old Rule",
        "first-rule (First Rule), second-rule (Second Rule)",
    ]


def test_deprecate_unknown_old_id_writes_known_ids_and_exits_one(project_dir: Path) -> None:
    """An unknown OLD is per-id; the successor check is the only global no-write gate."""
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "New Rule", "-r", "New rationale")

    result = _run("deprecate", "old-rule", "missing-rule", "--replaced-by", "new-rule")

    assert result.exit_code == 1
    output = _text(result)
    assert "Error: missing-rule not found" in output
    assert "Summary: 1 deprecated, 1 not found" in output
    store = _store()
    try:
        records = store.get_deprecations_for_entry("decision", "old-rule")
        assert len(records) == 1
        assert records[0]["replaced_by"] == "new-rule"
    finally:
        store.close()


def test_query_search_successor_column_is_per_section(project_dir: Path) -> None:
    """Only the section holding a successor gains the Superseded By column."""
    _ok("add", "decision", "Auth Decision", "-r", "Session authentication for every API")
    _ok("add", "decision", "New Rule", "-r", "Modern replacement")
    _ok(
        "add",
        "constraint",
        "Legacy Constraint requires basic authentication",
        "-e",
        "src/auth.py",
        "--id",
        "legacy-constraint",
    )
    _ok("deprecate", "legacy-constraint", "--replaced-by", "new-rule")

    output = _text(_ok("query", "search", "authentication"))

    assert "Superseded By" in output
    decision_row = next(line for line in output.splitlines() if "auth-decision" in line)
    decision_cells = [
        cell for cell in re.split(r"\s{2,}", decision_row.strip("│ ").strip()) if cell
    ]
    assert decision_cells == ["auth-decision", "Auth Decision"]
    constraint_row = next(line for line in output.splitlines() if "legacy-constraint" in line)
    constraint_cells = [
        cell for cell in re.split(r"\s{2,}", constraint_row.strip("│ ").strip()) if cell
    ]
    assert len(constraint_cells) == 3
    assert constraint_cells[2] == "new-rule (New Rule)"


def test_query_search_cross_type_constraint_successor(project_dir: Path) -> None:
    """A deprecated decision superseded by a constraint displays the constraint's description."""
    _ok("add", "decision", "Old Rule", "-r", "legacy authentication rationale")
    _ok("add", "constraint", "Tokens must remain stateless", "-e", "src/auth.py")
    _ok("deprecate", "old-rule", "--replaced-by", "tokens-must-remain-stateless")

    output = _text(_ok("query", "search", "legacy"))

    assert "Superseded By" in output
    row = next(line for line in output.splitlines() if "old-rule" in line)
    assert "tokens-must-remain-stateless (Tokens must remain stateless)" in row


def test_deprecate_replaced_by_without_reason_ends_with_period(project_dir: Path) -> None:
    """Deprecating with --replaced-by and no reason punctuates both confirmation lines."""
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "First Rule", "-r", "First rationale")
    _ok("add", "decision", "Second Rule", "-r", "Second rationale")

    first_result = _ok("deprecate", "old-rule", "--replaced-by", "first-rule")
    assert "Deprecated old-rule (superseded by first-rule)." in _text(first_result)

    second_result = _ok("deprecate", "old-rule", "--replaced-by", "second-rule")
    assert "Recorded successor second-rule for old-rule." in _text(second_result)


def test_list_decisions_deprecated_renders_split_successors(project_dir: Path) -> None:
    """list decisions --status deprecated renders all split successors without truncation."""
    _ok("add", "decision", "Old Rule", "-r", "Old rationale")
    _ok("add", "decision", "First Rule", "-r", "First rationale")
    _ok("add", "decision", "Second Rule", "-r", "Second rationale")
    _ok("deprecate", "old-rule", "--replaced-by", "first-rule")
    _ok("deprecate", "old-rule", "--replaced-by", "second-rule")

    output = _text(_ok("list", "decisions", "--status", "deprecated"))

    assert "Superseded By" in output
    row = next(line for line in output.splitlines() if "old-rule" in line)
    assert "first-rule, second-rule" in row
    assert "..." not in row


def test_history_split_and_transitive_chain_renders_trail_and_rows(
    project_dir: Path,
) -> None:
    """history renders the split-and-transitive trail and every tombstone row."""
    _ok("add", "decision", "a", "-r", "Rationale for a")
    _ok("add", "decision", "b", "-r", "Rationale for b")
    _ok("add", "decision", "c", "-r", "Rationale for c")
    _ok("add", "decision", "d", "-r", "Rationale for d")
    _ok("deprecate", "a", "--replaced-by", "b", "-r", "r1")
    _ok("deprecate", "a", "--replaced-by", "c", "-r", "r2")
    _ok("deprecate", "b", "--replaced-by", "d", "-r", "r3")

    output = _text(_ok("history", "a"))

    assert "a -> b, c -> d" in output
    rows = [
        tuple(cell for cell in re.split(r"\s{2,}", line.strip("│ ").strip()) if cell)
        for line in output.splitlines()
        if line.strip().startswith("│")
    ]
    entry_rows = [cells[1:] for cells in rows if len(cells) == 4 and cells[0] != "At (UTC)"]
    assert set(entry_rows) == {
        ("a", "b", "r1"),
        ("a", "c", "r2"),
        ("b", "d", "r3"),
    }


def test_query_direct_porter_stemming_and_empty_unrelated(project_dir: Path) -> None:
    """Direct query supports Porter stemming, compact titles, deterministic order, and empty results."""
    _ok(
        "add",
        "decision",
        "Redis Caching Layer",
        "-r",
        "We decided to cache session payloads in Redis for low latency",
    )
    _ok(
        "add",
        "decision",
        "Cache Invalidation Policy",
        "-r",
        "Explicit decision to invalidate cached keys on write",
    )
    cache_file = project_dir / "src" / "cache.py"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text("# cache module\n", encoding="utf-8")
    _ok(
        "add",
        "constraint",
        "Never cache secrets in plaintext",
        "-e",
        "src/cache.py",
    )

    stem_cache = _text(_ok("query", "-c", "caching"))
    assert stem_cache.count("[mementic:") == 1
    assert "- Redis Caching Layer:" in stem_cache
    assert "- Cache Invalidation Policy:" in stem_cache
    assert "never-cache-secrets-in-plaintext" in stem_cache

    stem_decide = _text(_ok("query", "-c", "decide"))
    assert "redis-caching-layer" in stem_decide

    stem_decisions = _text(_ok("query", "-c", "decisions"))
    assert "cache-invalidation-policy" in stem_decisions

    # Deterministic ordering across repeated runs.
    repeat = _text(_ok("query", "-c", "caching"))
    assert repeat == stem_cache

    # Clean empty result on unrelated query.
    unrelated = _text(_ok("query", "zzqxv", "wblrmp"))
    assert unrelated.count("[mementic:") == 1
    assert 'No matches for "zzqxv wblrmp".' in unrelated
    assert "redis-caching-layer" not in unrelated

    # Hidden aliases remain functional.
    assert "redis-caching-layer" in _text(_ok("query", "keywords", "caching", "-c"))
    assert "redis-caching-layer" in _text(_ok("query", "search", "caching"))


def test_add_pathless_constraint_and_query_roundtrip(
    project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pathless constraint added via CLI survives past grace window and renders without bound:."""
    api_file = project_dir / "src" / "api.py"
    api_file.parent.mkdir(parents=True, exist_ok=True)
    api_file.write_text("# api\n", encoding="utf-8")

    with monkeypatch.context() as mp:
        mp.setattr("mementic.entries.utc_now", lambda: "2020-01-01T00:00:00+00:00")
        add_res = _ok("add", "constraint", "All handlers must be stateless")
        _ok("add", "constraint", "Handlers must validate request payloads", "-e", "src/api.py")

    assert "added constraint all-handlers-must-be-stateless" in _text(add_res).lower()

    stored_pathless = _constraint("all-handlers-must-be-stateless")
    assert stored_pathless is not None
    assert stored_pathless.paths == []

    output = _text(_ok("query", "-c", "handlers"))
    lines = output.splitlines()
    pathless_line = next(line for line in lines if "all-handlers-must-be-stateless" in line)
    bound_line = next(line for line in lines if "handlers-must-validate-request-payloads" in line)
    assert "bound:" not in pathless_line
    assert "bound: src/api.py" in bound_line
