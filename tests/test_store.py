"""Tests for the plain-text Markdown rules store."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

from mementic.models import RULE_FORMAT_VERSION, Rule
from mementic.paths import (
    ARCHIVE_DIR_NAME,
    RULES_DIR_NAME,
    ProjectPaths,
    archive_dir,
    rules_dir,
)
from mementic.store import RuleFormatError, RuleStore


def test_active_and_archived_file_layout(tmp_path: Path) -> None:
    """Active rules live under .mementic/rules/<slug>.md and archive moves to archive/."""
    assert RULES_DIR_NAME == "rules"
    assert ARCHIVE_DIR_NAME == "archive"
    project_paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)
    assert project_paths.rules_dir == rules_dir(tmp_path) == tmp_path / ".mementic" / "rules"
    assert project_paths.archive_dir == archive_dir(tmp_path) == tmp_path / ".mementic" / "archive"

    rule_store = RuleStore(project_paths.rules_dir, project_paths.archive_dir)
    rule = Rule(
        id="use-utf8-rules",
        statement="Store rules as UTF-8 Markdown — never binary blobs.",
        why="Git diffs stay readable.",
        created_at="2026-12-23",
        scope=["mementic/store.py"],
    )
    active_path = rule_store.write_rule(rule)
    assert active_path == tmp_path / ".mementic" / "rules" / "use-utf8-rules.md"
    assert active_path.is_file()
    assert "—" in active_path.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="use-utf8-rules"):
        rule_store.write_rule(rule)

    archived_path = rule_store.archive_rule(
        "use-utf8-rules",
        deprecated_at="2026-12-24",
        reason="Replaced by newer convention",
    )
    assert archived_path == tmp_path / ".mementic" / "archive" / "use-utf8-rules.md"
    assert archived_path.is_file()
    assert not active_path.exists()
    assert rule_store.has_archived_slug("use-utf8-rules") is True
    assert rule_store.has_archived_slug("use-utf8") is False

    # Re-writing and archiving the same slug disambiguates rather than overwriting.
    rule_store.write_rule(rule)
    second_archived = rule_store.archive_rule("use-utf8-rules", deprecated_at="2026-12-24")
    assert second_archived == tmp_path / ".mementic" / "archive" / "use-utf8-rules-2026-12-24.md"
    assert archived_path.is_file()
    assert second_archived.is_file()

    rule_store.write_rule(rule)
    third_archived = rule_store.archive_rule("use-utf8-rules", deprecated_at="2026-12-24")
    assert third_archived == tmp_path / ".mementic" / "archive" / "use-utf8-rules-2026-12-24-2.md"
    assert rule_store.has_archived_slug("use-utf8-rules") is True

    rejected = Rule(
        id="no-disk-cache",
        kind="rejected",
        statement="Add a persistent SQLite cache file.",
        why="In-memory FTS5 is fast enough.",
        instead="Index directly into :memory: per invocation.",
        created_at="2026-12-23",
        scope=["mementic/store.py", "mementic/context/"],
    )
    rule_store.write_rule(rejected)
    assert rule_store.stats() == {
        "rules": 0,
        "rejected": 1,
        "scoped_paths": 2,
        "archived": 3,
    }


def test_id_and_liveness_derived_from_path(tmp_path: Path) -> None:
    """Rule id comes from filename stem and liveness comes from containing folder."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    rule_store = RuleStore(r_dir, a_dir)
    rule = Rule(
        id="original-slug",
        statement="Keep frontmatter minimal.",
        why="Avoid redundant metadata.",
        created_at="2026-12-23",
    )
    written = rule_store.write_rule(rule)
    raw_text = written.read_text(encoding="utf-8")
    frontmatter = raw_text.split("---", 2)[1]
    assert "\nid:" not in frontmatter
    assert "\nstatus:" not in frontmatter
    assert not frontmatter.lstrip().startswith(("id:", "status:"))

    renamed = r_dir / "renamed-slug.md"
    written.rename(renamed)
    loaded = rule_store.get_rule("renamed-slug")
    assert loaded is not None
    assert loaded.id == "renamed-slug"
    assert loaded.archived is False

    a_dir.mkdir(parents=True, exist_ok=True)
    moved = a_dir / "renamed-slug.md"
    renamed.rename(moved)
    assert rule_store.get_rule("renamed-slug", include_archived=False) is None
    archived = rule_store.get_rule("renamed-slug", include_archived=True)
    assert archived is not None
    assert archived.id == "renamed-slug"
    assert archived.archived is True
    assert rule_store.list_rules(archived=False) == []
    assert [r.id for r in rule_store.list_rules(archived=True)] == ["renamed-slug"]


