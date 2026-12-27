"""Tests for mementic.inject — template loading and enforcement section sync."""

from __future__ import annotations

import importlib.resources
import re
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
    assert "## Mementic: Required Workflow" in template.splitlines()
    assert "HARD CONSTRAINT" not in template


def test_load_template_contains_cli_commands() -> None:
    """The template references all mementic CLI commands."""
    template = load_template()
    for command in (
        "mementic query -c",
        "mementic check -c",
        "mementic check --base <ref> -c",
        "mementic add",
        "mementic reject",
        "mementic deprecate",
        "mementic history",
    ):
        assert command in template, f"Template missing reference to {command}"


def test_load_template_omits_mandatory_file_gate_and_notes_optional_entity() -> None:
    """The mandatory file gate is removed and --scope/-s is documented as optional."""
    template = load_template()
    assert "File gate" not in template
    assert "query file" not in template
    assert "query files" not in template
    assert "pass\n   optional" in template or "pass optional" in template
    assert "`--scope` / `-s PATH`" in template


def test_load_template_uses_unified_query_command() -> None:
    """The query guidance uses unified mementic query instead of query keywords."""
    template = load_template()
    assert "mementic query -c <topic>" in template
    assert "query keywords" not in template


def test_load_template_keeps_three_steps_within_line_budget() -> None:
    """The three numbered steps survive inside the approved 35-line budget."""
    template = load_template()

    assert re.findall(r"(?m)^(\d+)\.", template) == ["1", "2", "3"]
    assert len(template.splitlines()) <= 35


def test_load_template_enforces_quiet_human_gated_contract() -> None:
    """The template omits noisy echoes/inline writes and gates rule mutations."""
    template = load_template()
    assert template.isascii()

    for forbidden in (
        "Record inline",
        "no gate",
        "Echo the",
        "Cite every",
        "per sub-task",
        "after recording an entry",
        "ask_question",
        "AskUserQuestion",
        "uv run mementic",
        "origin/main",
    ):
        assert forbidden not in template, f"Unexpected stale wording: {forbidden}"

    assert "1. **Required: Query first.**" in template
    assert "2. **Required: Check before done.**" in template
    assert "3. **Propose durable rules only.**" in template
    assert "Proactively\n   propose only essential, abstract" in template
    assert "no code internals" in template
    assert "never edit `.mementic/` files manually (reading is allowed)" in template
    assert "Never write rules inline" in template
    assert "text, why," in template
    assert "optional scope" in template
    assert "Approve/Skip" in template
    assert "without blocking" in template
    assert 'mementic add "<statement>" --why "..."' in template
    assert 'mementic reject "<proposal>" --why "..." --instead "..."' in template
    assert 'use `mementic reject`, not `mementic add "Never ..."`' in template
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


def test_sync_creates_missing_parent_directories(tmp_path: Path) -> None:
    """Syncing a nested target path creates missing parent directories cleanly."""
    target = tmp_path / ".cursor" / "rules" / "mementic.mdc"
    result = sync_enforcement(target, label=".cursor/rules/mementic.mdc")

    assert "Created .cursor/rules/mementic.mdc" in result
    assert target.exists()
    assert target.read_text(encoding="utf-8") == _block()


