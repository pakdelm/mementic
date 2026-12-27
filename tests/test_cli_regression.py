"""End-to-end regression gate for the mementic CLI command surface.

Every test drives the real Typer app through ``typer.testing.CliRunner``
against an isolated temporary project directory (its own
``.mementic/rules/``), never a shared or mocked store. ``RuleStore`` is
opened directly only to assert resulting state, never to seed it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.inject import END_MARKER, START_MARKER, load_skill, load_template
from mementic.paths import archive_dir, resolve_base_dir, rules_dir
from mementic.store import RuleStore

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
        pass
    return _strip_ansi("\n".join(streams))


_CONSOLE_ENV = {"COLUMNS": "160"}
_REPO_ROOT = Path(__file__).resolve().parents[1]
_DOC_AND_TEMPLATE_PATHS: tuple[str, ...] = (
    "README.md",
    "SECURITY.md",
    "AGENTS.md",
    ".agent/rules/agy-adapters.md",
    "mementic/templates/enforcement.md",
    "mementic/templates/skills/mementic-extract-repo/SKILL.md",
    "mementic/templates/skills/mementic-extract-session/SKILL.md",
    "mementic/templates/skills/mementic-verify/SKILL.md",
    "docker/sbx-mementic/README.md",
    "scripts/sbx_smoke.py",
    "tests/test_docker_contract.py",
    "scripts/demo/terminal.tape",
)
_LEGACY_CLI_AND_STORAGE_TERMS: tuple[str, ...] = (
    "graph.db",
    "add decision",
    "add constraint",
    "list decisions",
    "list constraints",
    "list entities",
    "--replaced-by",
    "--graph-only",
    "--decisions",
    "--rationale",
    "--entity",
    "--decision-id",
    "enforced_by",
    "no mementic graph",
    "query keywords",
    "query search",
    "mementic log",
)


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force rich's render width to 160 for every test in this module."""
    monkeypatch.setattr("mementic.console.console._width", 160)


def _run(*args: str) -> Result:
    """Invoke the CLI app with the given argument vector."""
    return runner.invoke(app, list(args), env=_CONSOLE_ENV)


def _ok(*args: str) -> Result:
    """Invoke the CLI app, asserting a zero exit code."""
    result = _run(*args)
    assert result.exit_code == 0, f"command {list(args)} failed:\n{_text(result)}"
    return result


def _store() -> RuleStore:
    """Open the project store at the CWD rules directory."""
    base = resolve_base_dir()
    return RuleStore(rules_dir(base), archive_dir(base))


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
    ["init", "add", "reject", "deprecate", "query", "list", "status", "history", "check", "skill"],
)
def test_help_lists_top_level_command(command: str) -> None:
    result = _ok("--help")
    assert command in _text(result)


def test_help_does_not_mention_retired_commands() -> None:
    output = _text(_ok("--help"))
    assert "capture" not in output
    assert "\n  log " not in output


@pytest.mark.parametrize("subcommand", ["file", "files", "stats"])
def test_query_help_lists_subcommands(subcommand: str) -> None:
    output = _text(_ok("query", "--help"))
    assert subcommand in output
    for hidden in ("keywords", "search", "_query"):
        assert hidden not in output


def test_init_fresh_dir_creates_rules_dir(bare_dir: Path) -> None:
    result = _ok("init")
    assert "initialized" in _text(result).lower()
    assert (bare_dir / ".mementic" / "rules").is_dir()


def test_init_second_run_is_idempotent(project_dir: Path) -> None:
    result = _ok("init")
    assert "already exists" in _text(result)
    assert (project_dir / ".mementic" / "rules").is_dir()


def test_init_writes_agents_md_enforcement_block(bare_dir: Path) -> None:
    _ok("init")
    agents_md = bare_dir / "AGENTS.md"
    assert agents_md.exists()
    content = agents_md.read_text(encoding="utf-8")
    assert "<!-- mementic:start -->" in content
    assert "<!-- mementic:end -->" in content


def test_init_second_run_updates_section_in_place(bare_dir: Path) -> None:
    agents_md = bare_dir / "AGENTS.md"
    agents_md.write_text("# Keep me\n", encoding="utf-8")
    _ok("init")
    _ok("init")
    content = agents_md.read_text(encoding="utf-8")
    assert content.startswith("# Keep me\n")
    assert content.count("<!-- mementic:start -->") == 1


def test_add_rule_and_reject_roundtrip(project_dir: Path) -> None:
    _ok("add", "Use PostgreSQL", "--why", "ACID transactions", "-s", "db/config.py")
    _ok(
        "reject",
        "Use raw SQL string interpolation",
        "--why",
        "SQL injection risk",
        "--instead",
        "Use parameterized queries",
        "-s",
        "db/config.py",
    )
    store = _store()
    rule = store.get_rule("use-postgresql")
    assert rule is not None
    assert rule.kind == "rule"
    assert rule.scope == ["db/config.py"]

    rejected = store.get_rule("use-raw-sql-string-interpolation")
    assert rejected is not None
    assert rejected.kind == "rejected"
    assert rejected.instead == "Use parameterized queries"


