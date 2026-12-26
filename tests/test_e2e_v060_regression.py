"""End-to-end regression tests for the v0.6.0 plain-text rules store workflows."""

from __future__ import annotations

import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app
from mementic.inject import END_MARKER, START_MARKER

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATE_SCRIPT = REPO_ROOT / "scripts" / "migrate_graph_db.py"
CONSOLE_ENV = {"COLUMNS": "160"}
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

LEGACY_V5_DDL = """
CREATE TABLE decisions (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    rationale  TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE constraints (
    id          TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    enforced_by TEXT DEFAULT '' REFERENCES decisions(id),
    created_at  TEXT NOT NULL
);

CREATE TABLE entry_paths (
    entry_type TEXT NOT NULL CHECK (entry_type IN ('decision','constraint')),
    entry_id   TEXT NOT NULL,
    path       TEXT NOT NULL,
    PRIMARY KEY (entry_type, entry_id, path)
);

CREATE TABLE deprecations (
    entry_type  TEXT NOT NULL CHECK (entry_type IN ('decision','constraint')),
    entry_id    TEXT NOT NULL,
    replaced_by TEXT,
    reason      TEXT DEFAULT '',
    at          TEXT NOT NULL,
    PRIMARY KEY (entry_type, entry_id, at)
);
"""

runner = CliRunner()


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force Rich console width to 160 so asserted phrases never wrap."""
    monkeypatch.setattr("mementic.console.console._width", 160)


def _text(result: Result) -> str:
    """Return combined ANSI-stripped stdout and stderr for a CLI invocation."""
    streams = [result.output]
    try:
        streams.append(result.stderr)
    except ValueError:
        pass
    return ANSI_RE.sub("", "\n".join(streams))


def _run(*args: str) -> Result:
    """Invoke the mementic CLI with the given argument vector."""
    return runner.invoke(app, list(args), env=CONSOLE_ENV)


def _ok(*args: str) -> str:
    """Invoke the mementic CLI, assert exit code 0, and return plain text output."""
    result = _run(*args)
    output = _text(result)
    assert result.exit_code == 0, f"command {list(args)} failed:\n{output}"
    return output


def _git(cwd: Path, *args: str) -> None:
    """Run a git command in ``cwd`` and raise on non-zero exit."""
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(repo_dir: Path) -> None:
    """Initialize a Git repository with local committer identity."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.email", "e2e@example.com")
    _git(repo_dir, "config", "user.name", "E2E Tester")


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    """Capture every file path and raw byte payload under ``root``."""
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _extract_body(raw_markdown: str) -> str:
    """Return the Markdown body following the YAML frontmatter block."""
    assert raw_markdown.startswith("---\n")
    _, _, remainder = raw_markdown.partition("---\n")
    _, _, body = remainder.partition("\n---\n")
    return body


