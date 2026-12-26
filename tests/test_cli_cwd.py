"""CWD-local rules store behavior at the CLI boundary."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app, context
from mementic.paths import ProjectPaths
from mementic.store import RuleStore

runner = CliRunner()

CRLF_AGENTS_MD: str = "# House rules\r\n\r\nKeep lines short.\r\n"


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)


def _text(result: Result) -> str:
    streams = [result.output]
    try:
        streams.append(result.stderr)
    except ValueError:
        pass
    return _strip_ansi("\n".join(streams))


def _run(*args: str) -> Result:
    return runner.invoke(app, list(args))


@pytest.fixture(autouse=True)
def _wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mementic.console.console._width", 160)


def _init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = _run("init")
    assert result.exit_code == 0, _text(result)


def _add_rule(statement: str, scope: str) -> None:
    result = _run("add", statement, "--why", "Reason", "-e", scope)
    assert result.exit_code == 0, _text(result)


def _store(directory: Path) -> RuleStore:
    return RuleStore(directory / ".mementic" / "rules", directory / ".mementic" / "archive")


def test_init_creates_rules_and_agents_at_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)

    assert (tmp_path / ".mementic" / "rules").is_dir()
    assert (tmp_path / "AGENTS.md").exists()
    status_output = _text(_run("status"))
    assert ".mementic/rules" in status_output
    assert tmp_path.as_posix() not in status_output


def test_query_from_subdirectory_fails_without_creating_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("query", "stats")

    assert result.exit_code == 1
    assert "no mementic rules store" in _text(result).lower()
    assert not (child / ".mementic").exists()


def test_add_from_subdirectory_fails_without_creating_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("add", "Use JWT", "--why", "Tokens")

    assert result.exit_code == 1
    assert "no mementic rules store" in _text(result).lower()
    assert not (child / ".mementic").exists()


def test_status_from_subdirectory_reports_not_initialized_without_creating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("status")

    assert result.exit_code == 1
    assert "not initialized" in _text(result).lower()
    assert not (child / ".mementic").exists()


def test_init_in_subdirectory_creates_rules_dir_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("init")

    assert result.exit_code == 0, _text(result)
    assert (child / ".mementic" / "rules").is_dir()
    assert (tmp_path / ".mementic" / "rules").is_dir()


def test_add_canonicalizes_absolute_path_under_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "src" / "auth.py"
    target.parent.mkdir()
    target.write_text("x = 1", encoding="utf-8")

    result = _run("add", "Use JWT", "--why", "Tokens", "-e", str(target))

    assert result.exit_code == 0, _text(result)
    rule = _store(tmp_path).get_rule("use-jwt")
    assert rule is not None
    assert rule.scope == ["src/auth.py"]


def test_query_file_strips_symbol_and_line_suffixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "src" / "auth.py"
    target.parent.mkdir()
    target.write_text("x = 1", encoding="utf-8")
    assert _run("add", "Use JWT", "--why", "Tokens", "-e", "src/auth.py").exit_code == 0

    for query in ("src/auth.py:handler", "src/auth.py:42", "src/auth.py:42:7"):
        result = _run("query", "file", query, "-c")
        assert result.exit_code == 0, _text(result)
        out = _strip_ansi(result.stdout)
        assert "[mementic: 1 rules | src/auth.py]" in out
        assert "## Rules for src/auth.py" in out
        assert "#use-jwt" in out


def test_query_file_prefix_matches_cwd_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "repo-a" / "src" / "auth.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1", encoding="utf-8")
    _add_rule("Repo A Auth", "repo-a/src/auth.py")

    exact = _run("query", "file", "repo-a/src", "-c")
    prefixed = _run("query", "file", "repo-a/src", "--prefix", "-c")

    assert exact.exit_code == 0, _text(exact)
    exact_out = _strip_ansi(exact.stdout)
    assert "[mementic: 0 rules | repo-a/src]" in exact_out
    assert "#repo-a-auth" not in exact_out
    assert prefixed.exit_code == 0, _text(prefixed)
    prefixed_out = _strip_ansi(prefixed.stdout)
    assert "[mementic: 1 rules | repo-a/src]" in prefixed_out
    assert "#repo-a-auth" in prefixed_out


def test_query_file_prefix_with_trailing_separator_stays_within_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    for relative in ("repo-a/src/auth.py", "repo-a/src-legacy/x.py"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x = 1", encoding="utf-8")
    _add_rule("Repo A Auth", "repo-a/src/auth.py")
    _add_rule("Repo A Legacy", "repo-a/src-legacy/x.py")

    directory = _run("query", "file", "repo-a/src/", "--prefix", "-c")
    bare = _run("query", "file", "repo-a/src", "--prefix", "-c")

    assert directory.exit_code == 0, _text(directory)
    dir_out = _strip_ansi(directory.stdout)
    assert "[mementic: 1 rules | repo-a/src/]" in dir_out
    assert "#repo-a-auth" in dir_out
    assert "#repo-a-legacy" not in dir_out
    assert bare.exit_code == 0, _text(bare)
    bare_out = _strip_ansi(bare.stdout)
    assert "[mementic: 2 rules | repo-a/src]" in bare_out
    assert "#repo-a-auth" in bare_out
    assert "#repo-a-legacy" in bare_out


@pytest.mark.parametrize(
    "query",
    ["repo-a/src/auth.py:handler", "repo-a/src/auth.py:42", "repo-a/src/auth.py:42:7"],
)
def test_query_file_prefix_keeps_symbol_and_line_suffixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "repo-a" / "src" / "auth.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1", encoding="utf-8")
    _add_rule("Repo A Auth", "repo-a/src/auth.py")

    result = _run("query", "file", query, "--prefix", "-c")

    assert result.exit_code == 0, _text(result)
    out = _strip_ansi(result.stdout)
    assert "[mementic: 1 rules | repo-a/src/auth.py]" in out
    assert "## Rules for repo-a/src/auth.py" in out
    assert "#repo-a-auth" in out


def _begin_repo(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    _init(directory, monkeypatch)


def _rule_ids(directory: Path) -> list[str]:
    return [rule.id for rule in _store(directory).list_rules(archived=False)]


def test_query_file_refuses_sibling_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("query", "file", "../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../repo-b/x.py belongs to the rules store at ../repo-b." in stderr
    assert "Run: cd ../repo-b; mementic query file x.py" in stderr


def test_query_files_refuses_foreign_path_before_store_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One foreign path refuses the whole batched query before the store opens."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)
    calls: list[None] = []
    original_resolve_store = context.resolve_store

    def tracking_resolve_store(paths: ProjectPaths | None = None) -> RuleStore:
        calls.append(None)
        return original_resolve_store(paths)

    monkeypatch.setattr("mementic.cli.context.resolve_store", tracking_resolve_store)

    result = _run("query", "files", "src/a.py", "../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../repo-b/x.py belongs to the rules store at ../repo-b." in stderr
    assert "Run: cd ../repo-b; mementic query file x.py" in stderr
    assert calls == []


def test_add_refuses_sibling_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("add", "Use X", "--why", "Reason", "-e", "../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../repo-b/x.py belongs to the rules store at ../repo-b." in stderr
    assert "Run: cd ../repo-b; mementic query file x.py" in stderr
    assert _rule_ids(repo_a) == []
    assert _rule_ids(repo_b) == []


def test_reject_refuses_sibling_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("reject", "Avoid X", "--why", "Reason", "-e", "../repo-b/x.py")

    assert result.exit_code == 1
    assert "belongs to the rules store at ../repo-b." in _text(result)
    assert _rule_ids(repo_a) == []
    assert _rule_ids(repo_b) == []


def test_add_with_mixed_scopes_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    own = repo_a / "src" / "auth.py"
    own.parent.mkdir(parents=True)
    own.write_text("x = 1", encoding="utf-8")
    monkeypatch.chdir(repo_a)

    result = _run(
        "add",
        "Mixed Scopes",
        "--why",
        "Reason",
        "-e",
        "src/auth.py",
        "-e",
        "../repo-b/x.py",
    )

    assert result.exit_code == 1
    assert "belongs to the rules store at ../repo-b." in _text(result)
    assert _rule_ids(repo_a) == []
    assert _rule_ids(repo_b) == []


def test_add_stores_url_scope_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A URL scope keeps its exact form because the URL return precedes the guard."""
    repo_a = tmp_path / "repo-a"
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("add", "Url Scope", "--why", "Reason", "-e", "https://example.com/x.py?q=1")

    assert result.exit_code == 0, _text(result)
    assert _rule_ids(repo_a) == ["url-scope"]
    rule = _store(repo_a).get_rule("url-scope")
    assert rule is not None
    assert rule.scope == ["https://example.com/x.py?q=1"]


