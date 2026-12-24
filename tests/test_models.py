"""Tests for the data models in :mod:`mementic.models`."""

from __future__ import annotations

from dataclasses import fields

from mementic.models import RULE_FORMAT_VERSION, Constraint, Decision, Rule


def test_decision_defaults() -> None:
    """A Decision carries only v5 fields; paths default to empty."""
    d = Decision(id="d-1", title="Title", rationale="Why", created_at="2024-01-01T00:00:00Z")
    assert d.paths == []


def test_constraint_defaults_and_enforced_by() -> None:
    """A Constraint defaults to standalone (empty enforced_by)."""
    c = Constraint(id="c-1", description="Rule", created_at="2024-01-01T00:00:00Z")
    assert c.enforced_by == ""
    assert c.paths == []


def test_models_have_only_v5_fields() -> None:
    """Legacy v4 columns (status/source/modified_at) are gone from the models."""
    d = Decision(id="d-1", title="T", rationale="R", created_at="2024-01-01T00:00:00Z")
    assert "status" not in {field.name for field in fields(Decision)}
    assert not hasattr(d, "status")
    assert {field.name for field in fields(Constraint)} == {
        "id",
        "description",
        "enforced_by",
        "created_at",
        "paths",
    }


def test_rule_model_fields() -> None:
    """Rule is independent with no links, replaced_by, or status fields."""
    assert RULE_FORMAT_VERSION == "0.1"
    rule = Rule(
        id="use-console-helpers",
        statement="Use mementic.console helpers for CLI output.",
        created_at="2026-12-23",
    )
    field_names = {field.name for field in fields(Rule)}
    assert field_names == {
        "id",
        "kind",
        "statement",
        "why",
        "instead",
        "created_at",
        "scope",
        "check",
        "archived",
        "deprecated_at",
        "deprecated_reason",
    }
    assert "links" not in field_names
    assert "replaced_by" not in field_names
    assert "status" not in field_names
    assert rule.kind == "rule"
    assert rule.why == ""
    assert rule.instead == ""
    assert rule.scope == []
    assert rule.check is None
    assert rule.archived is False
    assert rule.deprecated_at is None
    assert rule.deprecated_reason is None