def _build_legacy_05x_graph_db(db_path: Path) -> None:
    """Create a realistic legacy 0.5.x schema-v5 SQLite database via raw sqlite3 DDL."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(LEGACY_V5_DDL)
        conn.execute("PRAGMA user_version = 5")
        conn.executemany(
            "INSERT INTO decisions (id, title, rationale, created_at) VALUES (?, ?, ?, ?)",
            [
                (
                    "use-token-bucket-limiter",
                    "Use a token-bucket rate limiter at the API edge",
                    "Smooths burst traffic while preserving steady throughput.",
                    "2026-10-01T09:00:00+00:00",
                ),
                (
                    "legacy-session-cookies",
                    "Store session state in unsigned cookies",
                    "Simple prototype before signing keys existed.",
                    "2026-08-01T08:00:00+00:00",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO constraints (id, description, enforced_by, created_at) "
            "VALUES (?, ?, ?, ?)",
            [
                (
                    "no-unbounded-retries",
                    "Never retry upstream HTTP calls without an explicit backoff cap",
                    "use-token-bucket-limiter",
                    "2026-10-02T10:00:00+00:00",
                ),
                (
                    "legacy-cookie-ttl",
                    "Keep unsigned cookie TTL under 1 hour",
                    "legacy-session-cookies",
                    "2026-08-02T08:00:00+00:00",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO entry_paths (entry_type, entry_id, path) VALUES (?, ?, ?)",
            [
                ("decision", "use-token-bucket-limiter", "src/edge/limiter.py"),
                ("constraint", "no-unbounded-retries", "src/edge/"),
            ],
        )
        conn.executemany(
            "INSERT INTO deprecations (entry_type, entry_id, replaced_by, reason, at) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (
                    "decision",
                    "legacy-session-cookies",
                    None,
                    "Replaced by signed bearer tokens",
                    "2026-09-15T12:00:00+00:00",
                ),
                (
                    "constraint",
                    "legacy-cookie-ttl",
                    None,
                    "Unsigned cookies removed",
                    "2026-09-15T12:05:00+00:00",
                ),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def test_fresh_repo_end_to_end_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the complete fresh-repo CLI lifecycle from init through deprecate and failure."""
    repo = tmp_path / "fresh-repo"
    _init_git_repo(repo)
    (repo / "src" / "db").mkdir(parents=True)
    api_file = repo / "src" / "api.py"
    pool_file = repo / "src" / "db" / "pool.py"
    api_file.write_text("def handle() -> str:\n    return 'ok'\n", encoding="utf-8")
    pool_file.write_text("TIMEOUT = 5\n", encoding="utf-8")
    monkeypatch.chdir(repo)

    init_out = _ok("init")
    assert ".mementic/rules" in init_out
    assert (repo / ".mementic" / "rules").is_dir()
    assert not (repo / ".gitignore").exists()
    agents_text = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert START_MARKER in agents_text and END_MARKER in agents_text
    assert "mementic add" in agents_text
    assert "mementic reject" in agents_text

    _ok(
        "add",
        "Keep API handlers stateless across requests",
        "--why",
        "Allows horizontal autoscaling without sticky sessions",
        "--scope",
        "src/api.py",
        "--id",
        "stateless-api-handlers",
    )
    _ok(
        "add",
        "Require explicit connection pool timeouts",
        "--why",
        "Prevents hung workers during database failover",
        "-s",
        "src/db/",
        "--id",
        "pool-timeout-required",
    )
    _ok(
        "add",
        "Use dataclasses for internal domain records",
        "--why",
        "Avoids validation overhead on trusted internal paths",
        "--id",
        "pure-dataclasses",
    )
    _ok(
        "reject",
        "Return XML payloads from JSON endpoints",
        "--why",
        "Doubles serialization surface and confuses API clients",
        "--instead",
        "Return canonical UTF-8 JSON with explicit schema versions",
        "--scope",
        "src/api.py",
        "--id",
        "no-xml-responses",
    )

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial rules and source")

    before_reads = _snapshot_tree(repo / ".mementic")
    assert sorted(before_reads) == [
        "rules/no-xml-responses.md",
        "rules/pool-timeout-required.md",
        "rules/pure-dataclasses.md",
        "rules/stateless-api-handlers.md",
    ]

    status_out = _ok("status")
    assert "[OK]" in status_out
    assert "[WARN]" not in status_out
    assert "[FAIL]" not in status_out
    assert "3 rules, 1 rejected, 0 archived" in status_out
    assert "4/4 checks passed" in status_out

    list_default = _ok("list")
    assert "stateless-api-handlers" in list_default
    assert "no-xml-responses" in list_default

    list_rules_compact = _ok("list", "--kind", "rule", "-c")
    assert "stateless-api-handlers" in list_rules_compact
    assert "pool-timeout-required" in list_rules_compact
    assert "pure-dataclasses" in list_rules_compact
    assert "no-xml-responses" not in list_rules_compact

    list_rejected_compact = _ok("list", "--kind", "rejected", "-c")
    assert "no-xml-responses" in list_rejected_compact
    assert "stateless-api-handlers" not in list_rejected_compact

    assert "No archived rules found." in _ok("list", "--archived")

    query_default = _ok("query", "stateless", "API")
    assert "[mementic:" in query_default
    assert "stateless-api-handlers" in query_default

    query_compact = _ok("query", "-c", "XML", "payloads")
    assert "[mementic:" in query_compact
    assert "REJECTED:" in query_compact
    assert "no-xml-responses" in query_compact
    assert "Instead:" in query_compact

    query_file_out = _ok("query", "file", "src/api.py", "-c")
    assert "[mementic: 2 rules | src/api.py]" in query_file_out
    assert "stateless-api-handlers" in query_file_out
    assert "no-xml-responses" in query_file_out
    assert "REJECTED:" in query_file_out

    query_files_out = _ok("query", "files", "src/api.py", "src/db/pool.py", "-c")
    assert "stateless-api-handlers" in query_files_out
    assert "no-xml-responses" in query_files_out
    assert "pool-timeout-required" in query_files_out

    stats_out = _ok("query", "stats")
    assert "Rules" in stats_out
    assert "Rejected" in stats_out
    assert "Scoped paths" in stats_out
    assert "Archived" in stats_out
    assert re.search(r"Rules\s+3\b", stats_out)
    assert re.search(r"Rejected\s+1\b", stats_out)
    assert re.search(r"Scoped paths\s+2\b", stats_out)
    assert re.search(r"Archived\s+0\b", stats_out)

    api_file.write_text("def handle() -> str:\n    return 'v2'\n", encoding="utf-8")
    check_out = _ok("check")
    assert "stateless-api-handlers" in check_out
    assert "no-xml-responses" in check_out
    assert "pure-dataclasses" in check_out
    assert "global" in check_out

    after_reads = _snapshot_tree(repo / ".mementic")
    assert after_reads == before_reads

    pool_rule_path = repo / ".mementic" / "rules" / "pool-timeout-required.md"
    original_raw = pool_rule_path.read_text(encoding="utf-8")
    custom_appendix = (
        "\n```python\n"
        "## Not a section heading\n"
        "POOL_TIMEOUT_SECONDS = 5\n"
        "```\n\n"
        "Trailing custom note preserved verbatim.\n"
    )
    pool_rule_path.write_text(original_raw + custom_appendix, encoding="utf-8")
    expected_body = _extract_body(pool_rule_path.read_text(encoding="utf-8"))

    dep_out = _ok("deprecate", "POOL-TI", "no-xml", "-r", "superseded by v2 architecture")
    assert "Summary: 2 deprecated" in dep_out
    assert not pool_rule_path.exists()
    assert not (repo / ".mementic" / "rules" / "no-xml-responses.md").exists()

    archived_pool = repo / ".mementic" / "archive" / "pool-timeout-required.md"
    archived_xml = repo / ".mementic" / "archive" / "no-xml-responses.md"
    assert archived_pool.is_file()
    assert archived_xml.is_file()
    archived_pool_raw = archived_pool.read_text(encoding="utf-8")
    assert "deprecated_at:" in archived_pool_raw
    assert "superseded by v2 architecture" in archived_pool_raw
    assert _extract_body(archived_pool_raw) == expected_body

    preexisting_archive = repo / ".mementic" / "archive" / "stateless-api-handlers.md"
    preexisting_content = (
        '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2025-01-01"\n'
        'deprecated_at: "2025-06-01"\ndeprecated_reason: "historical version"\n---\n'
        "Historical stateless rule.\n\n## Why\nOld archive fixture.\n"
    )
    preexisting_archive.write_text(preexisting_content, encoding="utf-8")

    _ok("deprecate", "stateless-api", "-r", "replaced after collision test")
    assert preexisting_archive.read_text(encoding="utf-8") == preexisting_content
    disambiguated = [
        path
        for path in (repo / ".mementic" / "archive").glob("stateless-api-handlers-*.md")
        if path.is_file()
    ]
    assert len(disambiguated) == 1
    assert "replaced after collision test" in disambiguated[0].read_text(encoding="utf-8")

    archived_list = _ok("list", "--archived", "-c")
    assert "pool-timeout-required" in archived_list
    assert "no-xml-responses" in archived_list

    history_all = _ok("history")
    assert "pool-timeout-required" in history_all
    assert "no-xml-responses" in history_all
    assert "superseded by v2 architecture" in history_all

    history_single = _ok("history", "pool-ti")
    assert "pool-timeout-required" in history_single
    assert "superseded by v2 architecture" in history_single

    malformed_path = repo / ".mementic" / "rules" / "malformed-hand-edit.md"
    malformed_path.write_text(
        '---\nmementic: "0.9"\nkind: rule\ncreated_at: "2026-12-24"\n---\nBroken rule.\n',
        encoding="utf-8",
    )
    bad_query = _run("query", "-c", "Broken")
    assert bad_query.exit_code != 0
    assert "malformed-hand-edit.md" in _text(bad_query)

    bad_list = _run("list")
    assert bad_list.exit_code != 0
    assert "malformed-hand-edit.md" in _text(bad_list)


