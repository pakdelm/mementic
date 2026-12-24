"""Tests for mementic.inject — template loading and enforcement section sync."""

from __future__ import annotations

import importlib.resources
import re
import subprocess
from pathlib import Path

import pytest

from mementic.cli import _LAZY_COMMANDS
from mementic.inject import (
    END_MARKER,
    START_MARKER,
    is_memory_dir_gitignored,
    list_bundled_skills,
    load_skill,
    load_template,
    sync_enforcement,
    sync_gitignore,
    sync_skills,
)


def _block() -> str:
    """The current marker-wrapped enforcement block with trailing newline."""
    return load_template().strip() + "\n"


def _stale_block() -> str:
    """A marker-wrapped block from an older mementic version."""
    return (
        f"{START_MARKER}\n## Mementic Memory (HARD CONSTRAINT — ALWAYS ACTIVE)\n\n"
        f"Outdated enforcement content.\n{END_MARKER}\n"
    )


def test_load_template_returns_string() -> None:
    """load_template returns a non-empty string."""
    result = load_template()
    assert isinstance(result, str)
    assert len(result) > 0


def test_load_template_contains_markers() -> None:
    """The loaded template is wrapped in sync markers."""
    template = load_template()
    assert template.startswith(START_MARKER)
    assert template.strip().endswith(END_MARKER)


def test_load_template_contains_heading() -> None:
    """The loaded template contains the clean enforcement heading without shouting."""
    template = load_template()
    assert "## Mementic Memory" in template.splitlines()
    assert "HARD CONSTRAINT" not in template


def test_load_template_contains_cli_commands() -> None:
    """The template references all mementic CLI commands."""
    template = load_template()
    for command in (
        "mementic query -c",
        "mementic check --base",
        "mementic add",
        "mementic reject",
        "mementic deprecate",
        "mementic history",
    ):
        assert command in template, f"Template missing reference to {command}"


def test_load_template_omits_mandatory_file_gate_and_notes_optional_entity() -> None:
    """The mandatory file gate is removed and --scope/-e is documented as optional."""
    template = load_template()
    assert "File gate" not in template
    assert "query file" not in template
    assert "query files" not in template
    assert "pass\n   optional" in template or "pass optional" in template
    assert "`--scope` / `-e PATH`" in template


def test_load_template_uses_unified_query_command() -> None:
    """The query guidance uses unified mementic query instead of query keywords."""
    template = load_template()
    assert "mementic query -c <topic>" in template
    assert "query keywords" not in template


def test_load_template_keeps_three_steps_within_line_budget() -> None:
    """The three numbered steps survive inside the approved 28-line budget."""
    template = load_template()

    assert re.findall(r"(?m)^(\d+)\.", template) == ["1", "2", "3"]
    assert len(template.splitlines()) <= 28


def test_load_template_enforces_quiet_human_gated_contract() -> None:
    """The template omits noisy echoes/inline writes and gates rule mutations."""
    template = load_template()

    for forbidden in (
        "Record inline",
        "no gate",
        "Echo the",
        "Cite every",
        "per sub-task",
        "after recording an entry",
        "ask_question",
        "AskUserQuestion",
    ):
        assert forbidden not in template, f"Unexpected stale wording: {forbidden}"

    assert "Never write rules inline" in template
    assert "text, why," in template
    assert "optional scope" in template
    assert "Approve/Skip" in template
    assert "without blocking" in template
    assert template.index("mementic history") < template.index("only after approval")


def test_enforcement_commands_resolve_in_lazy_commands() -> None:
    """Every mementic subcommand named in enforcement.md resolves in _LAZY_COMMANDS."""
    template = load_template()
    commands = set(re.findall(r"`mementic ([a-z][a-z0-9-]*)", template))
    assert commands >= {"query", "check", "add", "reject", "deprecate", "history"}
    assert commands <= set(_LAZY_COMMANDS)


def test_agents_md_matches_enforcement_template() -> None:
    """The repo AGENTS.md marker block stays byte-identical to the packaged template."""
    repo_root = Path(__file__).resolve().parents[1]
    agents_text = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    start = agents_text.index(START_MARKER)
    end = agents_text.index(END_MARKER) + len(END_MARKER)
    assert agents_text[start:end] == load_template().strip()


