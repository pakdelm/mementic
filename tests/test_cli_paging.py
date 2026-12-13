"""Unit tests for shared CLI paging and compact TSV formatting helpers."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import FrozenInstanceError

import pytest

from mementic.cli.paging import (
    DEFAULT_OFFSET,
    Page,
    build_page,
    format_page_footer,
    format_tsv_row,
    slice_page,
)


def test_default_offset_is_zero() -> None:
    """DEFAULT_OFFSET is 0."""
    assert DEFAULT_OFFSET == 0


def test_page_is_frozen_and_keyword_only() -> None:
    """Page enforces keyword-only construction and immutability."""
    page = Page(items=("a", "b"), total=5, n=2, offset=0)

    with pytest.raises(FrozenInstanceError):
        page.total = 10  # type: ignore[misc]

    with pytest.raises(TypeError):
        Page(("a",), 1, 1, 0)  # type: ignore[misc]


@pytest.mark.parametrize(
    ("total_items", "n", "offset", "expected_items", "expected_range", "has_more", "next_offset"),
    [
        (50, 20, 0, tuple(range(0, 20)), (20, 1, 20), True, 20),
        (50, 20, 20, tuple(range(20, 40)), (20, 21, 40), True, 40),
        (50, 20, 40, tuple(range(40, 50)), (10, 41, 50), False, 50),
        (50, 0, 0, tuple(range(0, 50)), (50, 1, 50), False, 50),
        (50, 0, 20, tuple(range(20, 50)), (30, 21, 50), False, 50),
        (10, 20, 0, tuple(range(0, 10)), (10, 1, 10), False, 10),
        (0, 20, 0, (), (0, 0, 0), False, 0),
        (5, 20, 10, (), (0, 0, 10), False, 10),
    ],
)
def test_slice_page_returns_expected_window_and_metadata(
    total_items: int,
    n: int,
    offset: int,
    expected_items: tuple[int, ...],
    expected_range: tuple[int, int, int],
    has_more: bool,
    next_offset: int,
) -> None:
    """slice_page computes items, 1-based range bounds, and continuation metadata."""
    items = list(range(total_items))

    page = slice_page(items, n=n, offset=offset)

    assert page.items == expected_items
    assert page.total == total_items
    assert (page.shown, page.start, page.end) == expected_range
    assert page.has_more is has_more
    assert page.next_offset == next_offset


@pytest.mark.parametrize(
    ("n", "offset"),
    [
        (-1, 0),
        (20, -1),
        (-5, -2),
    ],
)
def test_slice_page_rejects_negative_arguments(n: int, offset: int) -> None:
    """slice_page raises ValueError when n or offset is negative."""
    with pytest.raises(ValueError):
        slice_page([1, 2, 3], n=n, offset=offset)


@pytest.mark.parametrize(
    ("items", "total", "n", "offset", "expected_range", "has_more", "next_offset"),
    [
        (["a", "b"], 5, 2, 0, (2, 1, 2), True, 2),
        (["c", "d"], 5, 2, 2, (2, 3, 4), True, 4),
        (["e"], 5, 2, 4, (1, 5, 5), False, 5),
        (["a", "b", "c"], 3, 0, 0, (3, 1, 3), False, 3),
        ([], 0, 20, 0, (0, 0, 0), False, 0),
        ([], 5, 20, 5, (0, 0, 5), False, 5),
    ],
)
def test_build_page_computes_range_from_pre_sliced_items(
    items: list[str],
    total: int,
    n: int,
    offset: int,
    expected_range: tuple[int, int, int],
    has_more: bool,
    next_offset: int,
) -> None:
    """build_page preserves pre-sliced items and derives range and continuation."""
    page = build_page(items, total=total, n=n, offset=offset)

    assert page.items == tuple(items)
    assert (page.shown, page.start, page.end) == expected_range
    assert page.has_more is has_more
    assert page.next_offset == next_offset


@pytest.mark.parametrize(
    ("total", "n", "offset"),
    [
        (-1, 20, 0),
        (10, -1, 0),
        (10, 20, -1),
    ],
)
def test_build_page_rejects_negative_counts(total: int, n: int, offset: int) -> None:
    """build_page raises ValueError for negative total, n, or offset."""
    with pytest.raises(ValueError):
        build_page([], total=total, n=n, offset=offset)


@pytest.mark.parametrize(
    ("items", "total", "n", "offset", "command", "expected"),
    [
        (
            list(range(20)),
            50,
            20,
            0,
            "mementic log",
            "Showing 1-20 of 50. Next: mementic log -n 20 --offset 20",
        ),
        (
            list(range(20)),
            50,
            20,
            20,
            "mementic log",
            "Showing 21-40 of 50. Next: mementic log -n 20 --offset 40",
        ),
        (
            list(range(10)),
            50,
            20,
            40,
            "mementic log",
            "Showing 41-50 of 50.",
        ),
        (
            list(range(30)),
            50,
            0,
            20,
            "mementic log",
            "Showing 21-50 of 50.",
        ),
        (
            list(range(10)),
            10,
            20,
            0,
            "mementic log",
            None,
        ),
        (
            list(range(50)),
            50,
            0,
            0,
            "mementic log",
            None,
        ),
        (
            [],
            0,
            20,
            0,
            "mementic log",
            None,
        ),
        (
            [],
            50,
            20,
            60,
            "mementic log",
            None,
        ),
    ],
)
def test_format_page_footer_handles_truncated_final_and_untruncated_pages(
    items: list[int],
    total: int,
    n: int,
    offset: int,
    command: str,
    expected: str | None,
) -> None:
    """format_page_footer emits next-page hint only when truncated and omits untruncated pages."""
    page = build_page(items, total=total, n=n, offset=offset)

    assert format_page_footer(page, command) == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            ("2026-01-01 00:00", "add", "use-sqlite", "Simple store"),
            "2026-01-01 00:00\tadd\tuse-sqlite\tSimple store",
        ),
        (("a\tb", "c\nd", "e\r\nf", "g\t\n\rh"), "a b\tc d\te f\tg h"),
        (("A \u2014 B", "\u201cquoted\u201d", "x \u2192 y"), 'A -- B\t"quoted"\tx -> y'),
        (("leading\n", "\ttrailing", ""), "leading\ttrailing\t"),
    ],
)
def test_format_tsv_row_sanitizes_and_flattens_fields(
    fields: tuple[str, ...],
    expected: str,
) -> None:
    """format_tsv_row sanitizes Unicode, flattens control whitespace, and joins with tabs."""
    assert format_tsv_row(fields) == expected


def test_paging_module_imports_without_rich() -> None:
    """Importing mementic.cli.paging does not import rich or mementic.console."""
    code = (
        "import sys\n"
        "import mementic.cli.paging\n"
        "loaded = [m for m in sys.modules if m == 'rich' or m.startswith('rich.') or m == 'mementic.console']\n"
        "assert loaded == [], loaded\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
