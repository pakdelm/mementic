from __future__ import annotations

import inspect
import re
from pathlib import Path
from typing import Any

import pytest

import mementic.context
import mementic.context.builder
from mementic.context import (
    CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
    CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
    CONTEXT_PACK_DEFAULT_MAX_TOKENS,
    DEFAULT_EVOLUTION_MAX_TOKENS,
    FIELD_WEIGHT_DESCRIPTION,
    FIELD_WEIGHT_RATIONALE,
    FIELD_WEIGHT_TITLE,
    ConstraintMatch,
    ContextPackResult,
    DecisionMatch,
    RuleContextPackResult,
    RuleContextPackStats,
    SearchResult,
    build_context_pack,
    build_rule_context_pack,
    document_frequencies,
    format_constraint_line,
    format_evolution,
    format_merged_history,
    format_rule_file_history,
    format_rule_line,
    format_rule_merged_history,
    idf_weights,
    keyword_idf_score,
    rank_and_truncate,
)
from mementic.context.builder import (
    _ALL_STOP_WORDS_HINT,
    _compact_constraint_line,
    _compact_decision_line,
    _format_bound_paths,
    _rule_liveness_factor,
)
from mementic.context.render import _compact_evolution_line
from mementic.models import Constraint, Decision, Rule
from mementic.paths import ProjectPaths
from mementic.schema import utc_now
from mementic.text import (
    MAX_ENTITY_LIST_CHARS,
    estimate_tokens,
    slugify,
    truncate_entity_list,
)


def build_pack(*args: Any, **kwargs: Any) -> ContextPackResult:
    """Build a pack anchored at the repository root."""
    kwargs.setdefault("base_dir", Path(__file__).resolve().parent.parent)
    return build_context_pack(*args, **kwargs)


def _render_pack(*args: Any, **kwargs: Any) -> str:
    """Render a context pack body through the canonical builder."""
    return build_pack(*args, **kwargs).text


def make_decision(
    id: str = "d-001",
    title: str = "Use async",
    rationale: str = "Better performance",
    ts: str = "2024-01-01T00:00:00Z",
    paths: list[str] | None = None,
) -> Decision:
    return Decision(
        id=id,
        title=title,
        rationale=rationale,
        created_at=ts,
        paths=paths or [],
    )


def make_constraint(
    id: str = "c-001",
    description: str = "All I/O must be async",
    enforced_by: str = "d-001",
    ts: str = "2024-01-01T00:00:00Z",
    paths: list[str] | None = None,
) -> Constraint:
    return Constraint(
        id=id,
        description=description,
        enforced_by=enforced_by,
        created_at=ts,
        paths=paths or [],
    )


def d(d: Decision, score: int = 1) -> tuple[Decision, int]:
    """Wrap a Decision with overlap score."""
    return (d, score)


def c(c: Constraint, score: int = 1) -> tuple[Constraint, int]:
    """Wrap a Constraint with overlap score."""
    return (c, score)


