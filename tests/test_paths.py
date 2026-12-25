"""Tests for mementic.paths — constants, CWD resolution, and path references."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mementic.paths import (
    ARCHIVE_DIR_NAME,
    MEMORY_DIR_NAME,
    RULES_DIR_NAME,
    ForeignGraphPathError,
    ProjectPaths,
    archive_dir,
    canonical_entity_path,
    clean_entity_path,
    display_path,
    memory_dir,
    resolve_base_dir,
    rules_dir,
)


def test_name_constants_match_layout() -> None:
    """Memory dir name composes into the rules and archive directory paths."""
    base = Path("/some/repo")
    assert memory_dir(base) == base / MEMORY_DIR_NAME == base / ".mementic"
    assert rules_dir(base) == base / ".mementic" / RULES_DIR_NAME
    assert archive_dir(base) == base / ".mementic" / ARCHIVE_DIR_NAME


def test_resolve_base_dir_is_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The rules store is anchored at the process CWD."""
    monkeypatch.chdir(tmp_path)

    assert resolve_base_dir() == tmp_path.resolve()


def test_resolve_base_dir_ignores_ancestor_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ancestor .git or .mementic/rules/ does not move the anchor."""
    (tmp_path / ".git").mkdir()
    rules_dir(tmp_path).mkdir(parents=True)
    nested = tmp_path / "repo-a" / "src"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    assert resolve_base_dir() == nested.resolve()


def test_display_path_is_relative_under_base(tmp_path: Path) -> None:
    """Paths under the project render relative to it with / separators."""
    path = rules_dir(tmp_path)

    assert display_path(path, tmp_path) == f"{MEMORY_DIR_NAME}/{RULES_DIR_NAME}"


def test_display_path_keeps_outside_paths_absolute(tmp_path: Path) -> None:
    """Paths outside the project stay absolute instead of using .. segments."""
    outside = tmp_path.parent / "elsewhere" / "AGENTS.md"

    assert display_path(outside, tmp_path) == outside.as_posix()


def test_resolve_base_dir_ignores_scope_env_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deprecated scope environment variables have no effect."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMENTIC_WORKSPACE_ROOT", str(tmp_path.parent))
    monkeypatch.setenv("MEMENTIC_ROOT", str(tmp_path.parent))

    assert resolve_base_dir() == tmp_path.resolve()


def test_project_paths_from_cwd_uses_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ProjectPaths anchors both the store and entity paths at CWD."""
    monkeypatch.chdir(tmp_path)

    paths = ProjectPaths.from_cwd()

    assert paths.base_dir == tmp_path.resolve()
    assert paths.store_root == tmp_path.resolve()
    assert paths.rules_dir == tmp_path / ".mementic" / "rules"
    assert paths.archive_dir == tmp_path / ".mementic" / "archive"
    assert paths.agents_md == tmp_path / "AGENTS.md"


def test_project_paths_resolves_store_paths_against_store_root(
    tmp_path: Path,
) -> None:
    """Store artifacts live under store_root while entities anchor at base_dir."""
    base = tmp_path / "workspace"
    store_root = tmp_path / "memory"
    paths = ProjectPaths(base_dir=base, store_root=store_root)

    assert paths.memory_path == store_root / MEMORY_DIR_NAME
    assert paths.rules_dir == store_root / ".mementic" / "rules"
    assert paths.archive_dir == store_root / ".mementic" / "archive"
    assert paths.agents_md == base / "AGENTS.md"


def test_project_paths_resolves_relative_entities_against_base_dir(
    tmp_path: Path,
) -> None:
    """Relative stored paths resolve against base_dir, not the process CWD."""
    target = tmp_path / "src" / "auth.py"
    target.parent.mkdir()
    target.write_text("x = 1", encoding="utf-8")
    paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

    assert paths.entity_path("src/auth.py") == target
    assert paths.entity_exists("src/auth.py") is True