def test_sync_creates_missing_file(tmp_path: Path) -> None:
    """When AGENTS.md does not exist, sync creates it with the block."""
    md = tmp_path / "AGENTS.md"
    result = sync_enforcement(md)

    assert "Created" in result
    assert md.exists()
    assert md.read_text(encoding="utf-8") == _block()


def test_sync_appends_to_existing_preserving_user_content(tmp_path: Path) -> None:
    """A file without a section gets the block appended; user content stays."""
    md = tmp_path / "AGENTS.md"
    md.write_text("# My Project\n\nSome user rules.\n", encoding="utf-8")

    result = sync_enforcement(md)

    assert "Appended" in result
    content = md.read_text(encoding="utf-8")
    assert content.startswith("# My Project\n\nSome user rules.\n")
    assert "## Mementic Memory" in content


def test_sync_replaces_between_markers_preserving_surrounding_content(
    tmp_path: Path,
) -> None:
    """User content above and below the marker section survives byte-for-byte."""
    md = tmp_path / "AGENTS.md"
    above = "# My Project\n\nUser rules above.\n\n"
    below = "\n## User Section\n\nContent below the section.\n"
    md.write_text(f"{above}{_stale_block()}{below}", encoding="utf-8")

    result = sync_enforcement(md)

    assert "Updated" in result
    content = md.read_text(encoding="utf-8")
    assert content.startswith(above)
    assert content.endswith(below)
    assert _stale_block() not in content
    assert _block() in content


def test_sync_is_idempotent(tmp_path: Path) -> None:
    """Syncing twice with the same template yields a byte-identical file."""
    md = tmp_path / "AGENTS.md"
    sync_enforcement(md)
    first = md.read_text(encoding="utf-8")

    result = sync_enforcement(md)

    assert "already up to date" in result
    assert md.read_text(encoding="utf-8") == first


def test_sync_updates_older_section_in_place(tmp_path: Path) -> None:
    """A newer mementic template replaces an older section between markers."""
    md = tmp_path / "AGENTS.md"
    md.write_text(f"# Project\n\n{_stale_block()}", encoding="utf-8")

    sync_enforcement(md)

    content = md.read_text(encoding="utf-8")
    assert "Outdated enforcement content." not in content
    assert content.count(START_MARKER) == 1
    assert content.count(END_MARKER) == 1


def test_sync_warns_on_corrupt_markers(tmp_path: Path) -> None:
    """A start marker without an end marker produces a warning and no write."""
    md = tmp_path / "AGENTS.md"
    original = f"# Project\n\n{START_MARKER}\nBroken section.\n"
    md.write_text(original, encoding="utf-8")

    result = sync_enforcement(md)

    assert "Warning" in result
    assert "manual fix" in result
    assert md.read_text(encoding="utf-8") == original


def test_sync_enforcement_warns_when_write_fails(tmp_path: Path, monkeypatch) -> None:
    """A read-only target returns a warning instead of raising."""
    md = tmp_path / "AGENTS.md"

    def fail(path: Path, content: str) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail)

    result = sync_enforcement(md)

    assert "Warning" in result
    assert "permissions" in result
    assert not md.exists()


def test_sync_enforcement_leaves_target_untouched_on_replace_failure(
    tmp_path: Path, monkeypatch
) -> None:
    """A failed replace leaves the existing file and no temporary file."""
    md = tmp_path / "AGENTS.md"
    original = "# Project\n"
    md.write_text(original, encoding="utf-8")

    def fail(src: str, dst: Path) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("mementic.inject.os.replace", fail)

    result = sync_enforcement(md)

    assert "Warning" in result
    assert md.read_text(encoding="utf-8") == original
    assert list(tmp_path.glob(".AGENTS.md.*.tmp")) == []


def test_sync_gitignore_adds_entry_in_git_work_tree(tmp_path: Path) -> None:
    """A Git work tree gets .mementic/ appended to .gitignore."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)

    result = sync_gitignore(tmp_path)

    assert result is not None
    assert "Added" in result
    assert ".mementic/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")


def test_sync_gitignore_is_idempotent(tmp_path: Path) -> None:
    """A second sync does not duplicate the entry."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    sync_gitignore(tmp_path)

    assert sync_gitignore(tmp_path) is None
    content = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert content.count(".mementic/") == 1