def test_query_file_prefix_refuses_foreign_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    repo_a = workspace / "repo-a"
    _begin_repo(workspace, monkeypatch)
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(workspace)

    result = _run("query", "file", "repo-a", "--prefix")

    assert result.exit_code == 1
    assert "belongs to the rules store at repo-a." in _text(result)


def test_query_file_prefix_with_trailing_separator_refuses_foreign_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused directory prefix is reported without its trailing separator."""
    workspace = tmp_path / "workspace"
    repo_a = workspace / "repo-a"
    _begin_repo(workspace, monkeypatch)
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(workspace)

    result = _run("query", "file", "repo-a/", "--prefix")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: repo-a belongs to the rules store at repo-a." in stderr
    assert "Run: cd repo-a; mementic query file ." in stderr
    assert "repo-a/" not in stderr


def test_query_file_allows_unowned_outside_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_a = tmp_path / "repo-a"
    _begin_repo(repo_a, monkeypatch)
    outside = tmp_path / "unowned" / "x.py"
    outside.parent.mkdir(parents=True)
    outside.write_text("x = 1", encoding="utf-8")
    monkeypatch.chdir(repo_a)

    result = _run("query", "file", "../unowned/x.py", "-c")

    assert result.exit_code == 0, _text(result)
    out = _strip_ansi(result.stdout)
    assert f"[mementic: 0 rules | {outside.as_posix()}]" in out
    assert f"## Rules for {outside.as_posix()}" in out


def test_stored_outside_path_round_trips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_a = tmp_path / "repo-a"
    _begin_repo(repo_a, monkeypatch)
    outside = tmp_path / "unowned" / "x.py"
    outside.parent.mkdir(parents=True)
    outside.write_text("x = 1", encoding="utf-8")
    monkeypatch.chdir(repo_a)
    assert _run("add", "Outside Path", "--why", "Reason", "-e", "../unowned/x.py").exit_code == 0

    rule = _store(repo_a).get_rule("outside-path")
    result = _run("query", "file", "../unowned/x.py", "-c")

    assert rule is not None
    assert rule.scope == [outside.as_posix()]
    assert result.exit_code == 0, _text(result)
    out = _strip_ansi(result.stdout)
    assert f"[mementic: 1 rules | {outside.as_posix()}]" in out
    assert f"## Rules for {outside.as_posix()}" in out
    assert "#outside-path" in out


def test_stored_outside_path_survives_its_directory_gaining_a_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stored scope paths are never re-checked or rewritten by the guard."""
    repo_a = tmp_path / "repo-a"
    outside = tmp_path / "outside"
    target = outside / "x.py"
    outside.mkdir()
    target.write_text("x = 1", encoding="utf-8")
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("add", "Outside Path", "--why", "Reason", "-e", "../outside/x.py")

    assert result.exit_code == 0, _text(result)
    rule = _store(repo_a).get_rule("outside-path")
    assert rule is not None
    assert rule.scope == [target.as_posix()]

    _begin_repo(outside, monkeypatch)
    monkeypatch.chdir(repo_a)
    query = _run("query", "-c", "Outside")

    assert query.exit_code == 0, _text(query)
    assert "(#outside-path" in _strip_ansi(query.stdout)
    stored = _store(repo_a).get_rule("outside-path")
    assert stored is not None
    assert stored.scope == rule.scope