def test_add_duplicate_slug_fails_cleanly(project_dir: Path) -> None:
    _ok("add", "Use PostgreSQL", "--why", "ACID transactions")
    result = _run("add", "Use PostgreSQL", "--why", "Different rationale")
    assert result.exit_code == 1
    assert "already exists" in _text(result)


def test_deprecate_rule_moves_to_archive_and_handles_markup(project_dir: Path) -> None:
    _ok("add", "Use SQLite", "--why", "Simple")
    result = _ok("deprecate", "use-sqlite", "-r", "moved to [postgres]")
    output = _text(result)
    assert "Deprecated use-sqlite" in output
    assert "[postgres]" in output
    assert "Summary:" not in output
    assert _store().get_rule("use-sqlite", include_archived=False) is None
    archived = _store().get_rule("use-sqlite", include_archived=True)
    assert archived is not None
    assert archived.deprecated_reason == "moved to [postgres]"


def test_deprecate_nonexistent_id_fails_cleanly(project_dir: Path) -> None:
    result = _run("deprecate", "no-such-[slug]")
    assert result.exit_code == 1
    assert "no-such-[slug]" in _text(result)


def test_deprecate_multiple_ids_reports_summary(project_dir: Path) -> None:
    _ok("add", "Rule Alpha", "--why", "Why A")
    _ok("add", "Rule Beta", "--why", "Why B")
    result = _ok("deprecate", "rule-alpha", "rule-beta", "-r", "cleanup")
    output = _text(result)
    assert "Deprecated rule-alpha" in output
    assert "Deprecated rule-beta" in output
    assert "Summary: 2 deprecated" in output


def test_status_reports_empty_store_and_counts(project_dir: Path) -> None:
    empty_out = _text(_ok("status"))
    assert "0 rules, 0 rejected, 0 archived" in empty_out
    assert ".mementic/rules" in empty_out
    assert project_dir.as_posix() not in empty_out

    _ok("add", "Rule One", "--why", "Why")
    _ok("reject", "Bad Idea", "--why", "Risky")
    counts_out = _text(_ok("status"))
    assert "1 rules, 1 rejected, 0 archived" in counts_out


def test_status_missing_instruction_files_warns_and_exits_zero(project_dir: Path) -> None:
    (project_dir / "AGENTS.md").unlink()
    result = _run("status")
    assert result.exit_code == 0
    output = _text(result)
    assert "[WARN]" in output
    assert "[FAIL]" not in output


def test_status_malformed_rule_reports_failure(project_dir: Path) -> None:
    (project_dir / ".mementic" / "rules" / "bad.md").write_text("no frontmatter", encoding="utf-8")
    result = _run("status")
    assert result.exit_code == 1
    assert "[FAIL]" in _text(result)
    assert "bad.md" in _text(result)


def test_query_direct_porter_stemming_and_empty_unrelated(project_dir: Path) -> None:
    _ok(
        "add",
        "Authenticate API requests with stateless tokens",
        "--why",
        "Avoids centralized session bottlenecks",
    )
    _ok(
        "reject",
        "Store authentication sessions in memory",
        "--why",
        "Breaks multi-worker deployments",
        "--instead",
        "Use signed JWT tokens",
    )

    # Porter stemming: 'authenticating' matches 'Authenticate' / 'authentication'
    stem_out = _text(_ok("query", "-c", "authenticating"))
    assert "[mementic: 2 of 2 rules |" in stem_out
    assert "Authenticate API requests with stateless tokens" in stem_out
    assert "REJECTED: Store authentication sessions in memory" in stem_out

    # Unrelated topic returns 0 matches cleanly.
    miss_out = _text(_ok("query", "-c", "xylophone"))
    assert "[mementic: 0 of 0 rules |" in miss_out


def test_query_file_and_stats_on_seeded_store(project_dir: Path) -> None:
    target = project_dir / "src" / "auth.py"
    target.parent.mkdir()
    target.write_text("x = 1\n", encoding="utf-8")
    _ok("add", "Validate JWT signatures", "--why", "Security", "-s", "src/auth.py")

    file_out = _text(_ok("query", "file", "src/auth.py", "-c"))
    assert "[mementic: 1 rules | src/auth.py]" in file_out
    assert "Validate JWT signatures" in file_out

    unrelated_out = _text(_ok("query", "file", "src/other.py", "-c"))
    assert "[mementic: 0 rules | src/other.py]" in unrelated_out

    stats_out = _text(_ok("query", "stats"))
    assert re.search(r"Rules\s+1\b", stats_out)
    assert re.search(r"Rejected\s+0\b", stats_out)
    assert re.search(r"Scoped paths\s+1\b", stats_out)
    assert re.search(r"Archived\s+0\b", stats_out)


