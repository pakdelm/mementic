"""Lifecycle write and archive operations for plain-text rules."""

from __future__ import annotations

import datetime
import posixpath
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mementic.models import Rule, RuleKind
from mementic.paths import canonical_entity_path
from mementic.refs import resolve_rule_refs
from mementic.store import RuleStore
from mementic.text import slugify

RULE_ID_MAX_LENGTH: int = 40
INVALID_SCOPE_PATH_MESSAGE: str = (
    "Scope path '.' or empty path is not valid; omit --scope for repo-wide rules."
)


@dataclass(frozen=True, kw_only=True)
class RuleDeprecateOutcome:
    """Outcome of archiving a single active rule."""

    rule_id: str
    archive_path: Path
    reason: str | None = None


@dataclass(frozen=True, kw_only=True)
class RuleDeprecateResult:
    """Outcome of deprecating one or more active rules."""

    outcomes: tuple[RuleDeprecateOutcome, ...] = ()


def _utc_today() -> str:
    """Return today's UTC date formatted as ``YYYY-MM-DD``."""
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _validate_scope_paths(
    scope: Sequence[str],
    base_dir: Path | None,
    *,
    input_dir: Path | None = None,
) -> list[str]:
    """Validate, normalize, and deduplicate scope paths for a rule write.

    Args:
        scope: Raw scope paths supplied by the caller.
        base_dir: Optional repository anchor used to canonicalize paths and
            refuse foreign-store paths.
        input_dir: Optional working directory relative ``scope`` inputs
            originate from. Defaults to ``base_dir``.

    Returns:
        Deduplicated normalized POSIX scope paths in caller order.

    Raises:
        ForeignGraphPathError: If a scope path belongs to another store.
        ValueError: If any scope path is empty, resolves to ``.``, or is
            otherwise invalid on this platform.
    """
    normalized: list[str] = []
    for raw in scope:
        stripped = raw.strip()
        if not stripped or stripped.rstrip("/\\") == ".":
            raise ValueError(INVALID_SCOPE_PATH_MESSAGE)
        had_trailing_slash = stripped.endswith(("/", "\\"))
        if base_dir is not None:
            canonical = canonical_entity_path(base_dir, stripped, input_dir=input_dir)
        else:
            canonical = posixpath.normpath(stripped.replace("\\", "/"))
        if canonical in ("", "."):
            raise ValueError(INVALID_SCOPE_PATH_MESSAGE)
        if had_trailing_slash and canonical != "/" and not canonical.endswith("/"):
            canonical = f"{canonical}/"
        normalized.append(canonical)
    return list(dict.fromkeys(normalized))


