"""CWD-local graph behavior at the CLI boundary."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from mementic.cli import app, context
from mementic.paths import ProjectPaths
from mementic.store import MementicStore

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


def _add_decision(title: str, entity: str) -> None:
    result = _run("add", "decision", title, "-r", "Reason", "-e", entity)
    assert result.exit_code == 0, _text(result)


def test_init_creates_graph_and_agents_at_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)

    assert (tmp_path / ".mementic" / "graph.db").exists()
    assert (tmp_path / "AGENTS.md").exists()
    status_output = _text(_run("status"))
    assert ".mementic/graph.db" in status_output
    assert tmp_path.as_posix() not in status_output


def test_query_from_subdirectory_fails_without_creating_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("query", "stats")

    assert result.exit_code == 1
    assert "no mementic graph" in _text(result).lower()
    assert not (child / ".mementic").exists()


def test_add_from_subdirectory_fails_without_creating_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("add", "decision", "Use JWT", "-r", "Tokens")

    assert result.exit_code == 1
    assert "no mementic graph" in _text(result).lower()
    assert not (child / ".mementic").exists()


def test_status_from_subdirectory_reports_no_graph_without_creating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("status")

    assert result.exit_code == 0
    assert "not initialized" in _text(result).lower()
    assert not (child / ".mementic").exists()


def test_init_in_subdirectory_creates_graph_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    child = tmp_path / "repo-a"
    child.mkdir()
    monkeypatch.chdir(child)

    result = _run("init")

    assert result.exit_code == 0, _text(result)
    assert (child / ".mementic" / "graph.db").exists()
    assert (tmp_path / ".mementic" / "graph.db").exists()


def test_add_canonicalizes_absolute_path_under_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "src" / "auth.py"
    target.parent.mkdir()
    target.write_text("x = 1", encoding="utf-8")

    result = _run("add", "decision", "Use JWT", "-r", "Tokens", "-e", str(target))

    assert result.exit_code == 0, _text(result)
    store = MementicStore(db_path=tmp_path / ".mementic" / "graph.db")
    try:
        decision = store.get_decision("use-jwt")
    finally:
        store.close()
    assert decision is not None
    assert decision.paths == ["src/auth.py"]


def test_query_file_strips_symbol_and_line_suffixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "src" / "auth.py"
    target.parent.mkdir()
    target.write_text("x = 1", encoding="utf-8")
    assert _run("add", "decision", "Use JWT", "-r", "Tokens", "-e", "src/auth.py").exit_code == 0

    for query in ("src/auth.py:handler", "src/auth.py:42", "src/auth.py:42:7"):
        result = _run("query", "file", query, "-c")
        assert result.exit_code == 0, _text(result)
        out = _strip_ansi(result.stdout)
        assert "[mementic: 0 constraints, 1 decisions | src/auth.py]" in out
        assert "## Evolution of src/auth.py" in out
        assert "(#use-jwt)" in out


def test_query_file_prefix_matches_cwd_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    target = tmp_path / "repo-a" / "src" / "auth.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1", encoding="utf-8")
    assert (
        _run(
            "add",
            "decision",
            "Repo A Auth",
            "-r",
            "Tokens",
            "-e",
            "repo-a/src/auth.py",
        ).exit_code
        == 0
    )

    exact = _run("query", "file", "repo-a/src", "-c")
    prefixed = _run("query", "file", "repo-a/src", "--prefix", "-c")

    assert exact.exit_code == 0, _text(exact)
    exact_out = _strip_ansi(exact.stdout)
    assert "[mementic: 0 constraints, 0 decisions | repo-a/src]" in exact_out
    assert "(#repo-a-auth)" not in exact_out
    assert prefixed.exit_code == 0, _text(prefixed)
    prefixed_out = _strip_ansi(prefixed.stdout)
    assert "[mementic: 0 constraints, 1 decisions | repo-a/src]" in prefixed_out
    assert "(#repo-a-auth)" in prefixed_out


def test_query_file_prefix_with_trailing_separator_stays_within_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, monkeypatch)
    for relative in ("repo-a/src/auth.py", "repo-a/src-legacy/x.py"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x = 1", encoding="utf-8")
    _add_decision("Repo A Auth", "repo-a/src/auth.py")
    _add_decision("Repo A Legacy", "repo-a/src-legacy/x.py")

    directory = _run("query", "file", "repo-a/src/", "--prefix", "-c")
    bare = _run("query", "file", "repo-a/src", "--prefix", "-c")

    assert directory.exit_code == 0, _text(directory)
    dir_out = _strip_ansi(directory.stdout)
    assert "[mementic: 0 constraints, 1 decisions | repo-a/src/]" in dir_out
    assert "(#repo-a-auth)" in dir_out
    assert "(#repo-a-legacy)" not in dir_out
    assert bare.exit_code == 0, _text(bare)
    bare_out = _strip_ansi(bare.stdout)
    assert "[mementic: 0 constraints, 2 decisions | repo-a/src]" in bare_out
    assert "(#repo-a-auth)" in bare_out
    assert "(#repo-a-legacy)" in bare_out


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
    _add_decision("Repo A Auth", "repo-a/src/auth.py")

    result = _run("query", "file", query, "--prefix", "-c")

    assert result.exit_code == 0, _text(result)
    out = _strip_ansi(result.stdout)
    assert "[mementic: 0 constraints, 1 decisions | repo-a/src/auth.py]" in out
    assert "## Evolution of repo-a/src/auth.py" in out
    assert "(#repo-a-auth)" in out


def _begin_repo(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    _init(directory, monkeypatch)


def _decision_ids(directory: Path) -> list[str]:
    store = MementicStore(db_path=directory / ".mementic" / "graph.db")
    try:
        return [decision.id for decision in store.get_all_decisions()]
    finally:
        store.close()


def _constraint_ids(directory: Path) -> list[str]:
    store = MementicStore(db_path=directory / ".mementic" / "graph.db")
    try:
        return [constraint.id for constraint in store.get_all_constraints()]
    finally:
        store.close()


def test_query_file_refuses_sibling_graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("query", "file", "../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../repo-b/x.py belongs to the graph at ../repo-b." in stderr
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

    def tracking_resolve_store(paths: ProjectPaths | None = None) -> MementicStore:
        calls.append(None)
        return original_resolve_store(paths)

    monkeypatch.setattr("mementic.cli.context.resolve_store", tracking_resolve_store)

    result = _run("query", "files", "src/a.py", "../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../repo-b/x.py belongs to the graph at ../repo-b." in stderr
    assert "Run: cd ../repo-b; mementic query file x.py" in stderr
    assert calls == []


def test_add_decision_refuses_sibling_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("add", "decision", "Use X", "-r", "Reason", "-e", "../repo-b/x.py")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: ../repo-b/x.py belongs to the graph at ../repo-b." in stderr
    assert "Run: cd ../repo-b; mementic query file x.py" in stderr
    assert _decision_ids(repo_a) == []
    assert _decision_ids(repo_b) == []


def test_add_constraint_refuses_sibling_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _begin_repo(repo_a, monkeypatch)
    _begin_repo(repo_b, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("add", "constraint", "Keep X stable", "-e", "../repo-b/x.py")

    assert result.exit_code == 1
    assert "belongs to the graph at ../repo-b." in _text(result)
    assert _constraint_ids(repo_a) == []
    assert _constraint_ids(repo_b) == []


def test_add_with_mixed_entities_writes_nothing(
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
        "decision",
        "Mixed Entities",
        "-r",
        "Reason",
        "-e",
        "src/auth.py",
        "-e",
        "../repo-b/x.py",
    )

    assert result.exit_code == 1
    assert "belongs to the graph at ../repo-b." in _text(result)
    assert _decision_ids(repo_a) == []
    assert _decision_ids(repo_b) == []


def test_add_stores_url_entity_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A URL entity keeps its exact form because the URL return precedes the guard."""
    repo_a = tmp_path / "repo-a"
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run(
        "add", "decision", "Url Entity", "-r", "Reason", "-e", "https://example.com/x.py?q=1"
    )

    assert result.exit_code == 0, _text(result)
    assert _decision_ids(repo_a) == ["url-entity"]
    store = MementicStore(db_path=repo_a / ".mementic" / "graph.db")
    try:
        decision = store.get_decision("url-entity")
    finally:
        store.close()
    assert decision is not None
    assert decision.paths == ["https://example.com/x.py?q=1"]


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
    assert "belongs to the graph at repo-a." in _text(result)