def test_sync_warns_when_parent_mkdir_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parent directory creation OSErrors return a warning instead of raising."""
    target = tmp_path / ".cursor" / "rules" / "mementic.mdc"

    def fail_mkdir(
        self: Path,
        mode: int = 0o777,
        parents: bool = False,
        exist_ok: bool = False,
    ) -> None:
        raise PermissionError("read-only parent")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)

    result = sync_enforcement(target, label=".cursor/rules/mementic.mdc")

    assert "Warning" in result
    assert ".cursor/rules/mementic.mdc" in result
    assert "read-only parent" in result
    assert not target.exists()


def test_sync_appends_to_existing_preserving_user_content(tmp_path: Path) -> None:
    """A file without a section gets the block appended; user content stays."""
    md = tmp_path / "AGENTS.md"
    md.write_text("# My Project\n\nSome user rules.\n", encoding="utf-8")

    result = sync_enforcement(md)

    assert "Appended" in result
    content = md.read_text(encoding="utf-8")
    assert content.startswith("# My Project\n\nSome user rules.\n")
    assert "## Mementic: Required Workflow" in content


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


def test_list_bundled_skills_includes_mementic_extract_repo() -> None:
    """Bundled skill discovery includes mementic-extract-repo in sorted order."""
    skills = list_bundled_skills()
    assert "mementic-extract-repo" in skills
    assert "mementic-extract" not in skills
    assert skills == sorted(skills)


def test_list_bundled_skills_returns_all_bundled_skills() -> None:
    """Bundled skill discovery returns the exact sorted skill set."""
    assert list_bundled_skills() == [
        "mementic-extract-repo",
        "mementic-extract-session",
        "mementic-verify",
    ]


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


def test_load_skill_returns_mementic_extract_repo_text() -> None:
    """load_skill returns the packaged mementic-extract-repo SKILL.md starting with frontmatter."""
    text = load_skill("mementic-extract-repo")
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

    bundled = list_bundled_skills()
    assert messages == [f"Installed {skills_dir / name / 'SKILL.md'}." for name in bundled]
    for name in bundled:
        target = skills_dir / name / "SKILL.md"
        assert target.exists()
        assert target.read_text(encoding="utf-8") == load_skill(name)

    labeled_dir = tmp_path / "labeled"
    labeled_messages = sync_skills(labeled_dir, label=".agents/skills")
    assert labeled_messages == [f"Installed .agents/skills/{name}/SKILL.md." for name in bundled]


def test_sync_skills_creates_missing_skills_in_sorted_order(tmp_path: Path) -> None:
    """sync_skills creates all bundled skills in deterministic sorted order."""
    skills_dir = tmp_path / "skills"
    messages = sync_skills(skills_dir, label=".agents/skills")

    expected = ["mementic-extract-repo", "mementic-extract-session", "mementic-verify"]
    assert messages == [f"Installed .agents/skills/{name}/SKILL.md." for name in expected]
    for name in expected:
        target = skills_dir / name / "SKILL.md"
        assert target.is_file()
        assert target.read_text(encoding="utf-8") == load_skill(name)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_sync_skills_leaves_up_to_date_file_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newline: str
) -> None:
    """Current LF or CRLF copies report up-to-date and perform no rewrite."""
    skills_dir = tmp_path / "skills"
    bundled = list_bundled_skills()
    expected_by_name: dict[str, bytes] = {}
    for name in bundled:
        target = skills_dir / name / "SKILL.md"
        target.parent.mkdir(parents=True)
        expected_bytes = load_skill(name).replace("\n", newline).encode("utf-8")
        target.write_bytes(expected_bytes)
        expected_by_name[name] = expected_bytes

    def fail_if_written(path: Path, content: str) -> None:
        raise AssertionError(f"Unexpected write to {path}")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail_if_written)

    messages = sync_skills(skills_dir, label=".agents/skills")

    assert messages == [f"Already up to date: .agents/skills/{name}/SKILL.md." for name in bundled]
    for name, expected_bytes in expected_by_name.items():
        assert (skills_dir / name / "SKILL.md").read_bytes() == expected_bytes


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_sync_skills_rewrites_on_template_change_preserving_crlf(
    tmp_path: Path, newline: str
) -> None:
    """Stale SKILL.md files are overwritten while preserving existing CRLF endings."""
    skills_dir = tmp_path / "skills"
    bundled = list_bundled_skills()
    for name in bundled:
        target = skills_dir / name / "SKILL.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(
            f"---{newline}name: {name}{newline}---{newline}stale{newline}".encode("utf-8")
        )

    messages = sync_skills(skills_dir, label=".agents/skills")

    assert messages == [f"Updated .agents/skills/{name}/SKILL.md." for name in bundled]
    for name in bundled:
        raw = (skills_dir / name / "SKILL.md").read_bytes()
        canonical = load_skill(name)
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

    extra = skills_dir / "mementic-extract-repo" / "notes.txt"
    extra.parent.mkdir(parents=True)
    extra.write_text("local notes\n", encoding="utf-8")

    sync_skills(skills_dir)

    assert sibling.read_text(encoding="utf-8") == "custom sibling skill\n"
    assert extra.read_text(encoding="utf-8") == "local notes\n"
    assert (skills_dir / "mementic-extract-repo" / "SKILL.md").exists()


def test_sync_skills_leaves_legacy_mementic_extract_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-existing mementic-extract/SKILL.md is left byte-identical when absent from bundle."""
    bundled = tmp_path / "bundled"
    for name in ("b-skill", "a-skill"):
        skill_dir = bundled / name
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(f"---\nname: {name}\n---\nbody\n", encoding="utf-8")

    monkeypatch.setattr("mementic.inject._skills_root", lambda: bundled)

    skills_dir = tmp_path / "skills"
    legacy = skills_dir / "mementic-extract" / "SKILL.md"
    legacy.parent.mkdir(parents=True)
    legacy_bytes = b"---\nname: mementic-extract\n---\nlegacy user copy\n"
    legacy.write_bytes(legacy_bytes)

    messages = sync_skills(skills_dir, label=".agents/skills")

    assert legacy.read_bytes() == legacy_bytes
    assert messages == [
        "Installed .agents/skills/a-skill/SKILL.md.",
        "Installed .agents/skills/b-skill/SKILL.md.",
    ]