class RuleWriter:
    """Write and archive plain-text rules against a :class:`RuleStore`."""

    def __init__(
        self,
        store: RuleStore,
        base_dir: Path | None = None,
        *,
        input_dir: Path | None = None,
    ) -> None:
        """Initialize the writer with a target store and optional path anchor.

        Args:
            store: Plain-text :class:`RuleStore` to write and archive rules in.
            base_dir: Optional project root used to validate and canonicalize
                ``scope`` paths against foreign stores.
            input_dir: Optional working directory relative ``scope`` inputs
                originate from. Defaults to ``base_dir``.
        """
        self._store = store
        self._base_dir = base_dir
        self._input_dir = input_dir

    def add_rule(
        self,
        statement: str,
        *,
        why: str,
        scope: Sequence[str] = (),
        rule_id: str | None = None,
    ) -> tuple[Rule, Path]:
        """Create and persist a ``kind: rule`` Markdown file.

        Args:
            statement: Rule statement text.
            why: Required rationale written under ``## Why``.
            scope: Optional relative file or directory scope paths.
            rule_id: Optional explicit slug override.

        Returns:
            ``(rule, path)`` for the newly written rule file.

        Raises:
            ForeignGraphPathError: If any ``scope`` path belongs to another store.
            ValueError: If ``statement`` or ``why`` is empty, ``scope`` is
                invalid, the slug is empty, or the slug collides with an active
                or archived rule.
        """
        return self._write_entry(
            kind="rule",
            statement=statement,
            why=why,
            instead="",
            scope=scope,
            rule_id=rule_id,
        )

    def reject_rule(
        self,
        statement: str,
        *,
        why: str,
        instead: str = "",
        scope: Sequence[str] = (),
        rule_id: str | None = None,
    ) -> tuple[Rule, Path]:
        """Create and persist a ``kind: rejected`` Markdown file.

        Args:
            statement: Rejected proposal text.
            why: Required rationale written under ``## Why``.
            instead: Optional alternative guidance written under ``## Instead``.
            scope: Optional relative file or directory scope paths.
            rule_id: Optional explicit slug override.

        Returns:
            ``(rule, path)`` for the newly written rejected rule file.

        Raises:
            ForeignGraphPathError: If any ``scope`` path belongs to another store.
            ValueError: If ``statement`` or ``why`` is empty, ``scope`` is
                invalid, the slug is empty, or the slug collides with an active
                or archived rule.
        """
        return self._write_entry(
            kind="rejected",
            statement=statement,
            why=why,
            instead=instead,
            scope=scope,
            rule_id=rule_id,
        )

    def deprecate_rules(
        self,
        refs: Sequence[str],
        *,
        reason: str | None = None,
    ) -> RuleDeprecateResult:
        """Resolve one or more active rule references and move them to archive.

        All references are resolved up front before any file is moved so an
        unknown, too-short, or ambiguous reference mutates nothing. Duplicate
        references targeting the same rule are deduplicated in first-seen order.

        Args:
            refs: One or more exact slugs or unique case-insensitive prefixes.
            reason: Optional deprecation reason recorded in archive frontmatter.

        Returns:
            :class:`RuleDeprecateResult` containing one outcome per unique rule
            archived.

        Raises:
            AmbiguousRefError: If any reference matches multiple active rules.
            ValueError: If ``refs`` is empty or any reference is too short or
                matches no active rule.
        """
        if not refs:
            raise ValueError("at least one rule reference is required")
        resolved = resolve_rule_refs(self._store, refs, include_archived=False)
        unique_rules: list[Rule] = []
        seen_ids: set[str] = set()
        for rule in resolved:
            if rule.id not in seen_ids:
                seen_ids.add(rule.id)
                unique_rules.append(rule)

        today = _utc_today()
        clean_reason = reason.strip() if reason and reason.strip() else None
        outcomes: list[RuleDeprecateOutcome] = []
        for rule in unique_rules:
            archive_path = self._store.archive_rule(
                rule.id,
                deprecated_at=today,
                reason=clean_reason,
            )
            outcomes.append(
                RuleDeprecateOutcome(
                    rule_id=rule.id,
                    archive_path=archive_path,
                    reason=clean_reason,
                )
            )
        return RuleDeprecateResult(outcomes=tuple(outcomes))

    def _write_entry(
        self,
        *,
        kind: RuleKind,
        statement: str,
        why: str,
        instead: str,
        scope: Sequence[str],
        rule_id: str | None,
    ) -> tuple[Rule, Path]:
        """Validate inputs, resolve slug collisions, and persist one rule."""
        clean_statement = statement.strip()
        if not clean_statement:
            raise ValueError("statement cannot be empty")
        clean_why = why.strip()
        if not clean_why:
            raise ValueError("--why rationale cannot be empty")
        validated_scope = _validate_scope_paths(scope, self._base_dir, input_dir=self._input_dir)

        if rule_id is not None:
            slug = slugify(rule_id, max_length=RULE_ID_MAX_LENGTH)
            if not slug:
                raise ValueError("--id must contain at least one letter or digit")
        else:
            slug = slugify(clean_statement, max_length=RULE_ID_MAX_LENGTH)
            if not slug:
                raise ValueError("statement must contain at least one letter or digit")

        if self._store.get_rule(slug, include_archived=False) is not None:
            raise ValueError(f"Rule '{slug}' already exists. Pass --id to choose a distinct slug.")
        if self._store.has_archived_slug(slug):
            raise ValueError(
                f"Slug '{slug}' exists in .mementic/archive/; "
                "pass --id <slug> to choose a distinct slug."
            )

        rule = Rule(
            id=slug,
            kind=kind,
            statement=clean_statement,
            why=clean_why,
            instead=instead.strip(),
            created_at=_utc_today(),
            scope=validated_scope,
        )
        written_path = self._store.write_rule(rule)
        return rule, written_path