def test_project_paths_returns_absolute_entities_unchanged(tmp_path: Path) -> None:
    """Absolute stored paths bypass the base_dir anchor."""
    absolute = tmp_path / "outside.py"
    paths = ProjectPaths(base_dir=tmp_path / "repo", store_root=tmp_path / "repo")

    assert paths.entity_path(str(absolute)) == absolute


def test_project_paths_caches_entity_exists(tmp_path: Path) -> None:
    """Liveness checks are cached for the lifetime of one invocation."""
    paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

    assert paths.entity_exists("late.py") is False
    (tmp_path / "late.py").write_text("", encoding="utf-8")
    assert paths.entity_exists("late.py") is False

    fresh = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)
    assert fresh.entity_exists("late.py") is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/foo.py", "src/foo.py"),
        ("src/foo.py::handler", "src/foo.py"),
        ("src/foo.py::Handler.handle", "src/foo.py"),
        ("src/foo.py:handler", "src/foo.py"),
        ("src/foo.py:42", "src/foo.py"),
        ("src/foo.py:42:7", "src/foo.py"),
        ("src/foo:bar.py", "src/foo:bar.py"),
        ("Makefile:build", "Makefile:build"),
        ("https://example.com/a.py", "https://example.com/a.py"),
        ("C:\\src\\foo.py", "C:\\src\\foo.py"),
        ("C:/src/foo.py", "C:/src/foo.py"),
        ("C:\\src\\foo.py:handler", "C:\\src\\foo.py"),
        ("C:\\src\\foo.py::Handler.handle", "C:\\src\\foo.py"),
        ("C:\\src\\foo.py:42", "C:\\src\\foo.py"),
        ("C:\\src\\foo.py:handler:42", "C:\\src\\foo.py"),
        ("C:relative.py", "C:relative.py"),
    ],
)
def test_clean_entity_path_strips_qualifiers(raw: str, expected: str) -> None:
    assert clean_entity_path(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/auth.py", "src/auth.py"),
        ("src/auth.py:42::handler", "src/auth.py"),
        ("src/auth.py::handler:42", "src/auth.py"),
        ("src/auth.py:42:7", "src/auth.py"),
        ("src/auth.py:handler", "src/auth.py"),
    ],
)
def test_clean_entity_path_strips_qualifiers_in_either_order(raw: str, expected: str) -> None:
    """A position and a symbol suffix are removed regardless of their order."""
    assert clean_entity_path(raw) == expected


def test_canonical_entity_path_keeps_relative_paths(tmp_path: Path) -> None:
    assert canonical_entity_path(tmp_path, "src/auth.py") == "src/auth.py"


def test_canonical_entity_path_normalizes_dot_segments(tmp_path: Path) -> None:
    assert canonical_entity_path(tmp_path, "./src/../src/auth.py") == "src/auth.py"


def test_canonical_entity_path_rebases_absolute_paths_under_base(
    tmp_path: Path,
) -> None:
    target = tmp_path / "src" / "auth.py"

    assert canonical_entity_path(tmp_path, str(target)) == "src/auth.py"


def test_canonical_entity_path_keeps_absolute_paths_outside_base(
    tmp_path: Path,
) -> None:
    outside = tmp_path.parent / "outside.py"

    assert canonical_entity_path(tmp_path, str(outside)) == outside.as_posix()


def test_canonical_entity_path_stores_escaping_paths_absolute(
    tmp_path: Path,
) -> None:
    outside = tmp_path.parent / "outside.py"

    assert canonical_entity_path(tmp_path, "../outside.py") == outside.as_posix()


def test_canonical_entity_path_strips_symbol_and_line_suffixes(
    tmp_path: Path,
) -> None:
    assert canonical_entity_path(tmp_path, "src/auth.py:handler") == "src/auth.py"
    assert canonical_entity_path(tmp_path, "src/auth.py:42") == "src/auth.py"
    assert canonical_entity_path(tmp_path, "src/auth.py:42:7") == "src/auth.py"
    assert canonical_entity_path(tmp_path, "src/auth.py:42::handler") == "src/auth.py"
    assert canonical_entity_path(tmp_path, "src/auth.py::handler:42") == "src/auth.py"


