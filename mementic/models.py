"""Data models for the plain-text Mementic rules store."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, get_args

RULE_FORMAT_VERSION: str = "0.1"
RuleKind = Literal["rule", "rejected"]
VALID_RULE_KINDS: tuple[RuleKind, ...] = get_args(RuleKind)


@dataclass(kw_only=True)
class Rule:
    """An architectural rule or rejected alternative stored as Markdown.

    Attributes:
        id: Slug ID derived from the Markdown filename stem.
        kind: ``"rule"`` for an active architectural rule or ``"rejected"``
            for an explicitly rejected alternative.
        statement: Leading rule statement or rejected proposal text.
        why: Rationale from the ``## Why`` section, or empty if omitted.
        instead: Alternative guidance from ``## Instead``, or empty if omitted.
        created_at: ISO 8601 creation date or timestamp string.
        scope: Normalized relative POSIX file or directory paths.
        check: Optional check predicate mapping preserved untouched.
        archived: Derived liveness flag (``True`` when stored under ``archive/``).
        deprecated_at: ISO 8601 deprecation date or timestamp on archived rules.
        deprecated_reason: Optional deprecation rationale on archived rules.
    """

    id: str
    kind: RuleKind = "rule"
    statement: str
    why: str = ""
    instead: str = ""
    created_at: str
    scope: list[str] = field(default_factory=list)
    check: dict[str, Any] | None = None
    archived: bool = False
    deprecated_at: str | None = None
    deprecated_reason: str | None = None
