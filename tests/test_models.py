"""Tests for the data models in :mod:`mementic.models`."""

from __future__ import annotations

from dataclasses import fields

from mementic.models import RULE_FORMAT_VERSION, Rule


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