def test_canonical_entity_path_preserves_posix_colon_filename(
    tmp_path: Path,
) -> None:
    assert canonical_entity_path(tmp_path, "src/foo:bar.py") == "src/foo:bar.py"


def test_canonical_entity_path_preserves_urls(tmp_path: Path) -> None:
    url = "https://example.com/a.py"

    assert canonical_entity_path(tmp_path, url) == url


def test_canonical_entity_path_preserves_drive_relative_paths(
    tmp_path: Path,
) -> None:
    assert canonical_entity_path(tmp_path, "C:relative.py") == "C:relative.py"


@pytest.mark.parametrize("raw", ["C:\\src\\auth.py", "C:/src/auth.py"])
def test_canonical_entity_path_rejects_windows_drive_on_posix(tmp_path: Path, raw: str) -> None:
    if os.name == "nt":
        assert canonical_entity_path(tmp_path, raw).startswith("C:/")
    else:
        with pytest.raises(ValueError, match="not portable"):
            canonical_entity_path(tmp_path, raw)


def test_project_paths_canonical_entity_path_method(tmp_path: Path) -> None:
    paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

    assert paths.canonical_entity_path("src/auth.py:handler") == "src/auth.py"


def _write_graph(directory: Path) -> None:
    """Create a minimal ``.mementic/rules/`` marker under ``directory``."""
    rules_dir(directory).mkdir(parents=True, exist_ok=True)


def test_foreign_graph_path_error_is_value_error(tmp_path: Path) -> None:
    """The refusal subclasses ValueError so existing CLI handlers print it."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    target = repo_b / "x.py"

    error = ForeignGraphPathError(repo_b, target, repo_a)

    assert isinstance(error, ValueError)


def test_canonical_entity_path_refuses_sibling_graph(tmp_path: Path) -> None:
    """A sibling graph owns its paths, and its refusal names the graph and command."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    _write_graph(repo_b)

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(repo_a, "../repo-b/x.py")

    error = excinfo.value
    assert error.owning_dir == repo_b
    assert error.relative_path == "x.py"
    assert str(error).splitlines() == [
        "../repo-b/x.py belongs to the rules store at ../repo-b.",
        "Run: cd ../repo-b; mementic query file x.py",
    ]


def test_canonical_entity_path_accepts_own_graph(tmp_path: Path) -> None:
    """A path under the current graph keeps its current relative key."""
    repo = tmp_path / "repo-a"
    _write_graph(repo)

    assert canonical_entity_path(repo, "src/auth.py") == "src/auth.py"
    assert canonical_entity_path(repo, str(repo / "src" / "auth.py")) == "src/auth.py"


def test_canonical_entity_path_accepts_own_graph_through_symlink_alias(
    tmp_path: Path,
) -> None:
    """An absolute path through a symlink alias of the current graph is not foreign.

    ``base_dir`` is resolved by ``resolve_base_dir`` while an absolute input is
    only normalized, so a path reached through a symlink alias (macOS ``/tmp``
    links to ``/private/tmp``; project directories are sometimes symlinked)
    must still compare as the current graph. The stored key keeps its
    pre-guard form, the absolute alias path.
    """
    real = tmp_path / "real"
    _write_graph(real)
    (real / "src").mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    aliased = link / "src" / "auth.py"

    assert canonical_entity_path(real, str(aliased)) == aliased.as_posix()


def test_canonical_entity_path_accepts_unowned_outside_path(tmp_path: Path) -> None:
    """A path outside the project that no graph owns stays absolute as before."""
    repo = tmp_path / "repo-a"
    _write_graph(repo)
    outside = tmp_path / "unowned" / "x.py"

    assert canonical_entity_path(repo, str(outside)) == outside.as_posix()