class TestRankAndTruncate:
    def test_returns_selected_shown_total(self) -> None:
        items = [c(make_constraint(id="c-1"), 3)]
        selected, shown, total = rank_and_truncate(
            items, max_tokens=9999, line_formatter=_compact_constraint_line
        )
        assert len(selected) == 1
        assert shown == 1
        assert total == 1

    def test_sorts_by_overlap_descending(self) -> None:
        items = [
            c(make_constraint(id="c-low", description="Low"), 1),
            c(make_constraint(id="c-high", description="High"), 10),
            c(make_constraint(id="c-mid", description="Mid"), 5),
        ]
        selected, _, _ = rank_and_truncate(
            items, max_tokens=9999, line_formatter=_compact_constraint_line
        )
        ids = [x.id for x in selected]  # type: ignore[attr-defined]
        assert ids == ["c-high", "c-mid", "c-low"]

    def test_sorts_by_recency_for_equal_overlap(self) -> None:
        items = [
            c(make_constraint(id="c-old", ts="2023-01-01T00:00:00Z"), 1),
            c(make_constraint(id="c-new", ts="2025-01-01T00:00:00Z"), 1),
            c(make_constraint(id="c-mid", ts="2024-01-01T00:00:00Z"), 1),
        ]
        selected, _, _ = rank_and_truncate(
            items, max_tokens=9999, line_formatter=_compact_constraint_line
        )
        ids = [x.id for x in selected]  # type: ignore[attr-defined]
        assert ids == ["c-new", "c-mid", "c-old"]

    def test_truncates_at_token_budget(self) -> None:
        """Items that would exceed token budget are excluded (whole-item cut)."""
        items = [
            c(make_constraint(id="c-a", description="Alpha"), 5),
            c(make_constraint(id="c-b", description="Beta"), 3),
            c(make_constraint(id="c-c", description="Gamma"), 1),
        ]
        # Budget of 1 token — can't fit any compact line
        selected, shown, total = rank_and_truncate(
            items, max_tokens=1, line_formatter=_compact_constraint_line
        )
        assert shown == 0
        assert total == 3

    def test_truncates_at_token_budget_second_item_excluded(self) -> None:
        """Token budget that fits one item but not two."""
        items = [
            c(make_constraint(id="c-a", description="Alpha"), 5),
            c(make_constraint(id="c-b", description="Beta"), 3),
        ]
        # First line is ~12 tokens; max_tokens=20 fits first but not both.
        line_a = _compact_constraint_line(items[0][0])
        tokens_a = estimate_tokens(line_a)
        line_b = _compact_constraint_line(items[1][0])
        tokens_b = estimate_tokens(line_b)
        budget = tokens_a + (tokens_b // 2)  # fits first, not second
        selected, shown, _ = rank_and_truncate(
            items, max_tokens=budget, line_formatter=_compact_constraint_line
        )
        assert shown == 1
        assert selected[0].id == "c-a"

    def test_empty_items(self) -> None:
        items: list[tuple[Constraint, int]] = []
        selected, shown, total = rank_and_truncate(
            items, max_tokens=1000, line_formatter=_compact_constraint_line
        )
        assert selected == []
        assert shown == 0
        assert total == 0

    def test_all_items_fit_within_budget(self) -> None:
        items = [c(make_constraint(id=f"c-{i}"), 1) for i in range(3)]
        selected, shown, total = rank_and_truncate(
            items, max_tokens=9999, line_formatter=_compact_constraint_line
        )
        assert shown == 3
        assert total == 3


class TestFormatContextPack:
    def test_produces_expected_structure(self) -> None:
        decisions = [make_decision()]
        constraints = [make_constraint()]

        output = _render_pack(
            decisions,
            constraints,
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert output.startswith("## Architectural Context")
        assert "### Constraints (MUST follow)" in output
        assert "- All I/O must be async (#c-001)" in output
        assert "### Relevant Decisions" in output
        assert "- [2024-01-01] Use async: Better performance (#d-001)" in output

    def test_with_empty_lists(self) -> None:
        output: str = _render_pack(
            [],
            [],
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert output.startswith("## Architectural Context")
        assert "### Constraints (MUST follow)" in output
        assert "_None_" in output
        assert "### Relevant Decisions" in output
        assert "_None_" in output

    def test_with_only_decisions(self) -> None:
        decisions = [make_decision(title="Use pydantic")]
        output = _render_pack(
            decisions,
            [],
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert "### Constraints (MUST follow)" in output
        assert "_None_" in output  # No constraints
        assert "### Relevant Decisions" in output
        assert "- [2024-01-01] Use pydantic: Better performance (#d-001)" in output

    def test_with_only_constraints(self) -> None:
        constraints = [make_constraint(description="Must use type hints")]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert "### Constraints (MUST follow)" in output
        assert "- Must use type hints (#c-001)" in output
        assert "### Relevant Decisions" in output
        assert "_None_" in output  # No decisions

    def test_compact_format_no_c_prefix(self) -> None:
        """Compact format drops the [C] prefix."""
        constraints = [make_constraint(description="Must use double quotes")]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert "[C]" not in output
        assert "- Must use double quotes (#c-001)" in output

    def test_compact_format_no_enforced_by(self) -> None:
        """Compact format drops (enforced by: X)."""
        constraints = [make_constraint(description="A test rule", enforced_by="dec-42")]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert "enforced by" not in output
        assert "- A test rule (#c-001)" in output

    def test_compact_format_includes_title_and_utc_date(self) -> None:
        """Compact decision format includes title alongside rationale and UTC date prefix."""
        decisions = [make_decision(title="Pick DB", rationale="Chose PostgreSQL")]
        output = _render_pack(
            decisions,
            [],
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert "T00:00:00Z" not in output
        assert "- [2024-01-01] Pick DB: Chose PostgreSQL (#d-001)" in output

    def test_multiple_items(self) -> None:
        decisions = [
            make_decision(id="d-1", rationale="First decision"),
            make_decision(id="d-2", rationale="Second decision"),
        ]
        constraints = [
            make_constraint(id="c-1", description="Constraint 1"),
            make_constraint(id="c-2", description="Constraint 2"),
        ]
        output = _render_pack(
            decisions,
            constraints,
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
        )

        assert "- Constraint 1 (#c-1)" in output
        assert "- Constraint 2 (#c-2)" in output
        assert "- [2024-01-01] Use async: First decision (#d-1)" in output
        assert "- [2024-01-01] Use async: Second decision (#d-2)" in output

    def test_omission_note_constraints(self) -> None:
        """When constraints are truncated, an omission note is shown."""
        constraints = [
            make_constraint(id=f"c-{i}", description=f"Constraint {i}") for i in range(1, 20)
        ]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=60,
            max_decision_tokens=9999,
        )
        assert "more constraints omitted (token budget)" in output

    def test_omission_note_decisions(self) -> None:
        """When decisions are truncated, an omission note is shown."""
        decisions = [make_decision(id=f"d-{i}", rationale=f"Rationale {i}") for i in range(1, 20)]
        output = _render_pack(
            decisions,
            [],
            max_constraint_tokens=9999,
            max_decision_tokens=60,
        )
        assert "more decisions omitted (token budget)" in output

    def test_no_omission_note_when_all_fit(self) -> None:
        """No omission note when all items fit within the token budget."""
        constraints = [make_constraint(id="c-1", description="Only one")]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=9999,
            max_decision_tokens=9999,
        )
        assert "more constraints omitted" not in output

    def test_omission_note_when_all_omitted(self) -> None:
        """When ALL items are omitted due to tiny budget, italic note is shown."""
        constraints = [make_constraint(id="c-1", description="A somewhat long description")]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=1,  # impossibly small
            max_decision_tokens=9999,
        )
        assert "_... and 1 constraints omitted (token budget)._" in output

    def test_token_budget_constraints_consume_first(self) -> None:
        """Constraints are filled first; decisions get remaining budget."""
        # Many constraints consume most of the budget
        constraints = [
            make_constraint(id=f"c-{i}", description=f"Constraint {i}") for i in range(1, 10)
        ]
        decisions = [make_decision(id=f"d-{i}", rationale=f"Rationale {i}") for i in range(1, 10)]
        output = _render_pack(
            decisions,
            constraints,
            max_constraint_tokens=100,
            max_decision_tokens=100,
        )

        # Some constraints should be shown
        assert "Constraint" in output
        # Decisions may or may not appear depending on remaining budget
        # At minimum the sections exist
        assert "### Relevant Decisions" in output


class TestFormatEvolution:
    def test_basic_output(self) -> None:
        decisions = [d(make_decision(id="d-1", title="Title 1", rationale="Rationale 1"))]
        output = format_evolution("mementic/format.py", decisions)

        assert output.startswith("## Evolution of mementic/format.py")
        assert "Title 1" in output
        assert "Rationale 1" in output
        assert "2024-01-01" in output
        assert "(#d-1)" in output

    def test_preserves_title_and_date(self) -> None:
        """_compact_evolution_line keeps title and created_at for provenance."""
        decisions = [
            d(
                make_decision(
                    id="d-1",
                    title="Use Pydantic",
                    rationale="Strong validation",
                    ts="2025-06-01T12:00:00Z",
                )
            )
        ]
        output = format_evolution("test.py", decisions)

        assert "[2025-06-01T12:00:00Z] Use Pydantic" in output

    def test_no_decisions_found(self) -> None:
        output = format_evolution("nonexistent.py", [])

        assert "## Evolution of nonexistent.py" in output
        assert "No architectural decisions found for nonexistent.py." in output

    def test_multiple_decisions_sorted(self) -> None:
        """Decisions are ranked by overlap, recency, and status."""
        decisions = [
            d(make_decision(id="d-old", ts="2022-01-01T00:00:00Z"), 1),
            d(make_decision(id="d-new", ts="2024-01-01T00:00:00Z"), 1),
        ]
        output = format_evolution("test.py", decisions)

        # Newer should appear first
        idx_new = output.index("d-new")
        idx_old = output.index("d-old")
        assert idx_new < idx_old

    def test_omission_note_when_truncated(self) -> None:
        """Omission note appears when some decisions are dropped due to budget."""
        decisions = [
            d(make_decision(id=f"d-{i}", rationale=f"Rationale {i}"), 1) for i in range(1, 20)
        ]
        output = format_evolution("test.py", decisions, max_tokens=60)

        assert "more decisions omitted (token budget)" in output

    def test_tiny_budget_reports_omission_not_missing_history(self) -> None:
        """An over-budget decision is omitted, not reported as nonexistent."""
        decisions = [d(make_decision(id="d-1", rationale="A very long rationale line"))]
        output = format_evolution("test.py", decisions, max_tokens=1)

        assert "No architectural decisions found" not in output
        assert "more decisions omitted (token budget)" in output

    def test_no_omission_note_when_all_fit(self) -> None:
        """No omission note when all decisions fit within budget."""
        decisions = [d(make_decision(id="d-1", rationale="Short"), 1)]
        output = format_evolution("test.py", decisions, max_tokens=9999)

        assert "more decisions omitted" not in output


class TestFormatConstraintLine:
    @pytest.mark.parametrize(
        ("paths", "expected"),
        [
            (["src/a.py"], "- Hard rule (#c-1, bound: src/a.py)"),
            (["src/a.py", "src/b.py"], "- Hard rule (#c-1, bound: src/a.py, src/b.py)"),
            ([], "- Hard rule (#c-1, bound: none)"),
        ],
    )
    def test_formats_bound_and_unbound_constraints(self, paths: list[str], expected: str) -> None:
        constraint = make_constraint(id="c-1", description="Hard rule", paths=paths)
        assert format_constraint_line(constraint) == expected

    def test_takes_only_constraint_parameter(self) -> None:
        parameters = list(inspect.signature(format_constraint_line).parameters)
        assert parameters == ["constraint"]

    def test_truncates_long_bound_path_list_at_delimiter_boundary(self) -> None:
        paths = [f"src/very/deep/module/path_{index:02d}.py" for index in range(1, 6)]
        assert len(", ".join(paths)) > MAX_ENTITY_LIST_CHARS
        constraint = make_constraint(id="c-long", description="Hard rule", paths=paths)

        line = format_constraint_line(constraint)

        expected_bound = truncate_entity_list(paths)
        assert expected_bound.endswith("...")
        assert line == f"- Hard rule (#c-long, bound: {expected_bound})"
        assert paths[-1] not in line
        bound_body = expected_bound.removesuffix("...")
        assert all(segment in paths for segment in bound_body.split(", "))

    def test_truncates_single_long_bound_path_fallback(self) -> None:
        long_path = "src/" + "a" * (MAX_ENTITY_LIST_CHARS + 20) + ".py"
        constraint = make_constraint(id="c-single", description="Hard rule", paths=[long_path])

        line = format_constraint_line(constraint)

        expected_bound = f"{long_path[:MAX_ENTITY_LIST_CHARS]}..."
        assert line == f"- Hard rule (#c-single, bound: {expected_bound})"


class TestFormatMergedHistory:
    def test_renders_header_constraints_decisions_and_matched_annotations(self) -> None:
        queried = ["a.py", "b.py"]
        decisions = [
            (
                make_decision(
                    id="d-1",
                    title="Pick DB",
                    rationale="Chose PostgreSQL",
                    ts="2025-01-01T00:00:00Z",
                ),
                ["a.py"],
            )
        ]
        constraints = [
            (
                make_constraint(id="c-1", description="Use async", paths=["a.py"]),
                ["a.py", "b.py"],
            )
        ]

        output = format_merged_history(queried, decisions, constraints, max_tokens=9999)

        assert "## Files queried (2)" in output
        assert output.splitlines()[1] == "a.py, b.py"
        assert output.count("- Use async (#c-1, bound: a.py) (matched: a.py, b.py)") == 1
        assert (
            output.count(
                "- [2025-01-01T00:00:00Z] Pick DB: Chose PostgreSQL (#d-1) (matched: a.py)"
            )
            == 1
        )
        assert "hash" not in output.lower()
        assert "stale" not in output.lower()

    def test_ranks_decisions_by_matched_count_then_recency(self) -> None:
        queried = ["a.py", "b.py"]
        decisions = [
            (
                make_decision(id="d-single", rationale="single", ts="2025-06-01T00:00:00Z"),
                ["a.py"],
            ),
            (
                make_decision(id="d-double", rationale="double", ts="2024-01-01T00:00:00Z"),
                ["a.py", "b.py"],
            ),
        ]
        output = format_merged_history(queried, decisions, [], max_tokens=9999)
        assert output.index("d-double") < output.index("d-single")

        equal_counts = [
            (make_decision(id="d-old", rationale="old", ts="2023-01-01T00:00:00Z"), ["a.py"]),
            (make_decision(id="d-new", rationale="new", ts="2025-01-01T00:00:00Z"), ["a.py"]),
        ]
        equal_output = format_merged_history(["a.py"], equal_counts, [], max_tokens=9999)
        assert equal_output.index("d-new") < equal_output.index("d-old")

    def test_truncates_decisions_under_budget_without_truncating_constraints(self) -> None:
        constraints = [
            (make_constraint(id="c-1", description="First rule"), ["a.py"]),
            (make_constraint(id="c-2", description="Second rule"), ["b.py"]),
        ]
        decisions = [
            (make_decision(id="d-1", rationale="First decision"), ["a.py"]),
            (make_decision(id="d-2", rationale="Second decision"), ["a.py"]),
        ]

        output = format_merged_history(["a.py", "b.py"], decisions, constraints, max_tokens=1)

        assert "more decisions omitted (token budget)" in output
        assert "- First rule (#c-1, bound: none) (matched: a.py)" in output
        assert "- Second rule (#c-2, bound: none) (matched: b.py)" in output
        assert output.index("c-1") < output.index("c-2")
        assert "d-1" not in output
        assert "d-2" not in output

    def test_reports_unmatched_paths_and_all_unmatched_layout(self) -> None:
        output = format_merged_history(
            ["ghost/a.py", "ghost/b.py"],
            [],
            [],
            unmatched_paths=["ghost/a.py", "ghost/b.py"],
            max_tokens=9999,
        )

        assert "## Files queried (2)" in output
        assert "### Unmatched paths" in output
        assert "- ghost/a.py" in output
        assert "- ghost/b.py" in output
        assert "### Constraints" not in output
        assert "### Decisions" not in output

    def test_truncates_bound_paths_while_preserving_untruncated_matched_suffix(self) -> None:
        paths = [f"src/very/deep/module/path_{index:02d}.py" for index in range(1, 6)]
        assert len(", ".join(paths)) > MAX_ENTITY_LIST_CHARS
        constraint = make_constraint(id="c-wide", description="Wide rule", paths=paths)

        output = format_merged_history(
            paths,
            [],
            [(constraint, paths)],
            max_tokens=9999,
        )

        rendered_line = next(
            line for line in output.splitlines() if line.startswith("- Wide rule (#c-wide, ")
        )
        rendered_prefix, matched_suffix = rendered_line.split(" (matched: ", maxsplit=1)
        rendered_matched = matched_suffix.removesuffix(")")
        expected_bound = truncate_entity_list(paths)

        assert rendered_prefix == f"- Wide rule (#c-wide, bound: {expected_bound})"
        assert "..." in rendered_prefix
        assert matched_suffix.endswith(")")
        assert "..." not in rendered_matched
        assert rendered_matched == ", ".join(paths)


class TestCompactConstraintLine:
    def test_format(self) -> None:
        c_obj = make_constraint(id="c-1", description="Use async everywhere")
        line = _compact_constraint_line(c_obj)
        assert line == "- Use async everywhere (#c-1)"

    def test_no_c_prefix(self) -> None:
        c_obj = make_constraint(id="c-1", description="A rule")
        assert "[C]" not in _compact_constraint_line(c_obj)

    def test_no_enforced_by(self) -> None:
        c_obj = make_constraint(id="c-1", description="A rule", enforced_by="d-1")
        assert "enforced by" not in _compact_constraint_line(c_obj)


class TestCompactDecisionLine:
    def test_format(self) -> None:
        d_obj = make_decision(id="d-1", title="Use async", rationale="Better performance")
        line = _compact_decision_line(d_obj)
        assert line == "- [2024-01-01] Use async: Better performance (#d-1)"

    def test_empty_title_falls_back_to_rationale_only(self) -> None:
        d_obj = make_decision(id="d-1", title="   ", rationale="Reason")
        assert _compact_decision_line(d_obj) == "- [2024-01-01] Reason (#d-1)"

    def test_includes_title_and_preserves_id_citation(self) -> None:
        d_obj = make_decision(
            id="d-cache",
            title="Use Redis cache",
            rationale="Sub-millisecond reads",
            paths=["mementic/cache.py"],
        )
        line = _compact_decision_line(d_obj)
        assert (
            line == "- [2024-01-01] Use Redis cache: Sub-millisecond reads"
            " (#d-cache, affects: mementic/cache.py)"
        )

    def test_title_counted_in_token_budget(self) -> None:
        short_rationale = "Fast."
        long_title = "Cache " + "architecture " * 30
        d_long = make_decision(id="d-long", title=long_title, rationale=short_rationale)
        d_short = make_decision(id="d-short", title="Cache", rationale=short_rationale)
        short_tokens = estimate_tokens(_compact_decision_line(d_short))
        long_tokens = estimate_tokens(_compact_decision_line(d_long))
        assert long_tokens > short_tokens

        # Budget fits d_short (plus rationale-only length of d_long) but not d_long with its title.
        result = build_pack(
            [d_long, d_short],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=short_tokens + 2,
            keywords=["cache"],
        )
        assert [d.id for d in result.decisions] == ["d-short"]
        assert result.stats.matched_decisions == 2
        assert result.stats.shown_decisions == 1

    @pytest.mark.parametrize(
        ("created_at", "title", "expected"),
        [
            (
                "2026-10-19T00:00:00Z",
                "Lazy CLI startup",
                "- [2026-10-19] Lazy CLI startup: Better performance (#d-1)",
            ),
            (
                "2026-10-19T23:30:00-02:00",
                "Use async",
                "- [2026-10-20] Use async: Better performance (#d-1)",
            ),
            (
                "2026-10-20T01:30:00+05:00",
                "Use async",
                "- [2026-10-19] Use async: Better performance (#d-1)",
            ),
            (
                "2026-10-19T14:00:00",
                "Use async",
                "- [2026-10-19] Use async: Better performance (#d-1)",
            ),
            (
                "2026-10-19T14:00:00Z",
                "   ",
                "- [2026-10-19] Better performance (#d-1)",
            ),
            (
                "",
                "Use async",
                "- Use async: Better performance (#d-1)",
            ),
            (
                "   ",
                "",
                "- Better performance (#d-1)",
            ),
            (
                "not-a-timestamp",
                "Use async",
                "- Use async: Better performance (#d-1)",
            ),
        ],
    )
    def test_date_prefix_parsing_and_utc_conversion(
        self, created_at: str, title: str, expected: str
    ) -> None:
        d_obj = make_decision(
            id="d-1",
            title=title,
            rationale="Better performance",
            ts=created_at,
        )
        assert _compact_decision_line(d_obj) == expected

    def test_date_prefix_counted_in_token_budget(self) -> None:
        d_dated = make_decision(
            id="d-dated",
            title="Cache",
            rationale="Fast.",
            ts="2026-10-19T12:00:00Z",
            paths=["missing.py"],
        )
        d_dateless = make_decision(
            id="d-dateless",
            title="Cache",
            rationale="Fast.",
            ts="",
            paths=["missing.py"],
        )
        dated_tokens = estimate_tokens(_compact_decision_line(d_dated))
        dateless_tokens = estimate_tokens(_compact_decision_line(d_dateless))
        assert dated_tokens > dateless_tokens

        over_budget = build_pack(
            [d_dated],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=dated_tokens - 1,
            keywords=["cache"],
            path_exists=lambda _p: False,
        )
        assert over_budget.decisions == []

        exact_budget = build_pack(
            [d_dated],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=dated_tokens,
            keywords=["cache"],
            path_exists=lambda _p: False,
        )
        assert [d.id for d in exact_budget.decisions] == ["d-dated"]
        assert "- [2026-10-19] Cache: Fast. (#d-dated, affects: missing.py (missing))" in (
            exact_budget.text
        )

    def test_recency_fallback_includes_decision_date_and_keeps_constraints_dateless(self) -> None:
        d_obj = make_decision(
            id="d-1",
            title="Use async",
            rationale="Better performance",
            ts="2026-10-19T22:00:00-03:00",
        )
        c_obj = make_constraint(
            id="c-1",
            description="All I/O must be async",
            ts="2026-10-19T22:00:00-03:00",
        )
        result = build_pack(
            [d_obj],
            [c_obj],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=None,
        )
        assert "- All I/O must be async (#c-1)" in result.text
        assert "- [2026-10-20] Use async: Better performance (#d-1)" in result.text


class TestCompactEvolutionLine:
    def test_format(self) -> None:
        d_obj = make_decision(
            id="d-1",
            title="Use Pydantic",
            rationale="Strong validation",
            ts="2024-06-01T00:00:00Z",
        )
        line = _compact_evolution_line(d_obj)
        assert line == ("- [2024-06-01T00:00:00Z] Use Pydantic: Strong validation (#d-1)")

    def test_preserves_title_and_date(self) -> None:
        d_obj = make_decision(
            id="d-2",
            title="Pick DB",
            rationale="PostgreSQL chosen",
            ts="2025-01-15T00:00:00Z",
        )
        line = _compact_evolution_line(d_obj)
        assert "[2025-01-15T00:00:00Z]" in line
        assert "Pick DB" in line


class TestSlugify:
    def test_basic_slug(self) -> None:
        assert slugify("Hello World") == "hello-world"

    def test_special_characters(self) -> None:
        assert slugify("Hello! @World#") == "hello-world"

    def test_multiple_spaces(self) -> None:
        assert slugify("Hello   World") == "hello-world"

    def test_trailing_dashes(self) -> None:
        assert slugify("-hello-world-") == "hello-world"

    def test_underscores(self) -> None:
        assert slugify("hello_world") == "hello-world"

    def test_mixed_case(self) -> None:
        assert slugify("Use async for I/O") == "use-async-for-io"

    def test_empty_string(self) -> None:
        assert slugify("") == ""

    def test_only_special_chars(self) -> None:
        assert slugify("!@#$%") == ""

    def test_max_length_truncates_at_word_boundary(self) -> None:
        result = slugify(
            "capture command must run conflict detection before saving",
            max_length=40,
        )
        # Should truncate at last hyphen within 40 chars
        assert len(result) <= 40
        assert result == "capture-command-must-run-conflict"

    def test_max_length_no_truncation_when_short(self) -> None:
        result = slugify("short-title", max_length=40)
        assert result == "short-title"

    def test_max_length_single_word_exceeds_limit(self) -> None:
        # Single long word with no hyphens — rsplit("-", 1)[0] returns the whole thing
        # truncated at max_length, minus trailing hyphens
        result = slugify("supercalifragilisticexpialidocious", max_length=10)
        assert len(result) <= 10
        assert result == "supercalif"

    def test_max_length_none_no_truncation(self) -> None:
        long_text = "a" * 200
        result = slugify(long_text)
        assert len(result) == 200


class TestTimestamp:
    ISO_8601_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+(?:\+\d{2}:\d{2}|Z)$")

    def test_returns_iso8601_format(self) -> None:
        ts = utc_now()
        assert self.ISO_8601_RE.match(ts), f"{ts!r} does not match ISO 8601"

    def test_returns_utc_timezone(self) -> None:
        ts = utc_now()
        assert ts.endswith("+00:00") or ts.endswith("Z")

    def test_two_calls_structure_identical(self) -> None:
        ts1 = utc_now()
        ts2 = utc_now()
        assert len(ts1) == len(ts2)
        assert self.ISO_8601_RE.match(ts1)
        assert self.ISO_8601_RE.match(ts2)


class TestCountTokens:
    """Tests for estimate_tokens()."""

    def test_returns_integer(self) -> None:
        """estimate_tokens returns an int."""
        result = estimate_tokens("hello world")
        assert isinstance(result, int)

    def test_short_text(self) -> None:
        """A short text returns a positive token count."""
        result = estimate_tokens("hello")
        assert result > 0

    def test_empty_string(self) -> None:
        """An empty string returns 0 tokens."""
        result = estimate_tokens("")
        assert result == 0

    def test_longer_text(self) -> None:
        """A 100-character string returns a reasonable estimate."""
        result = estimate_tokens("a" * 100)
        # len//4 heuristic: 25 tokens.
        assert result == 25

    def test_exact_quotient(self) -> None:
        """estimate_tokens uses the len(text) // 4 estimate exactly."""
        assert estimate_tokens("hello world foo") == len("hello world foo") // 4


def _make_constraint_with_entities(paths: list[str]) -> Constraint:
    """Build a Constraint with explicit bound paths for enrichment tests."""
    return Constraint(
        id="c-1",
        description="Hard rule",
        enforced_by="d-1",
        created_at="2024-01-01T00:00:00Z",
        paths=paths,
    )


def _make_decision_with_entities(paths: list[str]) -> Decision:
    """Build a Decision with explicit affected paths for enrichment tests."""
    return Decision(
        id="d-1",
        title="Title",
        rationale="Why",
        created_at="2024-01-01T00:00:00Z",
        paths=paths,
    )


class TestCompactEntityEnrichment:
    def test_compact_constraint_line_includes_bound_paths(self) -> None:
        c_obj = _make_constraint_with_entities(["models.py"])
        line = _compact_constraint_line(c_obj)
        assert "bound: models.py" in line

    def test_compact_constraint_line_omits_bound_when_empty(self) -> None:
        c_obj = _make_constraint_with_entities([])
        line = _compact_constraint_line(c_obj)
        assert "bound:" not in line

    def test_compact_decision_line_includes_affected_paths(self) -> None:
        d_obj = _make_decision_with_entities(["cli.py"])
        line = _compact_decision_line(d_obj)
        assert "affects: cli.py" in line

    def test_compact_decision_line_omits_affects_when_empty(self) -> None:
        d_obj = _make_decision_with_entities([])
        line = _compact_decision_line(d_obj)
        assert "affects:" not in line

    def test_compact_line_truncates_long_entity_list(self) -> None:
        long_paths = [f"src/very/deep/module/path_{i}.py" for i in range(20)]
        c_obj = _make_constraint_with_entities(long_paths)
        line = _compact_constraint_line(c_obj)
        assert "..." in line

        # Extract the bound portion (after "bound: " up to the closing paren)
        start = line.index("bound: ") + len("bound: ")
        end = line.rindex(")")
        bound_portion = line[start:end]
        assert len(bound_portion) <= 83  # 80 + 3 for the ellipsis

    def test_truncate_entity_list_short(self) -> None:
        assert truncate_entity_list(["a.py", "b.py"]) == "a.py, b.py"

    def test_truncate_entity_list_empty(self) -> None:
        assert truncate_entity_list([]) == ""

    def test_truncate_entity_list_at_separator_boundary(self) -> None:
        """Truncation cuts at the last `, ` boundary, not mid-token.

        Regression: previously used ``joined[:max_chars]``, which could split
        a path like ``src/modu...`` leaving a partial path that looks real.
        """
        entities = [
            "src/very/deep/module/path_one.py",
            "src/very/deep/module/path_two.py",
            "src/very/deep/module/path_three.py",
        ]
        result = truncate_entity_list(entities, max_chars=50)
        assert result.endswith("...")
        # No partial path token should appear: every comma-delimited segment
        # in the output must be a complete entry from the input.
        body = result[:-3]  # drop the ellipsis
        for segment in body.split(", "):
            assert segment in entities, f"partial path leaked: {segment!r}"

    def test_truncate_entity_list_single_long_path_fallback(self) -> None:
        """When no separator fits, fall back to a hard char-boundary cut."""
        long_path = "a" * 200
        result = truncate_entity_list([long_path], max_chars=50)
        assert result == "a" * 50 + "..."


def _corpus() -> list[Constraint | Decision]:
    """Small mixed corpus used to compute document frequencies."""
    return [
        make_constraint(id="c-argon", description="hash passwords with argon2"),
        make_constraint(id="c-api", description="api endpoints validate api input"),
        make_decision(
            id="d-argon-title", title="argon2 adoption", rationale="unrelated rationale text"
        ),
    ]


class TestDocumentFrequencies:
    def test_counts_entries_matching_any_field(self) -> None:
        corpus = _corpus()
        df = document_frequencies(corpus, ["argon2"])
        # c-argon (description) and d-argon-title (title) both contain it.
        assert df == {"argon2": 2}

    def test_entry_counts_once_across_fields(self) -> None:
        entry = make_decision(
            id="d-dup",
            title="argon2 hashing",
            rationale="argon2 again",
        )
        df = document_frequencies([entry], ["argon2"])
        assert df["argon2"] == 1

    def test_unmatched_keyword_has_zero_df(self) -> None:
        df = document_frequencies(_corpus(), ["zzz-nothing"])
        assert df["zzz-nothing"] == 0


class TestIdfWeights:
    def test_rare_keyword_outweighs_common(self) -> None:
        idf = idf_weights(10, {"rare": 1, "common": 10})
        assert idf["rare"] > idf["common"]

    def test_idf_is_strictly_positive(self) -> None:
        """Every keyword in a non-empty corpus gets a positive weight."""
        idf = idf_weights(10, {"unseen": 0, "rare": 1, "everywhere": 10})
        assert all(w > 0.0 for w in idf.values())

    def test_ubiquitous_keyword_scores_ln2(self) -> None:
        """Smoothed IDF: a keyword in every document stays positive and
        approaches ln(2) (exact value ln(1 + N/(N+1)) at df == N)."""
        import math

        idf = idf_weights(10, {"everywhere": 10})
        assert idf["everywhere"] == pytest.approx(math.log(1 + 10 / 11))
        assert idf["everywhere"] > 0.6  # near ln(2) ~= 0.693, never 0.0

    def test_zero_df_gets_max_idf(self) -> None:
        """df=0 scores the maximum ln(1 + N), above the df=1 weight."""
        import math

        idf = idf_weights(5, {"unseen": 0, "seen_once": 1})
        assert idf["unseen"] == pytest.approx(math.log(6))
        assert idf["unseen"] > idf["seen_once"]

    def test_empty_corpus_yields_zero_weights(self) -> None:
        idf = idf_weights(0, {"kw": 1})
        assert idf["kw"] == 0.0


class TestKeywordIdfScore:
    """Match semantics ported from the former keyword_overlap_score."""

    def _score(self, entry: Constraint | Decision, kws: list[str]) -> float:
        corpus = [*_corpus(), entry]
        idf = idf_weights(len(corpus), document_frequencies(corpus, kws))
        return keyword_idf_score(entry, kws, idf)

    def test_no_match_scores_zero(self) -> None:
        entry = make_constraint(id="c-none", description="totally unrelated words")
        assert self._score(entry, ["argon2"]) == 0.0

    def test_empty_keywords_score_zero(self) -> None:
        entry = make_constraint(id="c-any", description="anything")
        assert self._score(entry, []) == 0.0

    def test_no_false_positive_substring(self) -> None:
        """'test' should NOT match 'contest' or 'protest'."""
        entry = make_constraint(
            id="c-contest",
            description="verify contest results and protest handling",
        )
        assert self._score(entry, ["test"]) == 0.0

    def test_word_boundary_catches_prefix(self) -> None:
        """'auth' SHOULD match 'authentication' (starts at word boundary)."""
        entry = make_constraint(
            id="c-auth",
            description="use token-based authentication for endpoints",
        )
        assert self._score(entry, ["auth"]) > 0.0

    def test_word_boundary_rejects_midword(self) -> None:
        entry = make_constraint(id="c-react", description="overreaction to minor issues")
        assert self._score(entry, ["react"]) == 0.0

    def test_case_insensitive(self) -> None:
        entry = make_constraint(
            id="c-case",
            description="Use TYPE hints and ASYNC functions",
        )
        assert self._score(entry, ["type", "async"]) > 0.0

    def test_multi_word_keyword_matches_phrase(self) -> None:
        entry = make_constraint(
            id="c-phrase",
            description="add type hints to all function signatures",
        )
        assert self._score(entry, ["type hints"]) > 0.0

    def test_multi_word_keyword_no_false_positive(self) -> None:
        entry = make_constraint(
            id="c-split",
            description="the type of these hints matters",
        )
        assert self._score(entry, ["type hints"]) == 0.0

    def test_title_match_beats_rationale_match(self) -> None:
        """Field weighting: title (3.0) outweighs rationale (1.0)."""
        title_hit = make_decision(
            id="d-title",
            title="argon2 everywhere",
            rationale="nothing relevant",
        )
        rationale_hit = make_decision(
            id="d-rationale",
            title="boring title",
            rationale="we adopted argon2",
        )
        assert self._score(title_hit, ["argon2"]) == pytest.approx(
            3.0 * self._score(rationale_hit, ["argon2"])
        )

    def test_highest_field_weight_counted_once(self) -> None:
        """A keyword in several fields contributes its best weight once."""
        both = make_decision(
            id="d-both",
            title="argon2 here",
            rationale="argon2 there",
        )
        title_only = make_decision(
            id="d-one",
            title="argon2 here",
            rationale="nothing relevant",
        )
        assert self._score(both, ["argon2"]) == self._score(title_only, ["argon2"])

    def test_description_weight_between_title_and_rationale(self) -> None:
        """Constraint description carries weight 2.0."""
        desc_hit = make_constraint(
            id="c-desc",
            description="argon2 required for passwords",
        )
        corpus = [*_corpus(), desc_hit]
        kws = ["argon2"]
        idf = idf_weights(len(corpus), document_frequencies(corpus, kws))
        expected = FIELD_WEIGHT_DESCRIPTION * idf["argon2"] / len(kws)
        assert keyword_idf_score(desc_hit, kws, idf) == pytest.approx(expected)

    def test_field_weight_constants_ordering(self) -> None:
        assert FIELD_WEIGHT_TITLE > FIELD_WEIGHT_DESCRIPTION > FIELD_WEIGHT_RATIONALE
        assert (FIELD_WEIGHT_TITLE, FIELD_WEIGHT_DESCRIPTION, FIELD_WEIGHT_RATIONALE) == (
            3.0,
            2.0,
            1.0,
        )

    def test_query_length_normalization(self) -> None:
        """Doubling the query with a non-matching keyword halves the score."""
        entry = make_constraint(id="c-norm", description="argon2 for passwords")
        one_kw = self._score(entry, ["argon2"])
        two_kw = self._score(entry, ["argon2", "zzz-unmatched"])
        assert two_kw == pytest.approx(one_kw / 2)


class TestIdfOrderingProperties:
    @staticmethod
    def _id_from_line(line: str) -> str:
        """Extract the entry ID from a compact line's ``(#<id>...)`` marker."""
        tail = line.split("(#", 1)[1]
        return tail.split(",", 1)[0].split(")", 1)[0]

    def _pack_lines(self, constraints: list[Constraint], kws: list[str]) -> list[str]:
        result = build_pack(
            [],
            constraints,
            max_constraint_tokens=9999,
            max_decision_tokens=9999,
            keywords=kws,
        )
        return [ln for ln in result.text.splitlines() if ln.startswith("- ") and "(#" in ln]

    def _pack_ids(self, constraints: list[Constraint], kws: list[str]) -> list[str]:
        return [self._id_from_line(ln) for ln in self._pack_lines(constraints, kws)]

    def test_rare_keyword_beats_common_keyword_match(self) -> None:
        """The entry matching only the rarer keyword ranks first."""
        rare = make_constraint(id="c-rare", description="argon2 hashing for secrets")
        commons = [
            make_constraint(id=f"c-common-{i}", description=f"api contract {i}") for i in range(3)
        ]
        ids = self._pack_ids([*commons, rare], ["argon2", "api"])
        # df(argon2)=1 vs df(api)=3 over this corpus: rare match dominates.
        assert ids[0] == "c-rare"

    def test_deterministic_tie_break_recency_then_id(self) -> None:
        """Equal scores order by created_at desc, then id asc."""
        distractor = make_constraint(
            id="c-zzz",
            description="an unrelated filler topic",
        )
        a = make_constraint(id="c-a", description="argon2 rule", ts="2024-01-01T00:00:00Z")
        b = make_constraint(id="c-b", description="argon2 rule", ts="2025-01-01T00:00:00Z")
        a2 = make_constraint(id="c-a2", description="argon2 rule", ts="2024-01-01T00:00:00Z")
        ids = self._pack_ids([a2, a, b, distractor], ["argon2"])
        # The distractor keeps df(argon2) < N so matches score above zero,
        # but it is itself gated out of the rendered lines.
        assert ids == ["c-b", "c-a", "c-a2"]

    def test_all_keywords_ubiquitous_pack_stays_nonempty(self) -> None:
        """Regression: when EVERY query keyword appears in EVERY live entry,
        smoothed IDF keeps all scores positive, so the pack is non-empty and
        the header honestly reports matches instead of the old lie
        ("0 of N matched your keywords" over an allegedly-matching corpus).
        """
        constraints = [
            make_constraint(id=f"c-{i}", description=f"api rule number {i}") for i in range(3)
        ]
        result = build_pack(
            [],
            constraints,
            max_constraint_tokens=9999,
            max_decision_tokens=9999,
            keywords=["api"],
        )
        assert result.stats.matched_constraints == 3
        assert result.stats.shown_constraints >= min(3, len(constraints))
        assert "#c-0" in result.text
        assert "## Architectural Context" not in result.text
        assert "matched your keywords" not in result.text

    def test_gate_excludes_zero_score_entries(self) -> None:
        matching = make_constraint(id="c-hit", description="argon2 hashing")
        other = make_constraint(id="c-miss", description="completely different topic")
        result = build_pack(
            [],
            [matching, other],
            9999,
            9999,
            keywords=["argon2"],
        )
        assert result.stats.matched_constraints == 1
        assert "#c-miss" not in result.text


class TestFormatContextPackKeywordRanking:
    """Integration tests for the IDF-weighted keyword path (Spec 30)."""

    def test_keyword_relevant_constraints_surface(self) -> None:
        """Constraints matching task keywords rank higher than unrelated ones."""
        constraints = [
            make_constraint(id="c-auth", description="validate all auth tokens"),
            make_constraint(id="c-csrf", description="validate csrf tokens for forms"),
            make_constraint(id="c-style", description="use snake_case for variables"),
            make_constraint(id="c-log", description="emit structured json logs"),
            make_constraint(id="c-db", description="run migrations before startup"),
            make_constraint(id="c-net", description="set explicit http timeouts"),
        ]
        task_keywords = ["auth", "token"]
        output = _render_pack(
            [],
            constraints,
            max_constraint_tokens=CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
            max_decision_tokens=CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
            keywords=task_keywords,
        )
        assert output.index("c-auth") < output.index("c-csrf")
        assert "#c-style" not in output

    def test_distinct_constraint_not_crowded_out(self) -> None:
        """With BM25 IDF scoring, a distinct constraint outranks near-duplicates."""
        constraints = [
            make_constraint(
                id="c-hints-1",
                description="add type hints to all python function signatures",
            ),
            make_constraint(
                id="c-hints-2",
                description="add type hints to all python function signatures please",
            ),
            make_constraint(
                id="c-distinct",
                description="validate csrf tokens in middleware",
            ),
            make_constraint(id="c-log", description="emit structured json logs"),
            make_constraint(id="c-db", description="run migrations before startup"),
            make_constraint(id="c-net", description="set explicit http timeouts"),
        ]
        task_keywords = ["type", "hints", "function", "csrf", "token", "middleware"]
        output = _render_pack(
            [],
            constraints,
            keywords=task_keywords,
            max_constraint_tokens=500,
            max_decision_tokens=500,
        )
        # The distinct constraint matches three rarer keywords and outranks
        # the near-duplicate pair; the 500-token budget fits all three.
        assert output.index("c-distinct") < output.index("c-hints-1")

    def test_fallback_without_keywords_still_works(self) -> None:
        """When task_keywords is None, recency ranking is used."""
        old = make_constraint(
            id="c-old",
            description="old rule",
            ts="2023-01-01T00:00:00Z",
        )
        new = make_constraint(
            id="c-new",
            description="new rule",
            ts="2025-01-01T00:00:00Z",
        )
        output = _render_pack(
            [],
            [old, new],
            max_constraint_tokens=9999,
            max_decision_tokens=9999,
        )
        # Newer constraint should appear first (recency ranking)
        assert output.index("c-new") < output.index("c-old")

    def test_porter_stemming_and_stop_words_in_pack(self) -> None:
        """Natural question matches stemmed decision and normalizes header terms."""
        cache_decision = make_decision(
            id="d-cache",
            title="Cache responses in memory",
            rationale="Avoid repeated disk reads",
        )
        unrelated = make_decision(
            id="d-other",
            title="Use SQLite",
            rationale="Zero external server dependency",
        )
        result = build_pack(
            [cache_decision, unrelated],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["what did we decide on caching"],
        )
        assert result.all_stop_words is False
        assert result.normalized_terms == ["decide", "caching"]
        assert [d.id for d in result.decisions] == ["d-cache"]
        assert "## Architectural Context" not in result.text
        assert result.text.startswith("### Constraints (MUST follow)\n")
        assert (
            "- [2024-01-01] Cache responses in memory: Avoid repeated disk reads (#d-cache)"
            in result.text
        )

    def test_all_stop_words_returns_clean_empty_with_hint(self) -> None:
        """Stop-word-only queries return empty results with an actionable hint."""
        decisions = [make_decision(id="d-1", title="Use async", rationale="Better performance")]
        constraints = [make_constraint(id="c-1", description="All I/O must be async")]
        result = build_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["what", "is", "the", "of"],
        )
        assert result.all_stop_words is True
        assert result.normalized_terms == []
        assert result.constraints == []
        assert result.decisions == []
        assert result.stats.matched_constraints == 0
        assert result.stats.shown_constraints == 0
        assert result.stats.matched_decisions == 0
        assert result.stats.shown_decisions == 0
        assert (
            "_No searchable terms left after removing common stop words. "
            "Try specific topic keywords._"
        ) in result.text

    def test_relevance_cutoff_drops_weak_matches(self) -> None:
        """Entries scoring below the relative cutoff are excluded cleanly."""
        strong = make_decision(
            id="d-strong",
            title="Argon2 password hashing",
            rationale="Use argon2id for password storage and key derivation",
        )
        weak = make_decision(
            id="d-weak",
            title="Logging format",
            rationale="Ensure storage logs omit sensitive fields",
        )
        fillers = [
            make_decision(
                id=f"d-fill-{i}",
                title=f"Storage layout {i}",
                rationale=f"Store metadata in storage directory {i}",
            )
            for i in range(6)
        ]
        result = build_pack(
            [strong, weak, *fillers],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2", "storage"],
        )
        assert [d.id for d in result.decisions] == ["d-strong"]
        assert "#d-weak" not in result.text


class TestMissingPathSurvival:
    def test_old_entries_with_all_missing_paths_survive_keyword_pack_with_missing_marker(
        self,
    ) -> None:
        old_c = make_constraint(
            id="c-ghost",
            description="argon2 rule on a deleted file",
            ts="2020-01-01T00:00:00Z",
            paths=["deleted/ghost.py"],
        )
        old_d = make_decision(
            id="d-ghost",
            title="Use argon2",
            rationale="Password hashing choice",
            ts="2020-01-01T00:00:00Z",
            paths=["deleted/decision.py"],
        )
        result = build_pack(
            [old_d],
            [old_c],
            9999,
            9999,
            keywords=["argon2"],
            path_exists=lambda _p: False,
        )
        assert [c.id for c in result.constraints] == ["c-ghost"]
        assert [d.id for d in result.decisions] == ["d-ghost"]
        assert result.stats.matched_constraints == 1
        assert result.stats.matched_decisions == 1
        assert "bound: deleted/ghost.py (missing)" in result.text
        assert "affects: deleted/decision.py (missing)" in result.text

    def test_missing_path_entries_participate_in_keyword_matching_and_idf_corpus(self) -> None:
        live = make_constraint(
            id="c-live",
            description="argon2 hashing",
            ts="2020-01-01T00:00:00Z",
        )
        other = make_constraint(
            id="c-other",
            description="unrelated filler topic",
            ts="2020-01-01T00:00:00Z",
        )
        ghost = make_constraint(
            id="c-ghost",
            description="argon2 again",
            ts="2020-01-01T00:00:00Z",
            paths=["deleted/ghost.py"],
        )
        result = build_pack(
            [],
            [live, other, ghost],
            9999,
            9999,
            keywords=["argon2"],
            path_exists=lambda _p: False,
        )
        assert {c.id for c in result.constraints} == {"c-live", "c-ghost"}
        assert result.stats.matched_constraints == 2
        assert "bound: deleted/ghost.py (missing)" in result.text

    def test_pathless_entries_survive_unchanged(self) -> None:
        unbound_c = make_constraint(
            id="c-unbound",
            description="argon2 global constraint",
            ts="2020-01-01T00:00:00Z",
            paths=[],
        )
        unbound_d = make_decision(
            id="d-unbound",
            title="Argon2 globally",
            rationale="Applies everywhere",
            ts="2020-01-01T00:00:00Z",
            paths=[],
        )
        result = build_pack(
            [unbound_d],
            [unbound_c],
            9999,
            9999,
            keywords=["argon2"],
            path_exists=lambda _p: False,
        )
        assert [c.id for c in result.constraints] == ["c-unbound"]
        assert [d.id for d in result.decisions] == ["d-unbound"]
        assert "- argon2 global constraint (#c-unbound)" in result.text
        assert "- [2020-01-01] Argon2 globally: Applies everywhere (#d-unbound)" in result.text
        assert "(missing)" not in result.text

    def test_mixed_existing_and_missing_paths_annotate_only_missing(self) -> None:
        mixed_c = make_constraint(
            id="c-mixed",
            description="argon2 constraint",
            ts="2020-01-01T00:00:00Z",
            paths=["src/live.py", "src/old.py"],
        )
        mixed_d = make_decision(
            id="d-mixed",
            title="Use argon2",
            rationale="Hash passwords",
            ts="2020-01-01T00:00:00Z",
            paths=["src/live.py", "src/gone.py"],
        )
        result = build_pack(
            [mixed_d],
            [mixed_c],
            9999,
            9999,
            keywords=["argon2"],
            path_exists=lambda p: p == "src/live.py",
        )
        assert "bound: src/live.py, src/old.py (missing)" in result.text
        assert "affects: src/live.py, src/gone.py (missing)" in result.text

    def test_all_existing_paths_render_without_missing_marker(self) -> None:
        live_c = make_constraint(
            id="c-live",
            description="argon2 constraint",
            ts="2020-01-01T00:00:00Z",
            paths=["src/live.py"],
        )
        result = build_pack(
            [],
            [live_c],
            9999,
            9999,
            keywords=["argon2"],
            path_exists=lambda _p: True,
        )
        assert "bound: src/live.py)" in result.text
        assert "(missing)" not in result.text

    def test_old_entries_with_all_missing_paths_survive_recency_fallback(self) -> None:
        old_c = make_constraint(
            id="c-old",
            description="Keep old rule",
            ts="2020-01-01T00:00:00Z",
            paths=["deleted/rule.py"],
        )
        old_d = make_decision(
            id="d-old",
            title="Old decision",
            rationale="Historical context",
            ts="2020-01-01T00:00:00Z",
            paths=["deleted/decision.py"],
        )
        result = build_pack(
            [old_d],
            [old_c],
            9999,
            9999,
            keywords=None,
            path_exists=lambda _p: False,
        )
        assert [c.id for c in result.constraints] == ["c-old"]
        assert [d.id for d in result.decisions] == ["d-old"]
        assert "bound: deleted/rule.py (missing)" in result.text
        assert "affects: deleted/decision.py (missing)" in result.text


class TestBaseDirPathResolution:
    """Repo-relative bound paths resolve against base_dir, not CWD."""

    def test_relative_paths_resolve_against_base_dir_not_cwd(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo = tmp_path / "repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "foo.py").write_text("x = 1", encoding="utf-8")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        entry = make_constraint(
            id="c-bound",
            description="Bound path rule",
            ts="2020-01-01T00:00:00Z",
            paths=["src/foo.py", "src/missing.py"],
        )
        result = build_context_pack(
            [],
            [entry],
            9999,
            9999,
            keywords=["bound"],
            base_dir=repo,
        )
        assert "bound: src/foo.py, src/missing.py (missing)" in result.text

    def test_absolute_bound_paths_bypass_base_dir(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        absolute_file = tmp_path / "abs.py"
        absolute_file.write_text("x = 1", encoding="utf-8")
        missing_abs = tmp_path / "missing_abs.py"
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        present_entry = make_constraint(
            id="c-abs-present",
            description="Absolute present path rule",
            ts="2020-01-01T00:00:00Z",
            paths=[str(absolute_file)],
        )
        missing_entry = make_constraint(
            id="c-abs-missing",
            description="Absolute missing path rule",
            ts="2020-01-01T00:00:00Z",
            paths=[str(missing_abs)],
        )
        result = build_context_pack(
            [],
            [present_entry, missing_entry],
            9999,
            9999,
            keywords=["absolute"],
            base_dir=tmp_path / "no-such-repo",
        )
        lines = {
            line.split(" (#")[1].split(",")[0]: line
            for line in result.text.splitlines()
            if line.startswith("- ")
        }
        assert "(missing)" not in lines["c-abs-present"]
        assert lines["c-abs-missing"].endswith("(missing))")

    def test_explicit_path_exists_overrides_base_dir(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "foo.py").write_text("x = 1", encoding="utf-8")
        entry = make_constraint(
            id="c-override",
            description="Override predicate rule",
            ts="2020-01-01T00:00:00Z",
            paths=["src/foo.py"],
        )
        result = build_context_pack(
            [],
            [entry],
            9999,
            9999,
            keywords=["override"],
            path_exists=lambda _p: False,
            base_dir=repo,
        )
        assert "bound: src/foo.py (missing)" in result.text

    @pytest.mark.parametrize("keywords", [None, ["anchor"]])
    def test_omitting_path_exists_and_base_dir_skips_probing_without_raising(
        self,
        keywords: list[str] | None,
    ) -> None:
        entry = make_constraint(
            id="c-no-anchor",
            description="Anchor omitted rule",
            ts="2020-01-01T00:00:00Z",
            paths=["never/checked.py"],
        )
        result = build_context_pack(
            [],
            [entry],
            9999,
            9999,
            keywords=keywords,
        )
        assert [c.id for c in result.constraints] == ["c-no-anchor"]
        assert "bound: never/checked.py)" in result.text
        assert "(missing)" not in result.text


class TestDefaultBudgets:
    def test_defaults_match_probe_evidence(self) -> None:
        """The chosen split must sum near the evidence-chosen 1000 total.

        Revised post-merge: at 200/200 every realistic dogfood query
        clamped at the 3-item floor while dozens-hundreds matched. The
        500/500 split (~1000 total) roughly doubles shown items for
        ~+40% tokens with sub-1-item junk cost (see Spec 30 Evidence).
        """
        total = (
            CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS + CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS
        )
        assert total == 1000

    def test_default_split_totals_1000(self) -> None:
        assert CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS == 500
        assert CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS == 500
        assert (
            CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS + CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS
            == 1000
        )

    def test_split_pack_budget_removed(self) -> None:
        assert not hasattr(mementic.context, "split_pack_budget")
        assert not hasattr(mementic.context.builder, "split_pack_budget")
        assert DEFAULT_EVOLUTION_MAX_TOKENS == 1500


class TestPackSurface:
    def _keyword_pack(self, budget: int) -> ContextPackResult:
        # The distractor keeps df("argon2") below N so matched items score
        # above zero; it is itself gated out of the rendered lines.
        constraints = [
            make_constraint(
                id=f"c-{i}",
                description="argon2 rule with a reasonably long description line",
            )
            for i in range(5)
        ]
        constraints.append(make_constraint(id="c-other", description="unrelated filler topic"))
        return build_pack(
            [],
            constraints,
            max_constraint_tokens=budget,
            max_decision_tokens=9999,
            keywords=["argon2"],
        )

    def test_stats_show_shown_of_matched(self) -> None:
        result = self._keyword_pack(budget=9999)
        assert "## Architectural Context" not in result.text
        assert result.stats.shown_constraints == 5
        assert result.stats.matched_constraints == 5

    def test_stats_reflect_truncation(self) -> None:
        result = self._keyword_pack(budget=40)
        # Each constraint line is 15 tokens; budget=40 fits 2 without a forced floor.
        assert "## Architectural Context" not in result.text
        assert result.stats.shown_constraints == 2
        assert result.stats.matched_constraints == 5

    def test_truncation_marker_when_items_cut(self) -> None:
        result = self._keyword_pack(budget=40)
        text = str(result.text)
        assert "+3 more below threshold - refine keywords" in text.splitlines()
        assert "--max-tokens" not in text

    def test_no_marker_when_everything_shown(self) -> None:
        result = self._keyword_pack(budget=9999)
        text = str(result.text)
        assert "below threshold" not in text

    def test_zero_match_section_note_is_honest(self) -> None:
        constraints = [
            make_constraint(id="c-x", description="unrelated topic"),
        ]
        result = build_pack(
            [],
            constraints,
            9999,
            9999,
            keywords=["argon2"],
        )
        assert "_0 of 1 constraints matched your keywords._" in result.text

    def test_empty_input_renders_none(self) -> None:
        result = build_pack([], [], 9999, 9999, keywords=["argon2"])
        assert "_None_" in result.text

    def test_every_rendered_line_carries_inline_id(self) -> None:
        """Chainability contract: item lines always contain ``(#<id>``."""
        decisions = [
            make_decision(id=f"d-{i}", rationale=f"argon2 rationale {i}") for i in range(4)
        ]
        constraints = [
            make_constraint(id=f"c-{i}", description=f"argon2 rule {i}") for i in range(4)
        ]
        distractor_c = make_constraint(id="c-other", description="filler topic")
        distractor_d = make_decision(id="d-other", rationale="filler topic")
        result = build_pack(
            [*decisions, distractor_d],
            [*constraints, distractor_c],
            9999,
            9999,
            keywords=["argon2"],
        )
        item_lines = [ln for ln in result.text.splitlines() if ln.startswith("- ")]
        assert len(item_lines) == 8
        for line in item_lines:
            assert "(#" in line

    def test_stats_counts_are_consistent(self) -> None:
        result = self._keyword_pack(budget=40)
        stats = result.stats
        assert stats.shown_constraints == 2
        assert stats.matched_constraints == 5
        assert stats.shown_decisions == 0
        assert stats.matched_decisions == 0


class TestTruncateFloorAndBackfill:
    """Budget is enforced strictly with backfill and no forced per-section floor."""

    def _pack(
        self,
        constraints: list[Constraint],
        budget: int,
    ) -> ContextPackResult:
        distractor = make_constraint(
            id="c-other",
            description="unrelated filler topic",
        )
        return build_pack(
            [],
            [*constraints, distractor],
            budget,
            9999,
            keywords=["argon2"],
        )

    @staticmethod
    def _tok(entry: Constraint) -> int:
        return estimate_tokens(_compact_constraint_line(entry))

    def test_no_forced_floor_when_budget_too_small(self) -> None:
        """Tiny budget does not force 3 entries and emits +<N> more below threshold."""
        constraints = [
            make_constraint(
                id=f"c-{i}",
                description="argon2 rule " + "with a very long description " * 8,
            )
            for i in range(6)
        ]
        result = self._pack(constraints, budget=10)
        assert result.stats.matched_constraints == 6
        assert result.stats.shown_constraints == 0
        assert result.constraints == []
        assert "+6 more below threshold" in str(result.text)

    def test_single_overbudget_item_is_omitted_without_floor(self) -> None:
        """A single item exceeding the budget is not forced into the pack."""
        huge = make_constraint(id="c-huge", description="argon2 " + "x" * 400)
        result = self._pack([huge], budget=1)
        assert result.constraints == []
        assert result.stats.matched_constraints == 1
        assert result.stats.shown_constraints == 0
        assert "## Architectural Context" not in str(result.text)
        assert "+1 more below threshold" in str(result.text)

    def test_backfill_continues_past_overlong_ranked_line(self) -> None:
        """An over-budget line is skipped, not a break: shorter lower-ranked
        lines behind it are still admitted, preserving score-desc order."""
        ts = {
            "c-r1": "2025-01-05T00:00:00Z",
            "c-r2": "2025-01-04T00:00:00Z",
            "c-r3": "2025-01-03T00:00:00Z",
            "c-r4": "2025-01-02T00:00:00Z",
            "c-r5": "2025-01-01T00:00:00Z",
        }
        constraints = [
            make_constraint(
                id="c-r1",
                description="argon2 short rule one",
                ts=ts["c-r1"],
            ),
            make_constraint(
                id="c-r2",
                description="argon2 short rule two",
                ts=ts["c-r2"],
            ),
            make_constraint(
                id="c-r3",
                description="argon2 short rule three",
                ts=ts["c-r3"],
            ),
            make_constraint(
                id="c-r4",
                description="argon2 " + "long " * 200,
                ts=ts["c-r4"],
            ),
            make_constraint(
                id="c-r5",
                description="argon2 short rule five",
                ts=ts["c-r5"],
            ),
        ]
        # Equal scores: deterministic order is created_at desc then id asc,
        # i.e. r1..r5. Budget fits r1+r2+r3+r5 exactly; the huge r4 alone
        # exceeds whatever remains after the first three.
        budget = sum(self._tok(c) for c in constraints if c.id != "c-r4")
        result = self._pack(constraints, budget)
        ids = [c.id for c in result.constraints]
        assert ids == ["c-r1", "c-r2", "c-r3", "c-r5"]
        stats = result.stats
        assert stats.shown_constraints == 4
        # Truncation marker K must equal matched - shown (Spec 30 review d).
        assert "+1 more below threshold" in str(result.text)


class TestMissingPathAnnotation:
    @pytest.mark.parametrize(
        ("paths", "max_chars"),
        [
            ([], 80),
            (["src/a.py", "src/b.py"], 80),
            (["src/very/deep/module/path_one.py", "src/very/deep/module/path_two.py"], 40),
            (["src/" + "a" * 100 + ".py"], 30),
        ],
    )
    def test_format_bound_paths_none_predicate_matches_truncate_entity_list(
        self,
        paths: list[str],
        max_chars: int,
    ) -> None:
        assert _format_bound_paths(
            paths,
            path_exists=None,
            max_chars=max_chars,
        ) == truncate_entity_list(paths, max_chars=max_chars)

    def test_format_bound_paths_annotates_only_missing_paths(self) -> None:
        result = _format_bound_paths(
            ["src/api.py", "src/old.py"],
            path_exists=lambda p: p == "src/api.py",
        )
        assert result == "src/api.py, src/old.py (missing)"

    def test_format_bound_paths_all_existing_renders_unchanged(self) -> None:
        result = _format_bound_paths(
            ["src/api.py", "src/auth.py"],
            path_exists=lambda _p: True,
        )
        assert result == "src/api.py, src/auth.py"

    def test_format_bound_paths_truncated_slice_probes_only_displayed_paths(self) -> None:
        probed: list[str] = []

        def probe(path: str) -> bool:
            probed.append(path)
            return path == "src/api.py"

        paths = [
            "src/api.py",
            "src/old.py",
            "src/hidden_never_probed_because_truncated.py",
        ]
        result = _format_bound_paths(paths, path_exists=probe, max_chars=30)
        assert probed == ["src/api.py", "src/old.py"]
        assert result == "src/api.py, src/old.py (missing)..."

    @pytest.mark.parametrize(
        ("exists", "expected_suffix"),
        [
            (False, "... (missing)"),
            (True, "..."),
        ],
    )
    def test_format_bound_paths_single_overlong_missing_path(
        self,
        exists: bool,
        expected_suffix: str,
    ) -> None:
        probed: list[str] = []
        long_path = "src/" + "a" * 100 + ".py"

        def probe(path: str) -> bool:
            probed.append(path)
            return exists

        result = _format_bound_paths([long_path], path_exists=probe, max_chars=20)
        assert probed == [long_path]
        assert result == f"{long_path[:20]}{expected_suffix}"

    def test_compact_constraint_line_marks_missing_bound_paths(self) -> None:
        c_obj = make_constraint(
            id="c-1",
            description="Validate tokens",
            paths=["src/api.py", "src/old.py"],
        )
        line = _compact_constraint_line(c_obj, path_exists=lambda p: p == "src/api.py")
        assert line == "- Validate tokens (#c-1, bound: src/api.py, src/old.py (missing))"

    def test_compact_constraint_line_pathless_unchanged(self) -> None:
        c_obj = make_constraint(id="c-1", description="Validate tokens", paths=[])
        assert _compact_constraint_line(c_obj, path_exists=lambda _p: False) == (
            "- Validate tokens (#c-1)"
        )

    def test_compact_decision_line_marks_missing_affected_paths(self) -> None:
        d_obj = make_decision(
            id="d-1",
            title="Use JWT",
            rationale="Stateless auth",
            paths=["src/auth.py"],
        )
        line = _compact_decision_line(d_obj, path_exists=lambda _p: False)
        assert line == (
            "- [2024-01-01] Use JWT: Stateless auth (#d-1, affects: src/auth.py (missing))"
        )

    def test_compact_decision_line_pathless_unchanged(self) -> None:
        d_obj = make_decision(id="d-1", title="Use JWT", rationale="Stateless auth", paths=[])
        assert _compact_decision_line(d_obj, path_exists=lambda _p: False) == (
            "- [2024-01-01] Use JWT: Stateless auth (#d-1)"
        )

    def test_build_context_pack_selected_only_probing_and_entity_exists_cache(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "keep.py").write_text("ok = True", encoding="utf-8")
        project_paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

        entity_path_calls: list[str] = []
        original_entity_path = ProjectPaths.entity_path

        def tracked_entity_path(self_paths: ProjectPaths, stored: str) -> Path:
            entity_path_calls.append(stored)
            return original_entity_path(self_paths, stored)

        monkeypatch.setattr(ProjectPaths, "entity_path", tracked_entity_path)

        probed_via_predicate: list[str] = []

        def tracked_exists(stored: str) -> bool:
            probed_via_predicate.append(stored)
            return project_paths.entity_exists(stored)

        selected_c = make_constraint(
            id="c-selected",
            description="Selected rule",
            ts="2025-02-01T00:00:00Z",
            paths=[
                "src/keep.py",
                "src/gone.py",
                "src/" + "truncated_hidden_" * 5 + ".py",
            ],
        )
        omitted_c = make_constraint(
            id="c-omitted",
            description="Omitted older rule",
            ts="2024-01-01T00:00:00Z",
            paths=["src/omitted_never_probed.py"],
        )
        selected_d = make_decision(
            id="d-selected",
            title="Keep shared",
            rationale="Shares missing path",
            ts="2025-02-01T00:00:00Z",
            paths=["src/gone.py"],
        )

        budget_c = estimate_tokens(_compact_constraint_line(selected_c)) + 2
        result = build_context_pack(
            [selected_d],
            [omitted_c, selected_c],
            max_constraint_tokens=budget_c,
            max_decision_tokens=500,
            keywords=None,
            path_exists=tracked_exists,
        )

        assert [item.id for item in result.constraints] == ["c-selected"]
        assert "src/omitted_never_probed.py" not in probed_via_predicate
        assert all("truncated_hidden_" not in path for path in probed_via_predicate)
        assert probed_via_predicate.count("src/gone.py") == 2
        assert entity_path_calls.count("src/gone.py") == 1
        assert "bound: src/keep.py, src/gone.py (missing)..." in result.text
        assert "affects: src/gone.py (missing)" in result.text

    def test_build_context_pack_recency_fallback_annotates_missing_paths(self) -> None:
        constraints = [
            make_constraint(
                id="c-mixed",
                description="Keep API",
                paths=["live.py", "stale.py"],
            ),
            make_constraint(id="c-pathless", description="Pure rule", paths=[]),
        ]
        decisions = [
            make_decision(
                id="d-missing",
                title="Old design",
                rationale="Moved module",
                paths=["old.py"],
            ),
        ]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=None,
            path_exists=lambda p: p == "live.py",
        )
        assert "- Keep API (#c-mixed, bound: live.py, stale.py (missing))" in result.text
        assert "- Pure rule (#c-pathless)" in result.text
        assert (
            "- [2024-01-01] Old design: Moved module (#d-missing, affects: old.py (missing))"
            in result.text
        )

    def test_build_context_pack_keyword_mode_annotates_missing_paths(self) -> None:
        mixed = make_constraint(
            id="c-mixed",
            description="argon2 auth rule",
            paths=["src/live.py", "src/old.py"],
        )
        distractor = make_constraint(id="c-other", description="unrelated topic")
        result = build_context_pack(
            [],
            [mixed, distractor],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda p: p == "src/live.py",
        )
        assert "- argon2 auth rule (#c-mixed, bound: src/live.py, src/old.py (missing))" in (
            result.text
        )

    def test_build_context_pack_base_dir_annotates_missing_paths(self, tmp_path: Path) -> None:
        (tmp_path / "present.py").write_text("ok = True", encoding="utf-8")
        c_obj = make_constraint(
            id="c-bd",
            description="Rule with base dir",
            paths=["present.py", "absent.py"],
        )
        result = build_context_pack(
            [],
            [c_obj],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=None,
            base_dir=tmp_path,
        )
        assert "bound: present.py, absent.py (missing)" in result.text

    def test_build_context_pack_skips_annotation_when_no_liveness_anchor(self) -> None:
        c_obj = make_constraint(
            id="c-no-anchor",
            description="Rule without anchor",
            paths=["never/checked/without/anchor.py"],
        )
        result = build_context_pack(
            [],
            [c_obj],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=None,
        )
        assert "bound: never/checked/without/anchor.py)" in result.text
        assert "(missing)" not in result.text


class TestMissingPathDownRanking:
    def test_decision_graduated_liveness_order(self) -> None:
        shared_title = "Argon2 session policy"
        shared_rationale = "Use argon2 for session token hashing"
        decisions = [
            make_decision(
                id="d-all-missing",
                title=shared_title,
                rationale=shared_rationale,
                ts="2025-05-01T00:00:00Z",
                paths=["dead1.py", "dead2.py"],
            ),
            make_decision(
                id="d-one-third",
                title=shared_title,
                rationale=shared_rationale,
                ts="2025-04-01T00:00:00Z",
                paths=["live1.py", "dead1.py", "dead2.py"],
            ),
            make_decision(
                id="d-two-thirds",
                title=shared_title,
                rationale=shared_rationale,
                ts="2025-03-01T00:00:00Z",
                paths=["live1.py", "live2.py", "dead1.py"],
            ),
            make_decision(
                id="d-all-present",
                title=shared_title,
                rationale=shared_rationale,
                ts="2025-02-01T00:00:00Z",
                paths=["live1.py", "live2.py"],
            ),
            make_decision(
                id="d-pathless",
                title=shared_title,
                rationale=shared_rationale,
                ts="2025-01-01T00:00:00Z",
                paths=[],
            ),
        ]
        live = {"live1.py", "live2.py"}
        result = build_context_pack(
            decisions,
            [],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda p: p in live,
        )
        assert [item.id for item in result.decisions] == [
            "d-all-present",
            "d-pathless",
            "d-two-thirds",
            "d-one-third",
            "d-all-missing",
        ]

    def test_constraint_partial_missing_not_penalized_all_missing_downranked(self) -> None:
        shared_desc = "Enforce argon2 hashing everywhere"
        constraints = [
            make_constraint(
                id="c-all-missing",
                description=shared_desc,
                ts="2025-04-01T00:00:00Z",
                paths=["dead1.py", "dead2.py"],
            ),
            make_constraint(
                id="c-partial",
                description=shared_desc,
                ts="2025-03-01T00:00:00Z",
                paths=["live.py", "dead1.py"],
            ),
            make_constraint(
                id="c-all-present",
                description=shared_desc,
                ts="2025-02-01T00:00:00Z",
                paths=["live.py"],
            ),
            make_constraint(
                id="c-pathless",
                description=shared_desc,
                ts="2025-01-01T00:00:00Z",
                paths=[],
            ),
        ]
        result = build_context_pack(
            [],
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda p: p == "live.py",
        )
        assert [item.id for item in result.constraints] == [
            "c-partial",
            "c-all-present",
            "c-pathless",
            "c-all-missing",
        ]

    def test_all_missing_entries_retained_with_annotations(self) -> None:
        decision = make_decision(
            id="d-only-missing",
            title="Argon2 cache",
            rationale="Legacy module",
            paths=["gone_d.py"],
        )
        constraint = make_constraint(
            id="c-only-missing",
            description="Require argon2 salt",
            paths=["gone_c.py"],
        )
        result = build_context_pack(
            [decision],
            [constraint],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda _p: False,
        )
        assert [item.id for item in result.constraints] == ["c-only-missing"]
        assert [item.id for item in result.decisions] == ["d-only-missing"]
        assert "bound: gone_c.py (missing)" in result.text
        assert "affects: gone_d.py (missing)" in result.text

    def test_no_liveness_anchor_preserves_bm25_order(self) -> None:
        decisions = [
            make_decision(
                id="d-missing",
                title="Argon2 key",
                rationale="Hash keys",
                ts="2025-03-01T00:00:00Z",
                paths=["dead.py"],
            ),
            make_decision(
                id="d-live",
                title="Argon2 key",
                rationale="Hash keys",
                ts="2025-01-01T00:00:00Z",
                paths=["live.py"],
            ),
        ]
        constraints = [
            make_constraint(
                id="c-missing",
                description="Use argon2",
                ts="2025-03-01T00:00:00Z",
                paths=["dead.py"],
            ),
            make_constraint(
                id="c-live",
                description="Use argon2",
                ts="2025-01-01T00:00:00Z",
                paths=["live.py"],
            ),
        ]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
        )
        assert [item.id for item in result.decisions] == ["d-missing", "d-live"]
        assert [item.id for item in result.constraints] == ["c-missing", "c-live"]
        assert "(missing)" not in result.text

    def test_nine_decimal_rounding_preserves_recency_and_id_tiebreak(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        d_a = make_decision(
            id="d-a",
            title="Argon2 tie",
            rationale="Older all-missing",
            ts="2024-01-01T00:00:00Z",
            paths=["dead.py"],
        )
        d_b = make_decision(
            id="d-b",
            title="Argon2 tie",
            rationale="Newer live b",
            ts="2025-01-01T00:00:00Z",
            paths=["live.py"],
        )
        d_c = make_decision(
            id="d-c",
            title="Argon2 tie",
            rationale="Newer live c",
            ts="2025-01-01T00:00:00Z",
            paths=["live.py"],
        )
        fake_search = SearchResult(
            constraints=[],
            decisions=[
                DecisionMatch(entry=d_a, score=2.0000000008),
                DecisionMatch(entry=d_c, score=1.0000000002),
                DecisionMatch(entry=d_b, score=1.0000000001),
            ],
            normalized_terms=["argon2"],
            all_stop_words=False,
        )
        monkeypatch.setattr(
            mementic.context.builder, "search_entries", lambda *_a, **_kw: fake_search
        )

        result = build_context_pack(
            [d_a, d_b, d_c],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda p: p == "live.py",
        )
        assert [item.id for item in result.decisions] == ["d-b", "d-c", "d-a"]

    def test_recency_fallback_does_not_downrank_missing_paths(self) -> None:
        decisions = [
            make_decision(
                id="d-missing",
                title="Old missing",
                rationale="Gone",
                ts="2025-03-01T00:00:00Z",
                paths=["dead.py"],
            ),
            make_decision(
                id="d-live",
                title="Older live",
                rationale="Present",
                ts="2025-01-01T00:00:00Z",
                paths=["live.py"],
            ),
        ]
        constraints = [
            make_constraint(
                id="c-missing",
                description="Missing rule",
                ts="2025-03-01T00:00:00Z",
                paths=["dead.py"],
            ),
            make_constraint(
                id="c-live",
                description="Live rule",
                ts="2025-01-01T00:00:00Z",
                paths=["live.py"],
            ),
        ]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=None,
            path_exists=lambda p: p == "live.py",
        )
        assert [item.id for item in result.decisions] == ["d-missing", "d-live"]
        assert [item.id for item in result.constraints] == ["c-missing", "c-live"]
        assert "affects: dead.py (missing)" in result.text
        assert "bound: dead.py (missing)" in result.text

    def test_keyword_probing_inspects_all_candidate_paths_only_and_uses_cache(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "hidden_live.py").write_text("ok = True", encoding="utf-8")
        project_paths = ProjectPaths(base_dir=tmp_path, store_root=tmp_path)

        entity_path_calls: list[str] = []
        original_entity_path = ProjectPaths.entity_path

        def tracked_entity_path(self_paths: ProjectPaths, stored: str) -> Path:
            entity_path_calls.append(stored)
            return original_entity_path(self_paths, stored)

        monkeypatch.setattr(ProjectPaths, "entity_path", tracked_entity_path)

        probed_via_predicate: list[str] = []

        def tracked_exists(stored: str) -> bool:
            probed_via_predicate.append(stored)
            return project_paths.entity_exists(stored)

        long_missing = "src/" + "truncated_padding_" * 5 + ".py"
        c_candidate = make_constraint(
            id="c-candidate",
            description="argon2 rule",
            ts="2024-01-01T00:00:00Z",
            paths=["src/gone_shared.py", long_missing, "src/hidden_live.py"],
        )
        c_all_missing = make_constraint(
            id="c-all-missing",
            description="argon2 rule",
            ts="2025-01-01T00:00:00Z",
            paths=["src/gone_only.py"],
        )
        c_unmatched = make_constraint(
            id="c-unmatched",
            description="unrelated topic",
            ts="2025-02-01T00:00:00Z",
            paths=["src/unmatched_never_probed.py"],
        )
        d_candidate = make_decision(
            id="d-candidate",
            title="argon2 design",
            rationale="Hash tokens",
            ts="2024-01-01T00:00:00Z",
            paths=["src/gone_shared.py", long_missing, "src/hidden_live.py"],
        )
        d_all_missing = make_decision(
            id="d-all-missing",
            title="argon2 design",
            rationale="Hash tokens",
            ts="2025-01-01T00:00:00Z",
            paths=["src/gone_only.py"],
        )
        d_unmatched = make_decision(
            id="d-unmatched",
            title="unrelated design",
            rationale="Other topic",
            ts="2025-02-01T00:00:00Z",
            paths=["src/unmatched_never_probed.py"],
        )

        result = build_context_pack(
            [d_unmatched, d_all_missing, d_candidate],
            [c_unmatched, c_all_missing, c_candidate],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=tracked_exists,
        )

        assert [item.id for item in result.constraints] == ["c-candidate", "c-all-missing"]
        assert [item.id for item in result.decisions] == ["d-candidate", "d-all-missing"]
        assert "src/unmatched_never_probed.py" not in probed_via_predicate
        assert "src/hidden_live.py" in probed_via_predicate
        assert probed_via_predicate.count("src/gone_shared.py") >= 3
        assert entity_path_calls.count("src/gone_shared.py") == 1
        assert entity_path_calls.count("src/hidden_live.py") == 1

    @pytest.mark.parametrize(
        ("entry_kind", "missing_raw_score", "expected_first"),
        [
            ("decision", 1.98, "live"),
            ("decision", 2.02, "missing"),
            ("constraint", 1.98, "live"),
            ("constraint", 2.02, "missing"),
        ],
    )
    def test_all_missing_rank_floor_bracket(
        self,
        monkeypatch: pytest.MonkeyPatch,
        entry_kind: str,
        missing_raw_score: float,
        expected_first: str,
    ) -> None:
        if entry_kind == "decision":
            d_live = make_decision(id="live", title="Argon2", rationale="Live", paths=["live.py"])
            d_missing = make_decision(
                id="missing", title="Argon2", rationale="Dead", paths=["dead.py"]
            )
            fake_search = SearchResult(
                constraints=[],
                decisions=[
                    DecisionMatch(entry=d_missing, score=missing_raw_score),
                    DecisionMatch(entry=d_live, score=1.0),
                ],
                normalized_terms=["argon2"],
                all_stop_words=False,
            )
            decisions, constraints = [d_live, d_missing], []
        else:
            c_live = make_constraint(id="live", description="Argon2 rule", paths=["live.py"])
            c_missing = make_constraint(id="missing", description="Argon2 rule", paths=["dead.py"])
            fake_search = SearchResult(
                constraints=[
                    ConstraintMatch(entry=c_missing, score=missing_raw_score),
                    ConstraintMatch(entry=c_live, score=1.0),
                ],
                decisions=[],
                normalized_terms=["argon2"],
                all_stop_words=False,
            )
            decisions, constraints = [], [c_live, c_missing]

        monkeypatch.setattr(
            mementic.context.builder, "search_entries", lambda *_a, **_kw: fake_search
        )
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda p: p == "live.py",
        )
        ranked = result.decisions if entry_kind == "decision" else result.constraints
        assert ranked[0].id == expected_first

    @pytest.mark.parametrize(
        ("live_score", "expected_first"),
        [
            (0.74, "d-half"),
            (0.76, "d-live"),
        ],
    )
    def test_decision_half_missing_linear_factor_bracket(
        self,
        monkeypatch: pytest.MonkeyPatch,
        live_score: float,
        expected_first: str,
    ) -> None:
        d_half = make_decision(
            id="d-half",
            title="Argon2",
            rationale="Half missing",
            paths=["live.py", "dead.py"],
        )
        d_live = make_decision(
            id="d-live",
            title="Argon2",
            rationale="All live",
            paths=["live.py"],
        )
        fake_search = SearchResult(
            constraints=[],
            decisions=[
                DecisionMatch(entry=d_half, score=1.0),
                DecisionMatch(entry=d_live, score=live_score),
            ],
            normalized_terms=["argon2"],
            all_stop_words=False,
        )
        monkeypatch.setattr(
            mementic.context.builder, "search_entries", lambda *_a, **_kw: fake_search
        )
        result = build_context_pack(
            [d_half, d_live],
            [],
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            path_exists=lambda p: p == "live.py",
        )
        assert result.decisions[0].id == expected_first

    def test_keyword_mode_with_base_dir_downranks_missing_entries(self, tmp_path: Path) -> None:
        (tmp_path / "live.py").write_text("ok = True", encoding="utf-8")
        decisions = [
            make_decision(
                id="d-missing",
                title="Argon2 auth",
                rationale="Token hashing",
                ts="2025-03-01T00:00:00Z",
                paths=["dead.py"],
            ),
            make_decision(
                id="d-live",
                title="Argon2 auth",
                rationale="Token hashing",
                ts="2025-01-01T00:00:00Z",
                paths=["live.py"],
            ),
        ]
        constraints = [
            make_constraint(
                id="c-missing",
                description="Enforce argon2 hashing",
                ts="2025-03-01T00:00:00Z",
                paths=["dead.py"],
            ),
            make_constraint(
                id="c-live",
                description="Enforce argon2 hashing",
                ts="2025-01-01T00:00:00Z",
                paths=["live.py"],
            ),
        ]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
            base_dir=tmp_path,
        )
        assert [item.id for item in result.decisions] == ["d-live", "d-missing"]
        assert [item.id for item in result.constraints] == ["c-live", "c-missing"]
        assert "affects: dead.py (missing)" in result.text
        assert "bound: dead.py (missing)" in result.text

    def test_tight_token_budget_keeps_live_entry_over_downranked_missing(self) -> None:
        d_dead = make_decision(
            id="d-dead",
            title="Argon2 auth",
            rationale="Token hashing",
            ts="2025-03-01T00:00:00Z",
            paths=["dead.py"],
        )
        d_live = make_decision(
            id="d-live",
            title="Argon2 auth",
            rationale="Token hashing",
            ts="2025-01-01T00:00:00Z",
            paths=["live.py"],
        )
        c_dead = make_constraint(
            id="c-dead",
            description="Enforce argon2 hashing",
            ts="2025-03-01T00:00:00Z",
            paths=["dead.py"],
        )
        c_live = make_constraint(
            id="c-live",
            description="Enforce argon2 hashing",
            ts="2025-01-01T00:00:00Z",
            paths=["live.py"],
        )
        c_live_tokens = estimate_tokens(_compact_constraint_line(c_live))
        c_dead_tokens = estimate_tokens(_compact_constraint_line(c_dead))
        d_live_tokens = estimate_tokens(_compact_decision_line(d_live))
        d_dead_tokens = estimate_tokens(_compact_decision_line(d_dead))
        budget_c = max(c_live_tokens, c_dead_tokens)
        budget_d = max(d_live_tokens, d_dead_tokens)
        assert budget_c < c_live_tokens + c_dead_tokens
        assert budget_d < d_live_tokens + d_dead_tokens

        without_liveness = build_context_pack(
            [d_dead, d_live],
            [c_dead, c_live],
            max_constraint_tokens=budget_c,
            max_decision_tokens=budget_d,
            keywords=["argon2"],
        )
        assert [item.id for item in without_liveness.constraints] == ["c-dead"]
        assert [item.id for item in without_liveness.decisions] == ["d-dead"]

        result = build_context_pack(
            [d_dead, d_live],
            [c_dead, c_live],
            max_constraint_tokens=budget_c,
            max_decision_tokens=budget_d,
            keywords=["argon2"],
            path_exists=lambda p: p == "live.py",
        )
        assert [item.id for item in result.constraints] == ["c-live"]
        assert [item.id for item in result.decisions] == ["d-live"]
        assert result.stats.matched_constraints == 2
        assert result.stats.shown_constraints == 1
        assert result.stats.matched_decisions == 2
        assert result.stats.shown_decisions == 1
        assert "+1 more below threshold" in result.text