def test_query_file_prefix_with_trailing_separator_refuses_foreign_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused directory prefix is reported without its trailing separator.

    The refusal is raised inside canonicalization, before ``query file``
    restores a trailing separator for prefix matching, so normalization wins
    and the message names the bare directory.
    """
    workspace = tmp_path / "workspace"
    repo_a = workspace / "repo-a"
    _begin_repo(workspace, monkeypatch)
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(workspace)

    result = _run("query", "file", "repo-a/", "--prefix")

    assert result.exit_code == 1
    stderr = _strip_ansi(result.stderr)
    assert "Error: repo-a belongs to the graph at repo-a." in stderr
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
    assert f"[mementic: 0 constraints, 0 decisions | {outside.as_posix()}]" in out
    assert f"## Evolution of {outside.as_posix()}" in out


def test_stored_outside_path_round_trips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_a = tmp_path / "repo-a"
    _begin_repo(repo_a, monkeypatch)
    outside = tmp_path / "unowned" / "x.py"
    outside.parent.mkdir(parents=True)
    outside.write_text("x = 1", encoding="utf-8")
    monkeypatch.chdir(repo_a)
    assert (
        _run(
            "add",
            "decision",
            "Outside Path",
            "-r",
            "Reason",
            "-e",
            "../unowned/x.py",
        ).exit_code
        == 0
    )

    store = MementicStore(db_path=repo_a / ".mementic" / "graph.db")
    try:
        decision = store.get_decision("outside-path")
    finally:
        store.close()
    result = _run("query", "file", "../unowned/x.py", "-c")

    assert decision is not None
    assert decision.paths == [outside.as_posix()]
    assert result.exit_code == 0, _text(result)
    out = _strip_ansi(result.stdout)
    assert f"[mementic: 0 constraints, 1 decisions | {outside.as_posix()}]" in out
    assert f"## Evolution of {outside.as_posix()}" in out
    assert "(#outside-path)" in out


def test_stored_outside_path_survives_its_directory_gaining_a_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stored entity paths are never re-checked or rewritten by the guard.

    Only new path inputs go through the ownership walk. Initializing a graph in
    a directory that already owns stored paths leaves those keys byte for byte
    unchanged, and later reads still resolve them.
    """
    repo_a = tmp_path / "repo-a"
    outside = tmp_path / "outside"
    target = outside / "x.py"
    outside.mkdir()
    target.write_text("x = 1", encoding="utf-8")
    _begin_repo(repo_a, monkeypatch)
    monkeypatch.chdir(repo_a)

    result = _run("add", "decision", "Outside Path", "-r", "Reason", "-e", "../outside/x.py")

    assert result.exit_code == 0, _text(result)
    store = MementicStore(db_path=repo_a / ".mementic" / "graph.db")
    try:
        decision = store.get_decision("outside-path")
    finally:
        store.close()
    assert decision is not None
    assert decision.paths == [target.as_posix()]

    _begin_repo(outside, monkeypatch)
    monkeypatch.chdir(repo_a)
    query = _run("query", "keywords", "Outside", "-c")

    assert query.exit_code == 0, _text(query)
    assert "(#outside-path" in _strip_ansi(query.stdout)
    store = MementicStore(db_path=repo_a / ".mementic" / "graph.db")
    try:
        stored = store.get_decision("outside-path")
    finally:
        store.close()
    assert stored is not None
    assert stored.paths == decision.paths