def test_canonical_entity_path_ignores_memory_dir_without_graph(tmp_path: Path) -> None:
    """A ``.mementic`` directory without ``graph.db`` does not own paths."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _write_graph(repo_a)
    (repo_b / MEMORY_DIR_NAME).mkdir(parents=True)

    assert canonical_entity_path(repo_a, "../repo-b/x.py") == (repo_b / "x.py").as_posix()


def test_canonical_entity_path_refuses_nonexistent_target_under_foreign_graph(
    tmp_path: Path,
) -> None:
    """Ownership is decided by the directory layout, not by the target's presence."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    _write_graph(repo_b)

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(repo_a, "../repo-b/never-created.py")

    assert excinfo.value.owning_dir == repo_b
    assert excinfo.value.relative_path == "never-created.py"


def test_canonical_entity_path_refuses_nested_graph(tmp_path: Path) -> None:
    """A child directory with its own graph owns its paths too."""
    workspace = tmp_path / "workspace"
    repo_a = workspace / "repo-a"
    _write_graph(workspace)
    _write_graph(repo_a)

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(workspace, "repo-a/src/auth.py")

    assert excinfo.value.owning_dir == repo_a
    assert excinfo.value.relative_path == "src/auth.py"


def test_canonical_entity_path_normalizes_trailing_separator_of_foreign_directory(
    tmp_path: Path,
) -> None:
    """A trailing separator is normalized away before the refusal is built.

    ``Path`` drops the separator during canonicalization, so a directory input
    owned by its own graph renders ``relative_path`` as ``.`` and keeps the
    caller-agnostic ``query file .`` hint.
    """
    workspace = tmp_path / "workspace"
    repo_a = workspace / "repo-a"
    _write_graph(workspace)
    _write_graph(repo_a)

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(workspace, "repo-a/")

    error = excinfo.value
    assert error.owning_dir == repo_a
    assert error.relative_path == "."
    assert str(error).splitlines() == [
        "repo-a belongs to the rules store at repo-a.",
        "Run: cd repo-a; mementic query file .",
    ]


def test_canonical_entity_path_accepts_child_without_graph(tmp_path: Path) -> None:
    """A child directory of base_dir without its own graph does not own its paths."""
    workspace = tmp_path / "workspace"
    _write_graph(workspace)

    assert canonical_entity_path(workspace, "repo-a/src/auth.py") == "repo-a/src/auth.py"


def test_canonical_entity_path_refuses_ancestor_graph(tmp_path: Path) -> None:
    """A graph above base_dir owns its paths, so a sibling path is refused."""
    _write_graph(tmp_path)
    repo_a = tmp_path / "repo-a"
    _write_graph(repo_a)

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(repo_a, "../repo-b/x.py")

    assert excinfo.value.owning_dir == tmp_path
    assert excinfo.value.relative_path == "repo-b/x.py"


def test_canonical_entity_path_refuses_paths_under_an_ancestor_graph(tmp_path: Path) -> None:
    """A file under a parent's graph is foreign to the current repo's graph."""
    parent = tmp_path / "workspace"
    base = parent / "repo-a"
    _write_graph(parent)
    _write_graph(base)

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(base, "../shared.py")

    assert excinfo.value.owning_dir == parent
    assert excinfo.value.relative_path == "shared.py"