class TestKeywordHeader:
    """Tests for keyword-pack header omission."""

    def test_keyword_pack_omits_redundant_header(self) -> None:
        decisions = [
            make_decision(id="d-1", title="Argon2 auth", rationale="Use argon2id"),
            make_decision(id="d-other", title="Other topic", rationale="Unrelated"),
        ]
        constraints = [
            make_constraint(id="c-1", description="Enforce argon2 hashing"),
            make_constraint(id="c-other", description="Unrelated rule"),
        ]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["argon2"],
        )
        assert "## Architectural Context" not in result.text
        assert result.text.startswith("### Constraints (MUST follow)\n")
        assert "\n\n### Relevant Decisions\n" in result.text

    def test_all_stop_words_emits_only_hint(self) -> None:
        decisions = [make_decision(id="d-1", title="Use async", rationale="Better performance")]
        constraints = [make_constraint(id="c-1", description="All I/O must be async")]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=["what", "is", "the", "of"],
        )
        assert result.all_stop_words is True
        assert result.text == _ALL_STOP_WORDS_HINT

    def test_recency_fallback_keeps_heading(self) -> None:
        decisions = [make_decision(id="d-1", title="Use async", rationale="Better performance")]
        constraints = [make_constraint(id="c-1", description="All I/O must be async")]
        result = build_context_pack(
            decisions,
            constraints,
            max_constraint_tokens=500,
            max_decision_tokens=500,
            keywords=None,
        )
        assert result.text.startswith("## Architectural Context\n")