def test_frontmatter_parsing_and_preservation(tmp_path: Path) -> None:
    """Frontmatter parses mementic version, kind, dates, scope, check, and archive fields."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    rule_store = RuleStore(r_dir, a_dir)

    check_spec = {
        "forbid": r"from rich\.(panel|table|console) import",
        "exclude": ["mementic/console.py"],
    }
    rule = Rule(
        id="no-bare-rich",
        kind="rule",
        statement="Use mementic.console helpers.",
        why="Consistent styling and fast startup.",
        created_at="2026-12-23",
        scope=["mementic/cli/"],
        check=check_spec,
    )
    path = rule_store.write_rule(rule)
    raw = path.read_text(encoding="utf-8")
    fm_lines = [line for line in raw.split("---", 2)[1].splitlines() if line.strip()]
    assert fm_lines[0] == f'mementic: "{RULE_FORMAT_VERSION}"'
    assert 'created_at: "2026-12-23"' in fm_lines

    reloaded = rule_store.get_rule("no-bare-rich")
    assert reloaded is not None
    assert reloaded.check == check_spec
    assert reloaded.created_at == "2026-12-23"

    # Hand-edited file with unquoted YAML float version, unquoted date, omitted kind.
    hand_edited = r_dir / "hand-edited.md"
    hand_edited.write_text(
        "---\nmementic: 0.1\ncreated_at: 2026-12-23\n---\nHand-edited rule statement.\n",
        encoding="utf-8",
    )
    parsed = rule_store.get_rule("hand-edited")
    assert parsed is not None
    assert parsed.kind == "rule"
    assert parsed.created_at == "2026-12-23"

    # Hand-edited file omitting mementic version and using full unquoted ISO timestamp.
    omitted_ver = r_dir / "omitted-version.md"
    omitted_ver.write_text(
        "---\nkind: rejected\ncreated_at: 2026-12-23T10:30:00Z\n---\nReject silent fallbacks.\n",
        encoding="utf-8",
    )
    parsed_omitted = rule_store.get_rule("omitted-version")
    assert parsed_omitted is not None
    assert parsed_omitted.kind == "rejected"
    assert parsed_omitted.created_at == "2026-12-23T10:30:00Z"

    # Archive preserves check and writes quoted deprecated_at + optional deprecated_reason.
    archived_path = rule_store.archive_rule(
        "no-bare-rich",
        deprecated_at="2026-12-24",
        reason="Superseded by style linter",
    )
    archived_raw = archived_path.read_text(encoding="utf-8")
    archived_fm = [line for line in archived_raw.split("---", 2)[1].splitlines() if line.strip()]
    assert archived_fm[0] == f'mementic: "{RULE_FORMAT_VERSION}"'
    assert 'deprecated_at: "2026-12-24"' in archived_fm
    archived_rule = rule_store.get_rule("no-bare-rich")
    assert archived_rule is not None
    assert archived_rule.archived is True
    assert archived_rule.check == check_spec
    assert archived_rule.deprecated_at == "2026-12-24"
    assert archived_rule.deprecated_reason == "Superseded by style linter"


@pytest.mark.parametrize(
    ("filename", "content", "expected_fragment"),
    [
        (
            "bad-yaml.md",
            "---\nkind: [unclosed\n---\nStatement.\n",
            "bad-yaml.md",
        ),
        (
            "missing-frontmatter.md",
            "Just markdown without frontmatter.\n",
            "missing-frontmatter.md",
        ),
        (
            "future-version.md",
            '---\nmementic: "0.2"\nkind: rule\ncreated_at: "2026-12-23"\n---\nStatement.\n',
            "upgrade",
        ),
        (
            "bad-kind.md",
            '---\nmementic: "0.1"\nkind: decision\ncreated_at: "2026-12-23"\n---\nStatement.\n',
            "bad-kind.md",
        ),
        (
            "bad-scope.md",
            '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\nscope: mementic/cli/\n---\nStatement.\n',
            "bad-scope.md",
        ),
        (
            "empty-body.md",
            '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\n---\n\n   \n',
            "empty-body.md",
        ),
    ],
)
def test_malformed_rule_file_fails_with_path(
    tmp_path: Path,
    filename: str,
    content: str,
    expected_fragment: str,
) -> None:
    """Malformed rule files raise RuleFormatError naming the offending file path."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    bad_file = r_dir / filename
    bad_file.write_text(content, encoding="utf-8")

    rule_store = RuleStore(r_dir, a_dir)
    with pytest.raises(RuleFormatError) as exc_info:
        rule_store.list_rules()
    message = str(exc_info.value)
    assert str(bad_file) in message
    assert expected_fragment.lower() in message.lower()