def test_init_graph_only_creates_graph_without_agents_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = _run("init", "--graph-only")

    assert result.exit_code == 0, _text(result)
    assert (tmp_path / ".mementic" / "graph.db").exists()
    assert not (tmp_path / "AGENTS.md").exists()


def test_init_graph_only_leaves_existing_agents_md_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text(CRLF_AGENTS_MD, encoding="utf-8", newline="")
    before = agents_md.read_bytes()
    monkeypatch.chdir(tmp_path)

    result = _run("init", "--graph-only")

    assert result.exit_code == 0, _text(result)
    assert agents_md.read_bytes() == before


def test_init_graph_only_keeps_block_from_plain_init(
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

    result = _run("init", "--graph-only")

    assert result.exit_code == 0, _text(result)
    assert agents_md.read_bytes() == before
    assert "<!-- mementic:start -->" in before.decode("utf-8")


def test_init_after_graph_only_adds_enforcement_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _run("init", "--graph-only").exit_code == 0

    result = _run("init")

    assert result.exit_code == 0, _text(result)
    content = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "<!-- mementic:start -->" in content
    assert "<!-- mementic:end -->" in content


def test_init_graph_only_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    first = _run("init", "--graph-only")
    second = _run("init", "--graph-only")

    assert first.exit_code == 0, _text(first)
    assert second.exit_code == 0, _text(second)
    assert "(created)" in _text(first)
    assert "(already exists)" in _text(second)
    assert not (tmp_path / "AGENTS.md").exists()


def test_init_graph_only_reports_skipped_enforcement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)

    result = _run("init", "--graph-only")

    output = _text(result)
    assert result.exit_code == 0, output
    assert "Skipped AGENTS.md enforcement block (--graph-only)." in output
    assert ".mementic/graph.db" in output
    assert ".mementic/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")