def test_init_rules_only_creates_rules_dir_without_agents_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = _run("init", "--rules-only")

    assert result.exit_code == 0, _text(result)
    assert (tmp_path / ".mementic" / "rules").is_dir()
    assert not (tmp_path / "AGENTS.md").exists()


def test_init_rules_only_leaves_existing_agents_md_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text(CRLF_AGENTS_MD, encoding="utf-8", newline="")
    before = agents_md.read_bytes()
    monkeypatch.chdir(tmp_path)

    result = _run("init", "--rules-only")

    assert result.exit_code == 0, _text(result)
    assert agents_md.read_bytes() == before


def test_init_rules_only_keeps_block_from_plain_init(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _run("init").exit_code == 0
    agents_md = tmp_path / "AGENTS.md"
    content = agents_md.read_text(encoding="utf-8")
    head, _, rest = content.partition("<!-- mementic:start -->")
    _, _, tail = rest.partition("<!-- mementic:end -->")
    agents_md.write_text(
        f"{head}<!-- mementic:start -->\n\nOutdated block.\n<!-- mementic:end -->{tail}",
        encoding="utf-8",
        newline="",
    )
    before = agents_md.read_bytes()

    result = _run("init", "--rules-only")

    assert result.exit_code == 0, _text(result)
    assert agents_md.read_bytes() == before
    assert "<!-- mementic:start -->" in before.decode("utf-8")


def test_init_after_rules_only_adds_enforcement_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _run("init", "--rules-only").exit_code == 0

    result = _run("init")

    assert result.exit_code == 0, _text(result)
    content = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "<!-- mementic:start -->" in content
    assert "<!-- mementic:end -->" in content


def test_init_rules_only_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    first = _run("init", "--rules-only")
    second = _run("init", "--rules-only")

    assert first.exit_code == 0, _text(first)
    assert second.exit_code == 0, _text(second)
    assert "(created)" in _text(first)
    assert "(already exists)" in _text(second)
    assert not (tmp_path / "AGENTS.md").exists()


def test_init_rules_only_does_not_create_gitignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)

    result = _run("init", "--rules-only")

    output = _text(result)
    assert result.exit_code == 0, output
    assert "Skipped instruction file enforcement block (--rules-only)." in output
    assert ".mementic/rules" in output
    assert not (tmp_path / ".gitignore").exists()