def test_body_sections_roundtrip_and_lenient_read(tmp_path: Path) -> None:
    """Body parses statement, Why, Instead (ignoring fenced code blocks) and archives verbatim."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    rule_store = RuleStore(r_dir, a_dir)

    statement_with_fence = (
        "Reject bare heading parsing.\n\n"
        "```markdown\n"
        "## Why\n"
        "This heading is inside a fenced code block.\n"
        "```\n"
    ).strip()
    rule = Rule(
        id="fenced-headings",
        kind="rejected",
        statement=statement_with_fence,
        why="Naive line splits break on Markdown examples.",
        instead="Track fenced code block delimiters while scanning lines.",
        created_at="2026-12-23",
    )
    rule_store.write_rule(rule)
    reloaded = rule_store.get_rule("fenced-headings")
    assert reloaded is not None
    assert reloaded.statement == statement_with_fence
    assert reloaded.why == "Naive line splits break on Markdown examples."
    assert reloaded.instead == "Track fenced code block delimiters while scanning lines."

    # Lenient read when hand-edited file omits ## Why.
    lenient_path = r_dir / "no-why.md"
    verbatim_body = (
        "Always quote timestamps.  \n"
        "\n"
        "Second paragraph with extra spacing.\n"
        "\n"
        "~~~yaml\n"
        "## Instead\n"
        "not a real section\n"
        "~~~\n"
    )
    lenient_path.write_text(
        '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\n---\n' + verbatim_body,
        encoding="utf-8",
    )
    lenient_rule = rule_store.get_rule("no-why")
    assert lenient_rule is not None
    assert lenient_rule.why == ""
    assert lenient_rule.instead == ""
    assert "not a real section" in lenient_rule.statement

    # Archiving preserves the raw Markdown body verbatim while updating only frontmatter.
    archived_path = rule_store.archive_rule("no-why", deprecated_at="2026-12-24")
    archived_text = archived_path.read_text(encoding="utf-8")
    _, _, archived_body = archived_text.split("---\n", 2)
    assert archived_body == verbatim_body


def test_scope_normalization_and_path_overlap(tmp_path: Path) -> None:
    """Hand-edited scope paths normalize on read and support anchored path-overlap matching."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    rule_store = RuleStore(r_dir, a_dir)

    (r_dir / "cli-dir-rule.md").write_text(
        "---\n"
        'mementic: "0.1"\n'
        "kind: rule\n"
        'created_at: "2026-12-20"\n'
        "scope:\n"
        "  - ./mementic/cli/\n"
        "  - mementic\\cli\\add.py\n"
        "  - .\n"
        "---\n"
        "Use console helpers in CLI modules.\n",
        encoding="utf-8",
    )
    (r_dir / "global-rule.md").write_text(
        '---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-21"\n---\nGlobal rule.\n',
        encoding="utf-8",
    )

    cli_rule = rule_store.get_rule("cli-dir-rule")
    assert cli_rule is not None
    assert cli_rule.scope == ["mementic/cli/", "mementic/cli/add.py"]

    assert [r.id for r in rule_store.get_rules_for_path("mementic/cli/browse.py")] == [
        "cli-dir-rule"
    ]
    assert rule_store.get_rules_for_path("mementic/cli_extra.py") == []
    assert [r.id for r in rule_store.get_rules_for_path("mementic/cl", prefix=True)] == [
        "cli-dir-rule"
    ]
    assert [r.id for r in rule_store.get_pathless_rules()] == ["global-rule"]

    matched, unmatched = rule_store.get_rules_for_paths(
        ["mementic/cli/browse.py", "README.md", "mementic/cli/add.py"]
    )
    assert [(r.id, paths) for r, paths in matched] == [
        ("cli-dir-rule", ["mementic/cli/browse.py", "mementic/cli/add.py"])
    ]
    assert unmatched == ["README.md"]