def test_rule_context_pack_ranking_and_budget() -> None:
    assert CONTEXT_PACK_DEFAULT_MAX_TOKENS == 1000

    existing = {"src/live.py", "src/also_live.py"}
    checked_paths: list[str] = []

    def path_exists(path: str) -> bool:
        checked_paths.append(path)
        return path in existing

    # Graduated stale-scope liveness factor in [0.5, 1.0].
    assert _rule_liveness_factor([], path_exists) == 1.0
    assert _rule_liveness_factor(["src/missing.py"], None) == 1.0
    assert _rule_liveness_factor(["src/live.py"], path_exists) == 1.0
    assert _rule_liveness_factor(["src/live.py", "src/missing.py"], path_exists) == pytest.approx(
        0.75
    )
    assert _rule_liveness_factor(["src/missing.py"], path_exists) == pytest.approx(0.5)

    # Filler rules ensure positive non-clamped BM25 IDF; r_dead has a shorter doc than
    # r_half and r_live so raw BM25 (without liveness) ranks r_dead > r_half > r_live.
    filler = [
        Rule(
            id=f"r-filler-{i}",
            statement=f"Unrelated module convention {i}",
            why=f"Standard project hygiene {i}.",
            created_at="2026-01-01",
        )
        for i in range(8)
    ]
    r_live = Rule(
        id="r-live",
        statement="Use argon2id for password hashing across services",
        why="Resists GPU cracking attacks reliably.",
        scope=["src/live.py"],
        created_at="2026-01-01",
    )
    r_half = Rule(
        id="r-half",
        statement="Use argon2id for password hashing",
        why="Resists GPU cracking attacks.",
        scope=["src/live.py", "src/gone.py"],
        created_at="2026-02-01",
    )
    r_dead = Rule(
        id="r-dead",
        kind="rejected",
        statement="Use argon2id hashing",
        why="Resists cracking.",
        instead="Delegate hashing to the identity service.",
        scope=["src/gone.py"],
        created_at="2026-03-01",
    )

    # Without liveness, raw BM25 ranks r-dead ahead of r-live.
    without_liveness = build_rule_context_pack(
        [*filler, r_dead, r_half, r_live],
        keywords=["argon2id"],
        path_exists=None,
    )
    assert [rule.id for rule in without_liveness.rules] == ["r-dead", "r-half", "r-live"]

    # With liveness, graduated down-ranking flips the order to live > half > dead
    # and caches path_exists per unique scope path.
    checked_paths.clear()
    result = build_rule_context_pack(
        [*filler, r_dead, r_half, r_live],
        keywords=["argon2id"],
        path_exists=path_exists,
    )
    assert isinstance(result, RuleContextPackResult)
    assert isinstance(result.stats, RuleContextPackStats)
    assert [rule.id for rule in result.rules] == ["r-live", "r-half", "r-dead"]
    assert checked_paths.count("src/live.py") == 1
    assert checked_paths.count("src/gone.py") == 1
    assert result.stats.matched_rules == 3
    assert result.stats.shown_rules == 3
    assert "src/gone.py (missing)" in result.text
    assert "src/live.py (missing)" not in result.text
    assert "REJECTED: Use argon2id hashing" in result.text
    assert "Why: Resists cracking." in result.text
    assert "Instead: Delegate hashing to the identity service." in result.text

    # Tight token budget truncates lower-ranked rules and records honest accounting.
    line_live = format_rule_line(r_live, path_exists=path_exists)
    tight_budget = estimate_tokens(line_live)
    tight_result = build_rule_context_pack(
        [*filler, r_dead, r_half, r_live],
        max_tokens=tight_budget,
        keywords=["argon2id"],
        path_exists=path_exists,
    )
    assert [rule.id for rule in tight_result.rules] == ["r-live"]
    assert tight_result.stats.matched_rules == 3
    assert tight_result.stats.shown_rules == 1
    assert "+2 more below threshold" in tight_result.text

    # No-keywords path applies baseline score * liveness and default 1000-token budget.
    no_kw_result = build_rule_context_pack(
        [r_dead, r_half, r_live],
        path_exists=path_exists,
    )
    assert [rule.id for rule in no_kw_result.rules] == ["r-live", "r-half", "r-dead"]
    assert no_kw_result.text.startswith("## Architectural Context\n")

    # File history: empty input, recency/ID ordering, REJECTED/Why/Instead/(missing), truncation.
    empty_file_hist = format_rule_file_history("src/empty.py", [])
    assert (
        empty_file_hist
        == "## Rules for src/empty.py\nNo architectural rules found for src/empty.py."
    )

    r_tie_b = Rule(id="r-b", statement="Tie rule B", created_at="2026-02-01")
    r_tie_a = Rule(id="r-a", statement="Tie rule A", created_at="2026-02-01")
    file_hist = format_rule_file_history(
        "src/gone.py",
        [r_tie_b, r_half, r_dead, r_tie_a],
        path_exists=path_exists,
    )
    assert "REJECTED: Use argon2id hashing" in file_hist
    assert "Why: Resists cracking." in file_hist
    assert "Instead: Delegate hashing to the identity service." in file_hist
    assert "src/gone.py (missing)" in file_hist
    assert file_hist.index("#r-dead") < file_hist.index("#r-a") < file_hist.index("#r-b")

    trunc_file_hist = format_rule_file_history(
        "src/gone.py",
        [r_dead, r_half],
        path_exists=path_exists,
        max_tokens=estimate_tokens(format_rule_line(r_dead, path_exists=path_exists)),
    )
    assert "... and 1 more rules omitted (token budget)." in trunc_file_hist

    # Merged history: matched-path count desc, recency/ID tie-break, unmatched paths, truncation.
    merged_hist = format_rule_merged_history(
        ["src/live.py", "src/also_live.py", "src/other.py"],
        [
            (r_dead, ["src/live.py"]),
            (r_live, ["src/live.py", "src/also_live.py"]),
            (r_tie_b, ["src/live.py"]),
            (r_tie_a, ["src/live.py"]),
        ],
        unmatched_paths=["src/other.py"],
        path_exists=path_exists,
    )
    assert "## Files queried (3)" in merged_hist
    assert "REJECTED: Use argon2id hashing" in merged_hist
    assert (
        merged_hist.index("#r-live")
        < merged_hist.index("#r-dead")
        < merged_hist.index("#r-a")
        < merged_hist.index("#r-b")
    )
    assert "### Unmatched paths" in merged_hist
    assert "- src/other.py" in merged_hist

    first_merged_line = (
        f"{format_rule_line(r_live, path_exists=path_exists)} "
        "(matched: src/live.py, src/also_live.py)"
    )
    trunc_merged = format_rule_merged_history(
        ["src/live.py", "src/also_live.py"],
        [(r_live, ["src/live.py", "src/also_live.py"]), (r_dead, ["src/live.py"])],
        path_exists=path_exists,
        max_tokens=estimate_tokens(first_merged_line),
    )
    assert "... and 1 more rules omitted (token budget)." in trunc_merged

    empty_merged = format_rule_merged_history(
        ["src/other.py"], [], unmatched_paths=["src/other.py"]
    )
    assert "### Rules" not in empty_merged
    assert "### Unmatched paths" in empty_merged