def test_sync_gitignore_skips_non_git_directory(tmp_path: Path) -> None:
    """Outside a Git work tree no .gitignore is created."""
    assert sync_gitignore(tmp_path) is None
    assert not (tmp_path / ".gitignore").exists()


def test_sync_gitignore_warns_when_write_fails(tmp_path: Path, monkeypatch) -> None:
    """A read-only .gitignore returns the exact line to add."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)

    def fail(path: Path, content: str) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail)

    result = sync_gitignore(tmp_path)

    assert result is not None
    assert "Warning" in result
    assert ".mementic/" in result


@pytest.mark.parametrize("entry", ["/.mementic/", ".mementic", ".mementic/**", "**/.mementic/"])
def test_sync_gitignore_recognizes_equivalent_entries(tmp_path: Path, entry: str) -> None:
    """Equivalent ignore entries are not duplicated."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    gitignore = tmp_path / ".gitignore"
    original = f"# Python\n{entry}\n".encode()
    gitignore.write_bytes(original)

    assert sync_gitignore(tmp_path) is None
    assert gitignore.read_bytes() == original


def test_sync_gitignore_preserves_line_endings(tmp_path: Path) -> None:
    """Appending an entry keeps the file's CRLF endings."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    gitignore = tmp_path / ".gitignore"
    gitignore.write_bytes(b"# Python\r\n*.pyc\r\n")

    sync_gitignore(tmp_path)

    assert gitignore.read_bytes() == b"# Python\r\n*.pyc\r\n\r\n.mementic/\r\n"


def test_sync_gitignore_preserves_non_utf8_bytes(tmp_path: Path) -> None:
    """A non-UTF-8 comment survives the append unchanged."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    gitignore = tmp_path / ".gitignore"
    gitignore.write_bytes(b"# caf\xe9\n")

    result = sync_gitignore(tmp_path)

    assert result is not None
    assert gitignore.read_bytes() == b"# caf\xe9\n\n.mementic/\n"