def test_archived_rule_excluded_from_query_and_visible_in_history(project_dir: Path) -> None:
    _ok("add", "Legacy XML config", "--why", "Old format")
    _ok("deprecate", "legacy-xml-config")

    query_out = _text(_ok("query", "-c", "legacy xml"))
    assert "[mementic: 0 of 0 rules |" in query_out

    hist_out = _text(_ok("history"))
    assert "legacy-xml-config" in hist_out
    assert "no reason recorded" in hist_out


def test_unicode_round_trips_through_add_and_query(project_dir: Path) -> None:
    _ok("add", "Prefer café encoding UTF-8", "--why", "Supports naïve umlauts — everywhere")
    out = _text(_ok("query", "-c", "encoding"))
    assert "Prefer" in out
    assert "UTF-8" in out


def test_add_pathless_rule_and_query_roundtrip(project_dir: Path) -> None:
    _ok("add", "Never use bare except clauses", "--why", "Hides KeyboardInterrupt and bugs")
    rule = _store().get_rule("never-use-bare-except-clauses")
    assert rule is not None
    assert rule.scope == []
    out = _text(_ok("query", "-c", "bare except"))
    assert "Never use bare except clauses" in out


def test_unknown_command_exits_nonzero() -> None:
    result = _run("totally-unknown-subcommand")
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "args",
    [
        ["add"],
        ["add", "Missing why"],
        ["reject"],
        ["reject", "Missing why"],
        ["deprecate"],
        ["query"],
        ["query", "file"],
        ["query", "files"],
    ],
)
def test_missing_required_arguments_exit_nonzero(project_dir: Path, args: list[str]) -> None:
    result = _run(*args)
    assert result.exit_code != 0


def test_docs_and_templates_drop_legacy_cli() -> None:
    """Updated docs, templates, and tooling contain no legacy CLI or SQLite store terms."""
    violations: list[str] = []
    for rel_path in _DOC_AND_TEMPLATE_PATHS:
        content = (_REPO_ROOT / rel_path).read_text(encoding="utf-8")
        for term in _LEGACY_CLI_AND_STORAGE_TERMS:
            if term in content:
                violations.append(f"{rel_path}: {term!r}")
    assert not violations, "Legacy terms found:\n" + "\n".join(violations)


def test_readme_matches_enforcement_template_and_omits_check_field() -> None:
    """README enforcement summary matches template verbatim and docs match current CLI/schema."""
    readme = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")
    expected_inner = (
        load_template().strip().removeprefix(START_MARKER).removesuffix(END_MARKER).strip()
    )

    match = re.search(
        r"### The enforcement contract \(summary\).*?```markdown\n(.*?)\n```",
        readme,
        re.DOTALL,
    )
    assert match is not None, "Missing enforcement contract markdown block in README.md"
    assert match.group(1) == expected_inner

    assert "optional `check`" not in readme
    assert "optional check" not in readme
    assert not re.search(r"(?m)^check:", readme)
    assert "mementic init --target" in readme
    assert "mementic check -c" in readme


def test_readme_documents_bundled_skills() -> None:
    """README documents multi-skill CLI and both repo and session extract skills."""
    readme = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")

    for expected in (
        "mementic-extract-repo",
        "mementic-extract-session",
        "mementic skill install",
        "mementic skill list",
        "mementic skill show",
    ):
        assert expected in readme, f"README.md missing {expected!r}"

    assert "default `mementic-extract`" not in readme


def test_skill_cli_install_and_show_verify(bare_dir: Path) -> None:
    """skill install and skill show mementic-verify work end-to-end without a store."""
    _ok("skill", "install")
    installed = bare_dir / ".agents" / "skills" / "mementic-verify" / "SKILL.md"
    assert installed.is_file()
    expected = load_skill("mementic-verify")
    assert installed.read_text(encoding="utf-8") == expected

    shown = _ok("skill", "show", "mementic-verify")
    assert shown.stdout == expected
    assert shown.stderr == ""


def test_readme_documents_mementic_verify_and_compliance_report() -> None:
    """README documents mementic-verify and shows a concise Compliance Report in Skills."""
    readme = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")

    match = re.search(
        r"## Skills \(optional\)\n(.*?)### The enforcement contract \(summary\)",
        readme,
        re.DOTALL,
    )
    assert match is not None, "Missing Skills (optional) section before enforcement summary"
    skills_section = match.group(1)

    for expected in (
        "mementic-extract-repo",
        "mementic-extract-session",
        "mementic-verify",
        "mementic skill show mementic-verify",
        "Compliance Report",
        "FAIL",
        "PASS",
        "Violations",
        "Revived Rejected Ideas",
    ):
        assert expected in skills_section, f"Skills section missing {expected!r}"