def test_query_and_check_surface_rejected_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Query, query file/files, check, and stats surface rules and rejected entries."""
    import subprocess

    from typer.testing import CliRunner

    from mementic.cli import app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("mementic.console.console._width", 160)
    runner = CliRunner()

    def _invoke(*args: str):
        return runner.invoke(app, list(args), env={"COLUMNS": "160"})

    # Initialize git repo so mementic check can inspect diffs.
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    auth_file = src_dir / "auth.py"
    auth_file.write_text("TOKEN = 'v1'\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/auth.py"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    assert _invoke("init", "--rules-only").exit_code == 0
    assert (
        _invoke(
            "add",
            "Use stateless JWT tokens for API auth",
            "--why",
            "Avoids shared session storage",
            "--scope",
            "src/auth.py",
        ).exit_code
        == 0
    )
    assert (
        _invoke(
            "reject",
            "Store auth tokens in localStorage",
            "--why",
            "Vulnerable to XSS exfiltration",
            "--instead",
            "Use HttpOnly SameSite cookies",
            "-e",
            "src/auth.py",
        ).exit_code
        == 0
    )
    assert (
        _invoke(
            "add",
            "Legacy cookie rule",
            "--why",
            "Old approach",
            "--id",
            "legacy-cookie",
        ).exit_code
        == 0
    )
    assert _invoke("deprecate", "legacy-cookie", "-r", "retired").exit_code == 0

    # 1. mementic query (both default and -c) surfaces both rule and rejected entries.
    for extra in ([], ["-c"]):
        res = _invoke("query", *extra, "auth tokens")
        assert res.exit_code == 0, res.output
        assert "Use stateless JWT tokens for API auth" in res.output
        assert "REJECTED: Store auth tokens in localStorage" in res.output
        assert "Vulnerable to XSS exfiltration" in res.output
        assert "Use HttpOnly SameSite cookies" in res.output

    # 2. mementic query file & query files surface rejected entries with Why/Instead.
    file_res = _invoke("query", "file", "src/auth.py", "-c")
    assert file_res.exit_code == 0, file_res.output
    assert "REJECTED: Store auth tokens in localStorage" in file_res.output
    assert "Why: Vulnerable to XSS exfiltration" in file_res.output
    assert "Instead: Use HttpOnly SameSite cookies" in file_res.output

    files_res = _invoke("query", "files", "src/auth.py", "-c")
    assert files_res.exit_code == 0, files_res.output
    assert "REJECTED: Store auth tokens in localStorage" in files_res.output
    assert "Instead: Use HttpOnly SameSite cookies" in files_res.output

    # 3. mementic check surfaces both active rules and rejected entries, and retires --decisions.
    auth_file.write_text("TOKEN = 'v2'\n", encoding="utf-8")
    check_res = _invoke("check")
    assert check_res.exit_code == 0, check_res.output
    assert "Use stateless JWT tokens for API auth" in check_res.output
    assert "REJECTED:" in check_res.output
    assert "Store auth tokens in localStorage" in check_res.output
    assert "Vulnerable to XSS exfiltration" in check_res.output
    assert "Use HttpOnly SameSite cookies" in check_res.output

    retired_decisions = _invoke("check", "--decisions")
    assert retired_decisions.exit_code != 0

    # 4. mementic query retires hidden aliases keywords and search (routes as free-text query).
    from mementic.cli.query import query_app
    import typer.main

    query_group = typer.main.get_group(query_app)
    assert "keywords" not in query_group.commands
    assert "search" not in query_group.commands

    # 5. mementic query stats reports rules, rejected, scoped_paths, and archived counts.
    stats_res = _invoke("query", "stats")
    assert stats_res.exit_code == 0, stats_res.output
    assert re.search(r"Rules\s+1\b", stats_res.output)
    assert re.search(r"Rejected\s+1\b", stats_res.output)
    assert re.search(r"Scoped paths\s+1\b", stats_res.output)
    assert re.search(r"Archived\s+1\b", stats_res.output)