def test_sync_enforcement_preserves_crlf(tmp_path: Path) -> None:
    """Updating a CRLF AGENTS.md keeps every line ending CRLF."""
    md = tmp_path / "AGENTS.md"
    md.write_bytes(b"# Project\r\n\r\n" + _stale_block().replace("\n", "\r\n").encode("utf-8"))

    sync_enforcement(md)

    content = md.read_bytes()
    assert content.startswith(b"# Project\r\n\r\n")
    assert content.count(b"\n") == content.count(b"\r\n")


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Parse single-line YAML frontmatter using stdlib only and return (fields, next_line)."""
    lines = text.splitlines()
    assert lines[0] == "---"
    closing_index = lines.index("---", 1)
    fields: dict[str, str] = {}
    for line in lines[1:closing_index]:
        assert ":" in line, f"Invalid frontmatter line: {line!r}"
        key, value = line.split(":", 1)
        clean_key = key.strip()
        clean_value = value.strip()
        assert clean_key and clean_key not in fields
        assert clean_value
        if not (
            (clean_value.startswith('"') and clean_value.endswith('"'))
            or (clean_value.startswith("'") and clean_value.endswith("'"))
        ):
            assert ":" not in clean_value, f"Unquoted colon in frontmatter value: {line!r}"
        fields[clean_key] = clean_value
    next_line = lines[closing_index + 1] if closing_index + 1 < len(lines) else ""
    return fields, next_line


def test_list_bundled_skills_returns_mementic_extract() -> None:
    """Bundled skill discovery includes mementic-extract in sorted order."""
    skills = list_bundled_skills()
    assert "mementic-extract" in skills
    assert skills == sorted(skills)


def test_list_bundled_skills_skips_non_skill_entries_and_sorts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Entries without SKILL.md (such as __pycache__) are ignored and names are sorted."""
    (tmp_path / "z-skill").mkdir()
    (tmp_path / "z-skill" / "SKILL.md").write_text("---\nname: z-skill\n---\n", encoding="utf-8")
    (tmp_path / "a-skill").mkdir()
    (tmp_path / "a-skill" / "SKILL.md").write_text("---\nname: a-skill\n---\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "x.pyc").write_bytes(b"\x00")
    (tmp_path / "empty-dir").mkdir()
    (tmp_path / "README.txt").write_text("not a skill\n", encoding="utf-8")

    monkeypatch.setattr("mementic.inject._skills_root", lambda: tmp_path)

    assert list_bundled_skills() == ["a-skill", "z-skill"]


def test_load_skill_returns_mementic_extract_text() -> None:
    """load_skill returns the packaged mementic-extract SKILL.md starting with frontmatter."""
    text = load_skill("mementic-extract")
    assert isinstance(text, str)
    assert len(text) > 0
    assert text.startswith("---\n")


@pytest.mark.parametrize("name", ["nonexistent", "", "../enforcement"])
def test_load_skill_rejects_unknown_name(name: str) -> None:
    """Unknown skill names and path-traversal strings raise KeyError."""
    with pytest.raises(KeyError):
        load_skill(name)


def test_sync_skills_creates_missing_skill(tmp_path: Path) -> None:
    """sync_skills creates missing skill directories and formats labeled status lines."""
    skills_dir = tmp_path / "skills"
    messages = sync_skills(skills_dir)

    target = skills_dir / "mementic-extract" / "SKILL.md"
    assert target.exists()
    assert target.read_text(encoding="utf-8") == load_skill("mementic-extract")
    assert messages == [f"Installed {target}."]

    labeled_dir = tmp_path / "labeled"
    labeled_messages = sync_skills(labeled_dir, label=".agents/skills")
    assert labeled_messages == ["Installed .agents/skills/mementic-extract/SKILL.md."]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_sync_skills_leaves_up_to_date_file_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newline: str
) -> None:
    """Current LF or CRLF copies report up-to-date and perform no rewrite."""
    skills_dir = tmp_path / "skills"
    target = skills_dir / "mementic-extract" / "SKILL.md"
    target.parent.mkdir(parents=True)
    expected_bytes = load_skill("mementic-extract").replace("\n", newline).encode("utf-8")
    target.write_bytes(expected_bytes)

    def fail_if_written(path: Path, content: str) -> None:
        raise AssertionError(f"Unexpected write to {path}")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail_if_written)

    messages = sync_skills(skills_dir, label=".agents/skills")

    assert messages == ["Already up to date: .agents/skills/mementic-extract/SKILL.md."]
    assert target.read_bytes() == expected_bytes


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_sync_skills_rewrites_on_template_change_preserving_crlf(
    tmp_path: Path, newline: str
) -> None:
    """Stale SKILL.md files are overwritten while preserving existing CRLF endings."""
    skills_dir = tmp_path / "skills"
    target = skills_dir / "mementic-extract" / "SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_bytes(
        f"---{newline}name: mementic-extract{newline}---{newline}stale{newline}".encode("utf-8")
    )

    messages = sync_skills(skills_dir, label=".agents/skills")

    assert messages == ["Updated .agents/skills/mementic-extract/SKILL.md."]
    raw = target.read_bytes()
    canonical = load_skill("mementic-extract")
    assert raw == canonical.replace("\n", newline).encode("utf-8")
    if newline == "\r\n":
        assert raw.count(b"\n") == raw.count(b"\r\n")
        assert b"\r\r\n" not in raw


