"""Tests for plain-text rule lifecycle operations in :mod:`mementic.entries`."""

from __future__ import annotations

from pathlib import Path

import pytest

from mementic.entries import RuleDeprecateOutcome, RuleDeprecateResult, RuleWriter
from mementic.paths import ForeignGraphPathError
from mementic.refs import AmbiguousRefError
from mementic.store import RuleStore


def test_rule_writer_add_reject_and_collisions(tmp_path: Path) -> None:
    """RuleWriter validates inputs, scopes, duplicates, and archive slug collisions."""
    project = tmp_path / "repo"
    rules_dir = project / ".mementic" / "rules"
    archive_dir = project / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    foreign = tmp_path / "other"
    (foreign / ".mementic" / "rules").mkdir(parents=True)

    store = RuleStore(rules_dir, archive_dir)
    writer = RuleWriter(store, base_dir=project)

    rule, path = writer.add_rule(
        "Use console helpers",
        why="Consistent palette and lazy Rich imports.",
        scope=["mementic/cli/", "./mementic/cli/", "mementic/console.py"],
    )
    assert rule.id == "use-console-helpers"
    assert rule.kind == "rule"
    assert rule.scope == ["mementic/cli/", "mementic/console.py"]
    assert len(rule.created_at) == 10
    assert path == rules_dir / "use-console-helpers.md"
    assert path.is_file()

    rejected, rejected_path = writer.reject_rule(
        "Add user flag to skill install",
        why="User skill directories vary across harnesses.",
        instead="Use --dir explicitly.",
        scope=["mementic/cli/skill.py"],
    )
    assert rejected.id == "add-user-flag-to-skill-install"
    assert rejected.kind == "rejected"
    assert rejected.instead == "Use --dir explicitly."
    assert rejected_path.is_file()

    with pytest.raises(ValueError, match="statement"):
        writer.add_rule("   ", why="Needs statement")
    with pytest.raises(ValueError, match="why"):
        writer.add_rule("Non-empty rule", why="   ")
    with pytest.raises(ValueError, match="why"):
        writer.reject_rule("Non-empty proposal", why="")

    for bad_scope in (".", "./", "", "   ", "src/.."):
        with pytest.raises(ValueError, match="omit --scope"):
            writer.add_rule("Scoped rule", why="Reason", scope=[bad_scope])

    with pytest.raises(ForeignGraphPathError):
        writer.add_rule("Foreign rule", why="Reason", scope=["../other/app.py"])

    with pytest.raises(ValueError, match="already exists"):
        writer.add_rule("Use console helpers", why="Duplicate active slug")

    writer.deprecate_rules(["use-console-helpers"], reason="retired")

    with pytest.raises(ValueError, match="--id"):
        writer.add_rule("Use console helpers", why="Collides with archived slug")

    readded, readded_path = writer.add_rule(
        "Use console helpers",
        why="Explicit non-colliding slug succeeds.",
        rule_id="use-console-helpers-v2",
    )
    assert readded.id == "use-console-helpers-v2"
    assert readded_path.is_file()


def test_rule_writer_deprecate_many_and_prefix(tmp_path: Path) -> None:
    """RuleWriter.deprecate_rules resolves prefixes atomically, deduplicates, and preserves body."""
    rules_dir = tmp_path / ".mementic" / "rules"
    archive_dir = tmp_path / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    store = RuleStore(rules_dir, archive_dir)
    writer = RuleWriter(store, base_dir=tmp_path)

    _, alpha_path = writer.add_rule(
        "Alpha rule",
        why="Alpha rationale.",
        rule_id="alpha-one",
    )
    writer.add_rule("Beta rule", why="Beta rationale.", rule_id="beta-two")
    writer.add_rule("Gamma rule", why="Gamma rationale.", rule_id="beta-three")

    custom_body = "Alpha custom body line 1\n\n## Why\nCustom   spacing preserved!\n\n- bullet\n"
    alpha_path.write_text(
        f'---\nmementic: "0.1"\nkind: rule\ncreated_at: "2026-12-23"\n---\n{custom_body}',
        encoding="utf-8",
    )

    with pytest.raises(AmbiguousRefError):
        writer.deprecate_rules(["alpha-o", "beta-"])
    assert alpha_path.is_file()
    assert store.list_rules(archived=True) == []

    with pytest.raises(ValueError, match="not found"):
        writer.deprecate_rules(["alpha-o", "missing-slug"])
    assert alpha_path.is_file()
    assert store.list_rules(archived=True) == []

    result = writer.deprecate_rules(
        ["ALP", "alpha-one", "BETA-TWO"],
        reason="consolidated",
    )
    assert isinstance(result, RuleDeprecateResult)
    assert len(result.outcomes) == 2
    assert all(isinstance(outcome, RuleDeprecateOutcome) for outcome in result.outcomes)
    assert [outcome.rule_id for outcome in result.outcomes] == ["alpha-one", "beta-two"]

    alpha_archived = result.outcomes[0].archive_path
    assert alpha_archived.is_file()
    assert not alpha_path.exists()
    assert alpha_archived.read_text(encoding="utf-8").endswith(custom_body)

    archived_rules = {rule.id: rule for rule in store.list_rules(archived=True)}
    assert set(archived_rules) == {"alpha-one", "beta-two"}
    assert archived_rules["alpha-one"].deprecated_reason == "consolidated"
    assert [rule.id for rule in store.list_rules(archived=False)] == ["beta-three"]


def test_rule_writer_canonicalizes_scope_from_input_dir(tmp_path: Path) -> None:
    """RuleWriter resolves scope inputs from input_dir and stores them relative to base_dir."""
    repo = tmp_path / "repo"
    rules_dir = repo / ".mementic" / "rules"
    archive_dir = repo / ".mementic" / "archive"
    rules_dir.mkdir(parents=True)
    subdir = repo / "packages" / "api"
    subdir.mkdir(parents=True)

    store = RuleStore(rules_dir, archive_dir)
    writer = RuleWriter(store, base_dir=repo, input_dir=subdir)

    rule, _ = writer.add_rule(
        "Validate request schemas",
        why="Reject malformed inputs at boundary.",
        scope=["handler.py", "routes/", "../shared/types.py"],
    )

    assert rule.scope == [
        "packages/api/handler.py",
        "packages/api/routes/",
        "packages/shared/types.py",
    ]