def test_sync_skills_warns_on_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write OSErrors return a warning line instead of raising."""
    skills_dir = tmp_path / "write-fail"

    def fail(path: Path, content: str) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("mementic.inject._write_text_atomic", fail)

    bundled = list_bundled_skills()
    messages = sync_skills(skills_dir, label=".agents/skills")
    assert len(messages) == len(bundled)
    for name, message in zip(bundled, messages, strict=True):
        assert "Warning" in message
        assert f".agents/skills/{name}/SKILL.md" in message
        assert "permissions" in message
        assert not (skills_dir / name / "SKILL.md").exists()


def test_sync_skills_warns_on_mkdir_os_error(tmp_path: Path) -> None:
    """Directory-creation OSErrors return a warning line instead of raising."""
    blocked_dir = tmp_path / "blocked"
    blocked_dir.mkdir()
    bundled = list_bundled_skills()
    for name in bundled:
        (blocked_dir / name).write_text("file blocking mkdir\n", encoding="utf-8")

    messages = sync_skills(blocked_dir)
    assert len(messages) == len(bundled)
    for message in messages:
        assert "Warning" in message


def test_bundled_mementic_extract_repo_frontmatter_and_comment() -> None:
    """Packaged SKILL.md opens with valid YAML frontmatter followed by the managed comment."""
    resource = (
        importlib.resources.files("mementic")
        / "templates"
        / "skills"
        / "mementic-extract-repo"
        / "SKILL.md"
    )
    text = resource.read_text(encoding="utf-8").replace("\r\n", "\n")

    assert text.startswith("---\n")
    fields, next_line = _parse_frontmatter(text)
    assert fields["name"] == "mementic-extract-repo"
    assert len(fields["description"]) > 0
    assert next_line == "<!-- managed by mementic skill install; local edits are overwritten -->"


def test_bundled_mementic_extract_repo_commands_and_workflow() -> None:
    """Packaged SKILL.md uses valid CLI subcommands only and defines all 5 workflow steps."""
    text = load_skill("mementic-extract-repo")

    commands = set(re.findall(r"`mementic ([a-z][a-z0-9-]*)", text))
    assert commands >= {"status", "init", "list", "query", "add", "reject", "deprecate", "check"}
    assert commands <= set(_LAZY_COMMANDS)

    assert re.search(r"\bmementic_[a-z_]+\b", text) is None
    assert "mcp" not in text.lower()
    assert "`cd`" not in text
    assert "cd to" not in text.lower()
    assert "any directory" in text.lower()

    step_numbers = re.findall(r"(?m)^##\s+(\d+)\.", text)
    assert step_numbers == ["1", "2", "3", "4", "5"]

    for required_token in (
        ".mementic/rules/",
        "mementic list -n 0 -c",
        "--why",
        "--instead",
        "--scope",
        "-s",
        "--reason",
        "CHECK_GLOBAL_LIMIT",
        "mementic check",
        "mementic reject",
    ):
        assert required_token in text, f"SKILL.md missing required guidance token: {required_token}"


def test_bundled_mementic_extract_session_frontmatter_and_comment() -> None:
    """Packaged session SKILL.md opens with valid YAML frontmatter and managed comment."""
    resource = (
        importlib.resources.files("mementic")
        / "templates"
        / "skills"
        / "mementic-extract-session"
        / "SKILL.md"
    )
    text = resource.read_text(encoding="utf-8").replace("\r\n", "\n")

    assert text.startswith("---\n")
    fields, next_line = _parse_frontmatter(text)
    assert fields["name"] == "mementic-extract-session"
    assert len(fields["description"]) > 0
    assert next_line == "<!-- managed by mementic skill install; local edits are overwritten -->"


def test_bundled_mementic_extract_session_commands_and_workflow() -> None:
    """Packaged session SKILL.md enforces strict curation, noise filter, and approval gate."""
    text = load_skill("mementic-extract-session")

    assert "# Mementic Extract (Session)" in text

    commands = set(re.findall(r"`mementic ([a-z][a-z0-9-]*)", text))
    assert commands >= {"status", "init", "list", "query", "history", "add", "reject", "deprecate"}
    assert commands <= set(_LAZY_COMMANDS)

    assert re.search(r"\bmementic_[a-z_]+\b", text) is None
    assert "mcp" not in text.lower()

    for required_token in (
        "0 to 5",
        "No durable architectural rules or rejected alternatives found in this session.",
        "Active rules",
        "Rejected alternatives",
        "Deprecations",
        "Approve / Edit / Skip",
        "--why",
        "--instead",
        "--reason",
        "--scope",
        "-s",
        "one-off",
        "refactor",
        "linter",
        "TODO",
        "stop immediately",
        "do not auto-initialize",
    ):
        assert required_token in text, f"session SKILL.md missing required token: {required_token}"


def test_bundled_mementic_verify_frontmatter_and_comment() -> None:
    """Packaged verify SKILL.md opens with valid YAML frontmatter and managed comment."""
    resource = (
        importlib.resources.files("mementic")
        / "templates"
        / "skills"
        / "mementic-verify"
        / "SKILL.md"
    )
    text = resource.read_text(encoding="utf-8").replace("\r\n", "\n")

    assert text.startswith("---\n")
    fields, next_line = _parse_frontmatter(text)
    assert fields["name"] == "mementic-verify"
    assert len(fields["description"]) > 0
    assert next_line == "<!-- managed by mementic skill install; local edits are overwritten -->"


def test_bundled_mementic_verify_commands_and_workflow() -> None:
    """Packaged verify SKILL.md uses valid CLI subcommands and defines the verify workflow."""
    text = load_skill("mementic-verify")

    assert "# Mementic Verify" in text

    commands = set(re.findall(r"`mementic ([a-z][a-z0-9-]*)", text))
    assert commands >= {"status", "check", "list", "query"}
    assert commands <= set(_LAZY_COMMANDS)

    assert re.search(r"\bmementic_[a-z_]+\b", text) is None
    assert "mcp" not in text.lower()
    assert "`cd`" not in text
    assert "cd to" not in text.lower()
    assert "any directory" in text.lower()
    assert "read-only" in text.lower()

    for required_token in (
        "mementic status",
        "mementic check",
        "mementic list --kind rejected -n 0 -c",
        "mementic list -n 0 -c",
        "mementic query -c",
        ".mementic/rules/<id>.md",
        "git ls-files --others --exclude-standard",
        "PASS",
        "FAIL",
        "Violations",
        "Revived Rejected Ideas",
        "mementic-extract-session",
    ):
        assert required_token in text, f"verify SKILL.md missing required token: {required_token}"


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
