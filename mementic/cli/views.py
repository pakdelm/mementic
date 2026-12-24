"""Shared output helpers for CLI commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mementic.console import (
    COLOR_DIM,
    COLOR_ID,
    COLOR_SUCCESS,
    COLOR_WARN,
    escape,
)

if TYPE_CHECKING:
    from mementic.models import Rule


def ellipsize(value: str, limit: int) -> str:
    """Shorten a display value to ``limit`` characters with a trailing ellipsis.

    Args:
        value: Display value.
        limit: Maximum output length.

    Returns:
        The value unchanged or truncated with ``...``.
    """
    if len(value) <= limit:
        return value
    if limit <= 3:
        return value[:limit]
    return value[: limit - 3] + "..."


def rule_add_summary(rule: Rule, display_file: str) -> str:
    """Render one confirmation line after writing a rule or rejected alternative.

    Args:
        rule: Written :class:`Rule`.
        display_file: Project-relative path to the written Markdown file.

    Returns:
        Rich-markup confirmation line.
    """
    if rule.kind == "rejected":
        return (
            f"[{COLOR_WARN}]Recorded rejected rule[/] [{COLOR_ID}]{escape(rule.id)}[/] "
            f"[{COLOR_DIM}]({escape(display_file)})[/]"
        )
    return (
        f"[{COLOR_SUCCESS}]Added rule[/] [{COLOR_ID}]{escape(rule.id)}[/] "
        f"[{COLOR_DIM}]({escape(display_file)})[/]"
    )


def format_rule_kind_badge(rule: Rule) -> str:
    """Return a styled kind badge for table rows."""
    if rule.kind == "rejected":
        return f"[{COLOR_WARN}]rejected[/]"
    return f"[{COLOR_SUCCESS}]rule[/]"


def format_rule_detail_cell(rule: Rule) -> str:
    """Render a rule statement with ``REJECTED:`` label and ``Why``/``Instead`` details.

    Args:
        rule: Active or archived :class:`Rule`.

    Returns:
        Rich-markup cell text safe for user-supplied strings.
    """
    prefix = f"[bold {COLOR_WARN}]REJECTED:[/] " if rule.kind == "rejected" else ""
    lines = [f"{prefix}{escape(rule.statement)}"]
    if rule.why.strip():
        lines.append(f"[{COLOR_DIM}]Why:[/] {escape(rule.why.strip())}")
    if rule.instead.strip():
        lines.append(f"[{COLOR_DIM}]Instead:[/] {escape(rule.instead.strip())}")
    return "\n".join(lines)