def test_read_commands_never_mutate_or_create_cache(tmp_path: Path) -> None:
    """Read operations on RuleStore never mutate .mementic/ or create directories/caches."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    empty_store = RuleStore(r_dir, a_dir)
    assert empty_store.list_rules() == []
    assert empty_store.list_rules(archived=True) == []
    assert empty_store.get_rule("missing") is None
    assert empty_store.has_archived_slug("missing") is False
    assert empty_store.get_rules_for_path("mementic/store.py") == []
    assert empty_store.get_rules_for_paths(["mementic/store.py"]) == ([], ["mementic/store.py"])
    assert empty_store.get_pathless_rules() == []
    assert empty_store.stats() == {"rules": 0, "rejected": 0, "scoped_paths": 0, "archived": 0}
    assert not (tmp_path / ".mementic").exists()

    # Populate one rule, snapshot directory contents + mtimes, then run all read methods.
    empty_store.write_rule(
        Rule(
            id="keep-pure",
            statement="Reads must stay side-effect free.",
            why="Safe in read-only worktrees and CI.",
            created_at="2026-12-23",
            scope=["mementic/store.py"],
        )
    )
    mementic_root = tmp_path / ".mementic"
    before = {
        p.relative_to(mementic_root).as_posix(): p.stat().st_mtime_ns
        for p in sorted(mementic_root.rglob("*"))
    }
    with RuleStore(r_dir, a_dir) as reader:
        assert len(reader.list_rules()) == 1
        assert reader.get_rule("keep-pure") is not None
        assert reader.has_archived_slug("keep-pure") is False
        assert len(reader.get_rules_for_path("mementic/store.py")) == 1
        assert len(reader.get_rules_for_paths(["mementic/store.py"])[0]) == 1
        assert reader.get_pathless_rules() == []
        assert reader.stats()["rules"] == 1

    after = {
        p.relative_to(mementic_root).as_posix(): p.stat().st_mtime_ns
        for p in sorted(mementic_root.rglob("*"))
    }
    assert after == before


def test_archive_rule_validates_frontmatter_and_normalizes_null_kind(tmp_path: Path) -> None:
    """archive_rule normalizes null kind and rejects malformed frontmatter before mutating disk."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    rule_store = RuleStore(r_dir, a_dir)

    null_kind_path = r_dir / "null-kind.md"
    null_kind_path.write_text(
        '---\nmementic: "0.1"\nkind:\ncreated_at: "2026-12-23"\n---\n'
        "```inline``` code does not open a fence.\n\n"
        "## Why\nBecause inline backticks close on the same line.\n",
        encoding="utf-8",
    )
    loaded = rule_store.get_rule("null-kind")
    assert loaded is not None
    assert loaded.kind == "rule"
    assert loaded.why == "Because inline backticks close on the same line."

    archived_path = rule_store.archive_rule("null-kind", deprecated_at="2026-12-24")
    assert "kind: rule\n" in archived_path.read_text(encoding="utf-8")
    reloaded = rule_store.get_rule("null-kind")
    assert reloaded is not None
    assert reloaded.kind == "rule"
    assert reloaded.archived is True