def test_upgraded_05x_repo_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise migrating a legacy 0.5.x SQLite repo to v0.6.0 plain-text rules."""
    repo = tmp_path / "legacy-05x-repo"
    _init_git_repo(repo)
    (repo / "src" / "edge").mkdir(parents=True)
    (repo / "src" / "edge" / "limiter.py").write_text("RATE = 100\n", encoding="utf-8")

    gitignore = repo / ".gitignore"
    gitignore.write_text("/.mementic/\n", encoding="utf-8")
    agents_md = repo / "AGENTS.md"
    agents_md.write_text(
        f"# Agent Notes\n\n{START_MARKER}\nLegacy 0.5.x: use mementic add decision.\n{END_MARKER}\n",
        encoding="utf-8",
    )

    legacy_db = repo / ".mementic" / "graph.db"
    _build_legacy_05x_graph_db(legacy_db)
    monkeypatch.chdir(repo)

    proc = subprocess.run(
        [
            sys.executable,
            str(MIGRATE_SCRIPT),
            "--db",
            str(legacy_db),
            "--out-dir",
            str(repo / ".mementic"),
        ],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"migration failed:\n{proc.stdout}\n{proc.stderr}"
    assert "Migrated 2 active rules and 2 archived rules" in proc.stdout

    warn_status = _ok("status")
    assert "[WARN]" in warn_status
    assert "[FAIL]" not in warn_status
    assert "2 rules, 0 rejected, 2 archived" in warn_status
    assert "3/4 checks passed" in warn_status

    gitignore.write_text("/.mementic/graph.db*\n", encoding="utf-8")
    _ok("init")
    synced_agents = agents_md.read_text(encoding="utf-8")
    assert "mementic add" in synced_agents
    assert "mementic reject" in synced_agents
    assert "mementic add decision" not in synced_agents

    clean_status = _ok("status")
    assert "[OK]" in clean_status
    assert "[WARN]" not in clean_status
    assert "[FAIL]" not in clean_status
    assert "4/4 checks passed" in clean_status

    query_out = _ok("query", "-c", "token-bucket", "limiter")
    assert "use-token-bucket-limiter" in query_out

    list_active = _ok("list", "-c")
    assert "use-token-bucket-limiter" in list_active
    assert "no-unbounded-retries" in list_active
    assert "legacy-session-cookies" not in list_active

    list_archived = _ok("list", "--archived", "-c")
    assert "legacy-session-cookies" in list_archived
    assert "legacy-cookie-ttl" in list_archived

    history_out = _ok("history", "-c")
    assert "legacy-session-cookies" in history_out
    assert "legacy-cookie-ttl" in history_out
    assert "Replaced by signed bearer tokens" in history_out


def test_linked_git_worktree_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify linked Git worktrees natively read tracked rules with zero disk mutation."""
    main_repo = tmp_path / "main-repo"
    _init_git_repo(main_repo)
    (main_repo / "src").mkdir()
    (main_repo / "src" / "service.py").write_text("VALUE = 1\n", encoding="utf-8")

    monkeypatch.chdir(main_repo)
    _ok("init")
    _ok(
        "add",
        "Keep service handlers deterministic",
        "--why",
        "Enables reliable replay testing",
        "--scope",
        "src/service.py",
        "--id",
        "deterministic-service-handlers",
    )
    _ok(
        "add",
        "Keep modules free of import-time I/O",
        "--why",
        "Keeps CLI startup latency low",
        "--id",
        "no-import-time-io",
    )
    _ok(
        "reject",
        "Cache computed results in module globals",
        "--why",
        "Causes cross-test state leakage",
        "--instead",
        "Pass explicit context objects",
        "--scope",
        "src/service.py",
        "--id",
        "no-module-global-cache",
    )
    _ok(
        "add",
        "Legacy retry heuristic",
        "--why",
        "Temporary workaround",
        "--id",
        "legacy-retry-heuristic",
    )
    _ok("deprecate", "legacy-retry-heuristic", "-r", "replaced by explicit policy")

    _git(main_repo, "add", ".")
    _git(main_repo, "commit", "-m", "track rules and source")

    worktree = tmp_path / "linked-worktree"
    _git(main_repo, "worktree", "add", "-b", "feature/worktree-e2e", str(worktree))
    assert (worktree / ".git").is_file()

    (worktree / "src" / "service.py").write_text("VALUE = 2\n", encoding="utf-8")
    monkeypatch.chdir(worktree)

    before_wt = _snapshot_tree(worktree / ".mementic")
    assert sorted(before_wt) == [
        "archive/legacy-retry-heuristic.md",
        "rules/deterministic-service-handlers.md",
        "rules/no-import-time-io.md",
        "rules/no-module-global-cache.md",
    ]

    status_out = _ok("status")
    assert "2 rules, 1 rejected, 1 archived" in status_out
    assert "4/4 checks passed" in status_out

    query_out = _ok("query", "-c", "deterministic", "service")
    assert "deterministic-service-handlers" in query_out

    list_out = _ok("list", "-c")
    assert "deterministic-service-handlers" in list_out
    assert "no-import-time-io" in list_out
    assert "no-module-global-cache" in list_out

    history_out = _ok("history", "-c")
    assert "legacy-retry-heuristic" in history_out
    assert "replaced by explicit policy" in history_out

    check_out = _ok("check")
    assert "deterministic-service-handlers" in check_out
    assert "no-module-global-cache" in check_out
    assert "no-import-time-io" in check_out
    assert "global" in check_out

    after_wt = _snapshot_tree(worktree / ".mementic")
    assert after_wt == before_wt
    assert not (worktree / ".mementic" / "graph.db").exists()
