"""Shared CLI paging window, footer formatting, and compact TSV helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Any, Generic, TypeVar

from mementic.text import sanitize

DEFAULT_OFFSET: int = 0

_TSV_WHITESPACE_RE = re.compile(r"[\t\r\n]+")

T = TypeVar("T")


@dataclass(frozen=True, kw_only=True)
class Page(Generic[T]):
    """One window of a paged result set along with range and continuation state."""

    items: tuple[T, ...]
    total: int
    n: int
    offset: int

    @property
    def shown(self) -> int:
        """Number of items included in this page."""
        return len(self.items)

    @property
    def start(self) -> int:
        """1-based index of the first shown item, or ``0`` when the page is empty."""
        return self.offset + 1 if self.shown > 0 else 0

    @property
    def end(self) -> int:
        """1-based index of the last shown item (equals ``offset`` when empty)."""
        return self.offset + self.shown

    @property
    def has_more(self) -> bool:
        """Whether additional items exist after this page."""
        return self.n > 0 and self.end < self.total

    @property
    def next_offset(self) -> int:
        """Offset to pass for the subsequent page."""
        return self.offset + self.shown


def _validate_paging_bounds(*, n: int, offset: int, total: int | None = None) -> None:
    """Validate non-negative paging bounds."""
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if offset < 0:
        raise ValueError(f"offset must be >= 0, got {offset}")
    if total is not None and total < 0:
        raise ValueError(f"total must be >= 0, got {total}")


def build_page(
    items: Sequence[T],
    *,
    total: int,
    n: int,
    offset: int = DEFAULT_OFFSET,
) -> Page[T]:
    """Build a :class:`Page` from pre-sliced items and total count.

    Args:
        items: Items already sliced for the current page.
        total: Total number of items available across all pages.
        n: Requested page size, or ``0`` for all remaining items.
        offset: Number of leading items skipped.

    Returns:
        A populated :class:`Page` instance.

    Raises:
        ValueError: If ``n``, ``offset``, or ``total`` is negative.
    """
    _validate_paging_bounds(n=n, offset=offset, total=total)
    return Page(items=tuple(items), total=total, n=n, offset=offset)


def slice_page(
    items: Sequence[T],
    *,
    n: int,
    offset: int = DEFAULT_OFFSET,
) -> Page[T]:
    """Slice an in-memory sequence into a :class:`Page` (``n == 0`` means all).

    Args:
        items: Full sequence of items to paginate.
        n: Maximum number of items to include, or ``0`` for all from ``offset``.
        offset: Number of leading items to skip.

    Returns:
        A :class:`Page` containing the selected window and total count.

    Raises:
        ValueError: If ``n`` or ``offset`` is negative.
    """
    _validate_paging_bounds(n=n, offset=offset)
    window = items[offset:] if n == 0 else items[offset : offset + n]
    return build_page(window, total=len(items), n=n, offset=offset)


def format_page_footer(page: Page[Any], command: str) -> str | None:
    """Render the pagination footer line, or ``None`` when results were not truncated.

    Args:
        page: Page metadata describing the displayed range and total.
        command: CLI command prefix used to format the ``Next:`` hint.

    Returns:
        A range/continuation footer string when truncated or offset, else ``None``.
    """
    if page.shown == 0:
        return None
    if not page.has_more and page.offset == 0:
        return None
    if page.has_more:
        return (
            f"Showing {page.start}-{page.end} of {page.total}. "
            f"Next: {command} -n {page.n} --offset {page.next_offset}"
        )
    return f"Showing {page.start}-{page.end} of {page.total}."


def format_tsv_row(fields: Sequence[str]) -> str:
    """Sanitize, flatten control whitespace, and tab-join fields for compact output.

    Args:
        fields: Ordered cell values for one TSV record.

    Returns:
        A single tab-delimited line safe for shell tools.
    """
    cleaned = [_TSV_WHITESPACE_RE.sub(" ", sanitize(field)).strip() for field in fields]
    return "\t".join(cleaned)