def test_canonical_entity_path_refuses_directory_target(tmp_path: Path) -> None:
    """A directory input is checked with the same ownership walk from itself."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    _write_graph(repo_b)
    (repo_b / "src").mkdir()

    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(repo_a, "../repo-b/src")

    assert excinfo.value.owning_dir == repo_b
    assert excinfo.value.relative_path == "src"


def test_rules_dir_ownership_and_foreign_path_refusal(tmp_path: Path) -> None:
    """Ownership checks ``.mementic/rules/`` only (not ``graph.db``) and refuses foreign stores."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    legacy_only = tmp_path / "legacy-only"

    (repo_a / ".mementic" / "rules").mkdir(parents=True)
    (repo_b / ".mementic" / "rules").mkdir(parents=True)
    (legacy_only / ".mementic").mkdir(parents=True)
    (legacy_only / ".mementic" / "graph.db").write_bytes(b"")

    # Local path under repo_a is accepted.
    assert canonical_entity_path(repo_a, "src/app.py") == "src/app.py"

    # Path owned by sibling repo_b's .mementic/rules/ is refused.
    with pytest.raises(ForeignGraphPathError) as excinfo:
        canonical_entity_path(repo_a, "../repo-b/src/auth.py")
    assert excinfo.value.owning_dir == repo_b
    assert excinfo.value.relative_path == "src/auth.py"

    # A directory containing only legacy .mementic/graph.db (no rules/) does NOT own paths.
    canonical = canonical_entity_path(repo_a, "../legacy-only/src/old.py")
    assert canonical == (legacy_only / "src" / "old.py").as_posix()


def test_project_paths_default_cwd_equals_base_dir(tmp_path: Path) -> None:
    """Explicit ProjectPaths(base_dir=..., store_root=...) defaults cwd to base_dir."""
    paths = ProjectPaths(base_dir=tmp_path / "repo", store_root=tmp_path / "store")

    assert paths.cwd == tmp_path / "repo"


def test_project_paths_from_cwd_walks_up_within_git_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside a Git repo, from_cwd walks up to the nearest .mementic/rules/."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    _write_graph(repo)
    sub = repo / "packages" / "api" / "src"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    paths = ProjectPaths.from_cwd()

    assert paths.base_dir == repo.resolve()
    assert paths.store_root == repo.resolve()
    assert paths.cwd == sub.resolve()


def test_project_paths_from_cwd_linked_worktree_walks_up_within_git_file_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A linked worktree with a .git file is recognized as a Git boundary."""
    parent_store = tmp_path / "workspace"
    _write_graph(parent_store)
    worktree = parent_store / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: ../main/.git/worktrees/wt\n", encoding="utf-8")
    _write_graph(worktree)
    sub = worktree / "packages" / "api"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    paths = ProjectPaths.from_cwd()

    assert paths.base_dir == worktree.resolve()
    assert paths.store_root == worktree.resolve()
    assert paths.cwd == sub.resolve()


def test_project_paths_from_cwd_stops_at_git_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Walking stops at .git and never leaks into an ancestor store outside the repo."""
    workspace = tmp_path / "workspace"
    _write_graph(workspace)
    child_repo = workspace / "child-repo"
    (child_repo / ".git").mkdir(parents=True)
    sub = child_repo / "packages" / "api"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    paths = ProjectPaths.from_cwd()

    assert paths.base_dir == sub.resolve()
    assert paths.store_root == sub.resolve()
    assert paths.cwd == sub.resolve()


def test_project_paths_from_cwd_walk_up_false_stays_at_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """walk_up=False keeps base_dir and store_root at CWD even inside a Git repo."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    _write_graph(repo)
    sub = repo / "packages" / "api"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    paths = ProjectPaths.from_cwd(walk_up=False)

    assert paths.base_dir == sub.resolve()
    assert paths.store_root == sub.resolve()
    assert paths.cwd == sub.resolve()


def test_canonical_cli_path_resolves_from_cwd_relative_to_base_dir(tmp_path: Path) -> None:
    """canonical_cli_path resolves from cwd and expresses the result relative to base_dir."""
    repo = tmp_path / "repo"
    _write_graph(repo)
    cwd = repo / "packages" / "api"
    cwd.mkdir(parents=True)
    paths = ProjectPaths(base_dir=repo, store_root=repo, cwd=cwd)

    assert paths.canonical_cli_path("handler.py:42") == "packages/api/handler.py"
    assert paths.canonical_cli_path("../shared/util.py") == "packages/shared/util.py"
    assert paths.canonical_entity_path("packages/api/handler.py") == "packages/api/handler.py"