def test_sync_skills_iterates_in_sorted_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sync_skills processes bundled skills in deterministic sorted order."""
    bundled = tmp_path / "bundled"
    for name in ("z-skill", "a-skill"):
        skill_dir = bundled / name
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(f"---\nname: {name}\n---\nbody\n", encoding="utf-8")

    monkeypatch.setattr("mementic.inject._skills_root", lambda: bundled)

    messages = sync_skills(tmp_path / "installed", label=".agents/skills")

    assert messages == [
        "Installed .agents/skills/a-skill/SKILL.md.",
        "Installed .agents/skills/z-skill/SKILL.md.",
    ]


def test_sync_skills_preserves_siblings_and_extra_files(tmp_path: Path) -> None:
    """Sibling skill directories and extra files inside the skill directory are untouched."""
    skills_dir = tmp_path / "skills"
    sibling = skills_dir / "other-skill" / "SKILL.md"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("custom sibling skill\n", encoding="utf-8")

    extra = skills_dir / "mementic-extract" / "notes.txt"
    extra.parent.mkdir(parents=True)
    extra.write_text("local notes\n", encoding="utf-8")

    sync_skills(skills_dir)

    assert sibling.read_text(encoding="utf-8") == "custom sibling skill\n"
    assert extra.read_text(encoding="utf-8") == "local notes\n"
    assert (skills_dir / "mementic-extract" / "SKILL.md").exists()


def test_sync_skills_warns_on_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write OSErrors return a warning line instead of raising."""
    skills_dir = tmp_path / "write-fail"

    def fail(path: Path, content: str) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail)

    messages = sync_skills(skills_dir, label=".agents/skills")
    assert len(messages) == 1
    assert "Warning" in messages[0]
    assert ".agents/skills/mementic-extract/SKILL.md" in messages[0]
    assert "permissions" in messages[0]
    assert not (skills_dir / "mementic-extract" / "SKILL.md").exists()


def test_sync_skills_warns_on_mkdir_os_error(tmp_path: Path) -> None:
    """Directory-creation OSErrors return a warning line instead of raising."""
    blocked_dir = tmp_path / "blocked"
    blocked_dir.mkdir()
    (blocked_dir / "mementic-extract").write_text("file blocking mkdir\n", encoding="utf-8")

    messages = sync_skills(blocked_dir)
    assert len(messages) == 1
    assert "Warning" in messages[0]


def test_bundled_mementic_extract_frontmatter_and_comment() -> None:
    """Packaged SKILL.md opens with valid YAML frontmatter followed by the managed comment."""
    resource = (
        importlib.resources.files("mementic")
        / "templates"
        / "skills"
        / "mementic-extract"
        / "SKILL.md"
    )
    text = resource.read_text(encoding="utf-8").replace("\r\n", "\n")

    assert text.startswith("---\n")
    fields, next_line = _parse_frontmatter(text)
    assert fields["name"] == "mementic-extract"
    assert len(fields["description"]) > 0
    assert next_line == "<!-- managed by mementic skill install; local edits are overwritten -->"


def test_bundled_mementic_extract_commands_and_workflow() -> None:
    """Packaged SKILL.md uses valid CLI subcommands only and defines all 5 workflow steps."""
    text = load_skill("mementic-extract")

    commands = set(re.findall(r"`mementic ([a-z][a-z0-9-]*)", text))
    assert commands >= {"status", "init", "list", "query", "add", "deprecate", "check"}
    assert commands <= set(_LAZY_COMMANDS)

    assert re.search(r"\bmementic_[a-z_]+\b", text) is None
    assert "mcp" not in text.lower()

    step_numbers = re.findall(r"(?m)^##\s+(\d+)\.", text)
    assert step_numbers == ["1", "2", "3", "4", "5"]

    for required_token in (
        "-n 0 -c",
        "--rationale",
        "-d",
        "-e",
        "--replaced-by",
        "CHECK_GLOBAL_LIMIT",
        "mementic check --decisions",
        "mementic list decisions -n 0 -c",
        "mementic list constraints -n 0 -c",
    ):
        assert required_token in text, f"SKILL.md missing required guidance token: {required_token}"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, False),
        ("", False),
        ("*.pyc\n.venv/\n", False),
        ("# .mementic/\n", False),
        ("!.mementic/\n", False),
        ("/.mementic/graph.db*\n", False),
        (".mementic/\n", True),
        ("/.mementic/\n", True),
        (".mementic\n", True),
        ("/.mementic\n", True),
        (".mementic/**\n", True),
        ("**/.mementic/\n", True),
    ],
)
def test_is_memory_dir_gitignored_read_only(
    tmp_path: Path,
    content: str | None,
    expected: bool,
) -> None:
    """is_memory_dir_gitignored detects .mementic/ ignores without mutating .gitignore."""
    gitignore = tmp_path / ".gitignore"
    if content is not None:
        gitignore.write_text(content, encoding="utf-8")

    assert is_memory_dir_gitignored(tmp_path) is expected

    if content is None:
        assert not gitignore.exists()
    else:
        assert gitignore.read_text(encoding="utf-8") == content