def test_linked_worktree_reads_tracked_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linked Git worktrees natively support query, check, list, history, and status."""
    main_repo = tmp_path / "main-repo"
    main_repo.mkdir()
    subprocess.run(["git", "init"], cwd=main_repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=main_repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=main_repo,
        check=True,
        capture_output=True,
    )

    monkeypatch.chdir(main_repo)
    assert _run("init").exit_code == 0
    src_file = main_repo / "src" / "app.py"
    src_file.parent.mkdir()
    src_file.write_text("x = 1\n", encoding="utf-8")
    assert (
        _run(
            "add", "Keep API responses stateless", "--why", "Horizontal scale", "-e", "src/app.py"
        ).exit_code
        == 0
    )
    assert _run("add", "Old cache rule", "--why", "Replaced").exit_code == 0
    assert _run("deprecate", "old-cache-rule", "-r", "obsolete").exit_code == 0

    subprocess.run(["git", "add", "."], cwd=main_repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "track rules"], cwd=main_repo, check=True, capture_output=True
    )

    worktree = tmp_path / "linked-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/wt", str(worktree)],
        cwd=main_repo,
        check=True,
        capture_output=True,
    )

    monkeypatch.chdir(worktree)
    (worktree / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")

    query_res = _run("query", "-c", "stateless")
    assert query_res.exit_code == 0, _text(query_res)
    assert "Keep API responses stateless" in _text(query_res)

    check_res = _run("check")
    assert check_res.exit_code == 0, _text(check_res)
    assert "Keep API responses stateless" in _text(check_res)

    list_res = _run("list", "-c")
    assert list_res.exit_code == 0, _text(list_res)
    assert "keep-api-responses-stateless" in _text(list_res)

    hist_res = _run("history", "-c")
    assert hist_res.exit_code == 0, _text(hist_res)
    assert "old-cache-rule" in _text(hist_res)

    status_res = _run("status")
    assert status_res.exit_code == 0, _text(status_res)
    assert "1 rules, 0 rejected, 1 archived" in _text(status_res)


def test_subdirectory_commands_discover_repo_store_and_resolve_cwd_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From packages/api/ in a Git repo, add/reject/query discover the root store and resolve from CWD."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    _init(repo, monkeypatch)
    pkg = repo / "packages" / "api"
    pkg.mkdir(parents=True)
    (pkg / "handler.py").write_text("x = 1\n", encoding="utf-8")
    (pkg / "legacy.py").write_text("x = 2\n", encoding="utf-8")

    monkeypatch.chdir(pkg)

    add_res = _run(
        "add",
        "Validate API payloads",
        "--why",
        "Boundary safety",
        "--scope",
        "handler.py",
    )
    assert add_res.exit_code == 0, _text(add_res)
    reject_res = _run(
        "reject",
        "Mutate global state",
        "--why",
        "Breaks isolation",
        "--instead",
        "Pass request context",
        "--scope",
        "legacy.py",
    )
    assert reject_res.exit_code == 0, _text(reject_res)

    assert not (pkg / ".mementic").exists()
    added_rule = _store(repo).get_rule("validate-api-payloads")
    assert added_rule is not None
    assert added_rule.scope == ["packages/api/handler.py"]
    rejected_rule = _store(repo).get_rule("mutate-global-state")
    assert rejected_rule is not None
    assert rejected_rule.scope == ["packages/api/legacy.py"]

    qfile_res = _run("query", "file", "handler.py", "-c")
    assert qfile_res.exit_code == 0, _text(qfile_res)
    qfile_out = _strip_ansi(qfile_res.stdout)
    assert "[mementic: 1 rules | packages/api/handler.py]" in qfile_out
    assert "#validate-api-payloads" in qfile_out

    qfiles_res = _run("query", "files", "handler.py", "legacy.py", "-c")
    assert qfiles_res.exit_code == 0, _text(qfiles_res)
    qfiles_out = _strip_ansi(qfiles_res.stdout)
    assert "#validate-api-payloads" in qfiles_out
    assert "#mutate-global-state" in qfiles_out


def test_init_in_git_subdirectory_creates_local_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mementic init always creates .mementic/rules/ in CWD even inside an initialized Git repo."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    _init(repo, monkeypatch)
    pkg = repo / "packages" / "api"
    pkg.mkdir(parents=True)
    monkeypatch.chdir(pkg)

    result = _run("init")

    assert result.exit_code == 0, _text(result)
    assert (pkg / ".mementic" / "rules").is_dir()
    assert (pkg / "AGENTS.md").is_file()


def test_subdirectory_walk_stops_at_git_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child Git repo without .mementic/ does not inherit a parent folder's store outside .git."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _init(workspace, monkeypatch)

    child_repo = workspace / "child-repo"
    child_repo.mkdir()
    subprocess.run(["git", "init"], cwd=child_repo, check=True, capture_output=True)
    sub = child_repo / "packages" / "api"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    result = _run("query", "stats")

    assert result.exit_code == 1
    assert "no mementic rules store" in _text(result).lower()
    assert sub.resolve().as_posix() in _text(result)


def test_linked_worktree_subdirectory_discovers_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running from a subdirectory of a linked Git worktree discovers the worktree store."""
    main_repo = tmp_path / "main-repo"
    main_repo.mkdir()
    subprocess.run(["git", "init"], cwd=main_repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=main_repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=main_repo,
        check=True,
        capture_output=True,
    )
    _init(main_repo, monkeypatch)
    pkg = main_repo / "packages" / "api"
    pkg.mkdir(parents=True)
    (pkg / "handler.py").write_text("x = 1\n", encoding="utf-8")
    _add_rule("Validate worktree handler", "packages/api/handler.py")
    subprocess.run(["git", "add", "."], cwd=main_repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=main_repo, check=True, capture_output=True)

    worktree = tmp_path / "linked-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/sub", str(worktree)],
        cwd=main_repo,
        check=True,
        capture_output=True,
    )
    assert (worktree / ".git").is_file()

    monkeypatch.chdir(worktree / "packages" / "api")
    qfile_res = _run("query", "file", "handler.py", "-c")
    assert qfile_res.exit_code == 0, _text(qfile_res)
    assert "#validate-worktree-handler" in _strip_ansi(qfile_res.stdout)


def test_subdirectory_foreign_store_refusal_formats_cwd_relative_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refusing a sibling store from a subdirectory prints a cd hint executable from CWD."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    subprocess.run(["git", "init"], cwd=repo_a, check=True, capture_output=True)
    _init(repo_a, monkeypatch)
    _init(repo_b, monkeypatch)

    pkg = repo_a / "packages" / "api"
    pkg.mkdir(parents=True)
    monkeypatch.chdir(pkg)

    result = _run("query", "file", "../../../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../../../repo-b/x.py belongs to the rules store at ../../../repo-b." in stderr
    assert "Run: cd ../../../repo-b; mementic query file x.py" in stderr