@pytest.mark.parametrize(
    ("slug", "raw_bytes"),
    [
        (
            "bad-kind",
            b'---\nmementic: "0.1"\nkind: decision\ncreated_at: "2026-12-23"\n---\nBody.\n',
        ),
        (
            "bad-scope",
            b'---\nmementic: "0.1"\nkind: rule\nscope: mementic/cli/\n---\nBody.\n',
        ),
        (
            "bad-check",
            b'---\nmementic: "0.1"\nkind: rule\ncheck: not-a-mapping\n---\nBody.\n',
        ),
        (
            "bad-utf8",
            b"\xff\xfeinvalid-utf8",
        ),
    ],
)
def test_archive_rule_rejects_malformed_file_without_mutating_disk(
    tmp_path: Path,
    slug: str,
    raw_bytes: bytes,
) -> None:
    """archive_rule raises RuleFormatError and leaves active file & archive dir untouched."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    r_dir.mkdir(parents=True, exist_ok=True)
    active_path = r_dir / f"{slug}.md"
    active_path.write_bytes(raw_bytes)

    rule_store = RuleStore(r_dir, a_dir)
    with pytest.raises(RuleFormatError) as read_exc:
        rule_store.get_rule(slug)
    assert str(active_path) in str(read_exc.value)
    with pytest.raises(RuleFormatError) as exc_info:
        rule_store.archive_rule(slug, deprecated_at="2026-12-24")
    assert str(active_path) in str(exc_info.value)
    assert active_path.read_bytes() == raw_bytes
    assert not a_dir.exists()


def test_benchmark_script_runs_and_reports_timings() -> None:
    """scripts/bench_rules_store.py measures 40/200/500 rules and documents the >50ms cutoff."""
    script_path = Path(__file__).resolve().parent.parent / "scripts" / "bench_rules_store.py"
    result = subprocess.run(
        [sys.executable, str(script_path), "--iterations", "1"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    stdout = result.stdout
    for count in (40, 200, 500):
        assert re.search(
            rf"^\s*{count}\s+\d+\.\d+\s+\d+\.\d+\s+\d+\.\d+\s+\d+$",
            stdout,
            re.MULTILINE,
        ), f"Missing timing row for {count} rules in:\n{stdout}"
    assert "50ms" in stdout or "50.0ms" in stdout
    assert "200 rules" in stdout


def test_no_legacy_graph_db_code_in_package() -> None:
    """No SQLite graph.db, schema migration, or MementicStore code remains in mementic/."""
    package_root = Path(__file__).resolve().parent.parent / "mementic"
    assert not (package_root / "schema.py").exists()

    allowed_sqlite_files = {package_root / "context" / "search.py"}
    for py_file in sorted(package_root.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        rel = py_file.relative_to(package_root.parent).as_posix()
        assert "graph.db" not in source, f"Legacy 'graph.db' reference found in {rel}"
        assert "MementicStore" not in source, f"Legacy 'MementicStore' reference found in {rel}"

        tree = ast.parse(source, filename=rel)
        imports_sqlite = any(
            (isinstance(node, ast.Import) and any(alias.name == "sqlite3" for alias in node.names))
            or (isinstance(node, ast.ImportFrom) and node.module == "sqlite3")
            for node in ast.walk(tree)
        )
        if imports_sqlite:
            assert py_file in allowed_sqlite_files, (
                f"Unexpected sqlite3 import in {rel}; only transient :memory: FTS5 in "
                "mementic/context/search.py is permitted"
            )


def test_write_rule_respects_umask_and_preserves_existing_mode(tmp_path: Path) -> None:
    """Newly written rule files follow process umask (not 0600) and preserve existing modes."""
    import os
    import stat

    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    store = RuleStore(r_dir, a_dir)
    rule = Rule(
        id="umask-check",
        statement="Keep file permissions readable under default umask.",
        why="Avoids 0600 files in shared workspaces and containers.",
        created_at="2026-12-24",
    )
    written = store.write_rule(rule)
    assert written.is_file()

    if os.name == "posix":
        current_umask = os.umask(0)
        os.umask(current_umask)
        expected_mode = 0o666 & ~current_umask
        assert stat.S_IMODE(written.stat().st_mode) == expected_mode

        os.chmod(written, 0o640)
        store.write_rule(rule, overwrite=True)
        assert stat.S_IMODE(written.stat().st_mode) == 0o640


def test_has_archived_slug_ignores_unrelated_numeric_suffix(tmp_path: Path) -> None:
    """has_archived_slug matches date-disambiguated variants without blocking unrelated slugs."""
    r_dir = rules_dir(tmp_path)
    a_dir = archive_dir(tmp_path)
    store = RuleStore(r_dir, a_dir)

    store.write_rule(
        Rule(
            id="oauth-2",
            statement="Legacy OAuth 2 rule.",
            why="Retired.",
            created_at="2026-01-01",
            archived=True,
            deprecated_at="2026-06-01",
        )
    )
    assert store.has_archived_slug("oauth-2") is True
    assert store.has_archived_slug("oauth") is False

    store.write_rule(
        Rule(
            id="oauth-2026-12-24",
            statement="Date-disambiguated archived OAuth rule.",
            why="Retired.",
            created_at="2026-01-01",
            archived=True,
            deprecated_at="2026-12-24",
        )
    )
    assert store.has_archived_slug("oauth") is True
