"""Entry lifecycle operations for decisions and constraints."""

from __future__ import annotations

import datetime
import posixpath
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from mementic.models import Decision, Rule, RuleKind
from mementic.paths import canonical_entity_path
from mementic.refs import resolve_rule_refs, resolve_store_ref, resolve_store_refs
from mementic.schema import successor_timestamp, utc_now
from mementic.store import MementicStore, RuleStore
from mementic.text import slugify

DECISION_ID_MAX_LENGTH: int = 40
CONSTRAINT_ID_MAX_LENGTH: int = 40
RULE_ID_MAX_LENGTH: int = 40
DUPLICATE_OVERLAP_THRESHOLD: float = 0.8
MISSING_DECISION_MESSAGE: str = "enforcing decision '{decision_id}' does not exist"
MISSING_SUCCESSOR_DETAIL: str = "not found"
DEPRECATED_SUCCESSOR_DETAIL: str = "is deprecated; name a live entry"
SELF_SUCCESSOR_DETAIL: str = "is being deprecated in the same command"
INVALID_ENTITY_PATH_MESSAGE: str = (
    "Entity path '.' or empty path is not valid; omit --entity for repo-wide rules."
)
INVALID_SCOPE_PATH_MESSAGE: str = (
    "Scope path '.' or empty path is not valid; omit --scope for repo-wide rules."
)


class EntryKind(StrEnum):
    """The two entry types stored in the graph."""

    DECISION = "decision"
    CONSTRAINT = "constraint"


class AddOutcome(StrEnum):
    """What happened when an entry was added."""

    CREATED = "created"
    DUPLICATE = "duplicate"
    REPLACED = "replaced"
    REVIVED = "revived"


class DeprecateOutcome(StrEnum):
    """What happened when an entry was deprecated."""

    DEPRECATED = "deprecated"
    SUCCESSOR_ADDED = "successor_added"
    ALREADY_DEPRECATED = "already_deprecated"
    NOT_FOUND = "not_found"


@dataclass(frozen=True, kw_only=True)
class AddResult:
    """Outcome of one add operation."""

    kind: EntryKind
    entry_id: str
    outcome: AddOutcome
    tombstone_at: str | None = None


@dataclass(frozen=True, kw_only=True)
class DeprecateResult:
    """Outcome of one deprecate operation."""

    entry_id: str
    outcome: DeprecateOutcome
    message: str = ""
    replaced_by: str | None = None


class MissingDecisionError(ValueError):
    """Raised when a constraint names an enforcing decision that does not exist."""

    def __init__(self, decision_id: str) -> None:
        super().__init__(MISSING_DECISION_MESSAGE.format(decision_id=decision_id))
        self.decision_id = decision_id


class InvalidSuccessorError(ValueError):
    """Raised when a deprecation names a successor that cannot be recorded."""

    def __init__(self, successor_id: str, detail: str) -> None:
        """Record the rejected successor ID and why it was refused.

        Args:
            successor_id: The successor ID that failed validation.
            detail: The reason, phrased to follow ``successor '<id>'``.
        """
        super().__init__(f"successor '{successor_id}' {detail}")
        self.successor_id = successor_id


def word_overlap(text_a: str, text_b: str) -> float:
    """Return the Jaccard overlap of two lowercase word sets.

    Args:
        text_a: First text.
        text_b: Second text.

    Returns:
        Overlap ratio between 0.0 and 1.0.
    """
    words_a = set(text_a.lower().split())
    words_b = set(text_b.lower().split())
    if not words_a and not words_b:
        return 1.0
    if not words_a or not words_b:
        return 0.0
    return len(words_a & words_b) / len(words_a | words_b)


def _validate_paths(paths: Sequence[str]) -> list[str]:
    """Validate entity paths before writing, rejecting empty or root '.' paths.

    Args:
        paths: Entity paths to validate.

    Returns:
        The validated paths as a list.

    Raises:
        ValueError: If any path is empty/whitespace or resolves to '.'.
    """
    validated: list[str] = []
    for raw in paths:
        stripped = raw.strip()
        if not stripped or stripped.rstrip("/\\") == ".":
            raise ValueError(INVALID_ENTITY_PATH_MESSAGE)
        validated.append(raw)
    return validated


class EntryWriter:
    """Record decisions, constraints, and deprecations against a store.

    The writer owns the deterministic auto-resolve rules: a new slug is
    accepted, a same-slug entry with near-identical content is skipped as a
    duplicate, and a same-slug entry with different content is deprecated
    before the successor is written.
    """

    def __init__(self, store: MementicStore) -> None:
        self._store = store

    def add_decision(
        self,
        *,
        title: str,
        rationale: str,
        paths: Sequence[str],
    ) -> AddResult:
        """Add a decision, auto-resolving against an existing slug.

        Args:
            title: Short decision title; its slug becomes the entry ID.
            rationale: Justification text.
            paths: Affected file paths.

        Returns:
            The add outcome and entry ID.

        Raises:
            ValueError: If the title produces an empty slug or collides with
                an existing constraint ID.
            sqlite3.IntegrityError: If the store rejects the write.
        """
        entry_id = slugify(title, max_length=DECISION_ID_MAX_LENGTH)
        if not entry_id:
            raise ValueError("title must contain at least one letter or digit")
        validated_paths = _validate_paths(paths)
        with self._store.transaction():
            outcome, tombstone_at = self._auto_resolve(EntryKind.DECISION, entry_id, rationale)
            if outcome is not AddOutcome.DUPLICATE:
                self._store.add_decision(
                    entry_id=entry_id,
                    title=title,
                    rationale=rationale,
                    created_at=self._successor_created_at(tombstone_at),
                    paths=validated_paths,
                )
        return AddResult(
            kind=EntryKind.DECISION,
            entry_id=entry_id,
            outcome=outcome,
            tombstone_at=tombstone_at,
        )

    def add_constraint(
        self,
        *,
        description: str,
        paths: Sequence[str] = (),
        enforced_by: str = "",
        rule_id: str | None = None,
    ) -> AddResult:
        """Add a constraint, auto-resolving against an existing slug.

        Args:
            description: Constraint text; its slug becomes the entry ID.
            paths: Optional bound file or directory paths.
            enforced_by: Optional enforcing decision ID.
            rule_id: Optional explicit rule ID.

        Returns:
            The add outcome and entry ID.

        Raises:
            AmbiguousRefError: If ``enforced_by`` matches multiple decisions.
            MissingDecisionError: If ``enforced_by`` names no decision.
            ValueError: If the description produces an empty slug or collides
                with an existing decision ID.
            sqlite3.IntegrityError: If the store rejects the write.
        """
        entry_id = (
            slugify(rule_id, max_length=CONSTRAINT_ID_MAX_LENGTH)
            if rule_id
            else slugify(description, max_length=CONSTRAINT_ID_MAX_LENGTH)
        )
        if not entry_id:
            raise ValueError("description or --id must contain a letter or digit")
        validated_paths = _validate_paths(paths)
        resolved_enforced_by = ""
        if enforced_by:
            candidate = resolve_store_ref(self._store, enforced_by, kinds=("decision",))
            if candidate is None:
                raise MissingDecisionError(enforced_by)
            resolved_enforced_by = candidate.id

        with self._store.transaction():
            outcome, tombstone_at = self._auto_resolve(EntryKind.CONSTRAINT, entry_id, description)
            if outcome is not AddOutcome.DUPLICATE:
                self._store.add_constraint(
                    entry_id=entry_id,
                    description=description,
                    enforced_by=resolved_enforced_by,
                    created_at=self._successor_created_at(tombstone_at),
                    paths=validated_paths,
                )
        return AddResult(
            kind=EntryKind.CONSTRAINT,
            entry_id=entry_id,
            outcome=outcome,
            tombstone_at=tombstone_at,
        )

    def deprecate_many(
        self,
        entry_ids: Sequence[str],
        reason: str = "",
        replaced_by: str | None = None,
    ) -> list[DeprecateResult]:
        """Deprecate each entry, optionally recording one shared successor.

        Args:
            entry_ids: Decision or constraint IDs to deprecate.
            reason: Optional human-readable reason.
            replaced_by: Optional live entry ID that supersedes every ID. When
                given, it is validated before any write and recorded on each
                tombstone; an entry already deprecated gains an extra
                successor row rather than being skipped.

        Returns:
            One result per input ID, in input order.

        Raises:
            AmbiguousRefError: If any entry ID or ``replaced_by`` prefix
                matches multiple entries. Nothing is written in that case.
            InvalidSuccessorError: If ``replaced_by`` does not exist, is
                itself deprecated, or appears in ``entry_ids``. Nothing is
                written in that case.
        """
        resolved_ids, resolved_replaced_by = self._resolve_deprecate_refs(entry_ids, replaced_by)
        if resolved_replaced_by is None:
            return [self._deprecate_one(entry_id, reason, None) for entry_id in resolved_ids]
        self._validate_successor(resolved_replaced_by, resolved_ids)
        with self._store.transaction():
            return [
                self._deprecate_one(entry_id, reason, resolved_replaced_by)
                for entry_id in resolved_ids
            ]

    def _resolve_deprecate_refs(
        self,
        entry_ids: Sequence[str],
        replaced_by: str | None,
    ) -> tuple[list[str], str | None]:
        """Resolve entry IDs and an optional successor in one store batch query.

        Unmatched references are returned unchanged so downstream handling can
        report missing entries or successors with the caller's original text.

        Args:
            entry_ids: Entry IDs or prefixes to deprecate.
            replaced_by: Optional successor ID or prefix.

        Returns:
            A ``(resolved_ids, resolved_replaced_by)`` pair.

        Raises:
            AmbiguousRefError: If any reference matches multiple entries.
        """
        refs = list(entry_ids) if replaced_by is None else [*entry_ids, replaced_by]
        if not refs:
            return [], None
        resolved = resolve_store_refs(self._store, refs)
        resolved_ids = [
            candidate.id if candidate is not None else raw
            for raw, candidate in zip(entry_ids, resolved[: len(entry_ids)], strict=True)
        ]
        if replaced_by is None:
            return resolved_ids, None
        successor = resolved[-1]
        return resolved_ids, (successor.id if successor is not None else replaced_by)

    def _validate_successor(self, replaced_by: str, entry_ids: Sequence[str]) -> None:
        """Refuse a successor that is unknown, retired, or being deprecated.

        The order is existence, then self-membership, then liveness, so a
        successor that names one of the inputs reports self-succession.

        Args:
            replaced_by: The successor ID named on the command line.
            entry_ids: The entries being deprecated in the same command.

        Raises:
            InvalidSuccessorError: With the reason the successor was refused.
        """
        successor_type = self._store.get_entry_type(replaced_by)
        if successor_type is None:
            raise InvalidSuccessorError(replaced_by, MISSING_SUCCESSOR_DETAIL)
        if replaced_by in entry_ids:
            raise InvalidSuccessorError(replaced_by, SELF_SUCCESSOR_DETAIL)
        if self._store.is_deprecated(successor_type, replaced_by):
            raise InvalidSuccessorError(replaced_by, DEPRECATED_SUCCESSOR_DETAIL)

    def _deprecate_one(
        self,
        entry_id: str,
        reason: str,
        replaced_by: str | None,
    ) -> DeprecateResult:
        """Deprecate one entry and wrap the store outcome.

        Args:
            entry_id: The entry ID to deprecate.
            reason: Optional human-readable reason stored with the tombstone.
            replaced_by: Optional live successor ID recorded on the tombstone.

        Returns:
            The outcome for this ID, carrying ``replaced_by`` when one was
            requested.
        """
        entry_type = self._store.get_entry_type(entry_id)
        if entry_type is None:
            return DeprecateResult(
                entry_id=entry_id,
                outcome=DeprecateOutcome.NOT_FOUND,
                message=f"Entity '{entry_id}' not found.",
            )
        result = self._store.deprecate(
            entry_type,
            entry_id,
            reason,
            replaced_by=replaced_by,
            additional_successor=replaced_by is not None,
        )
        return DeprecateResult(
            entry_id=entry_id,
            outcome=DeprecateOutcome(result["status"]),
            message=result.get("message", ""),
            replaced_by=replaced_by,
        )

    def _auto_resolve(
        self,
        kind: EntryKind,
        entry_id: str,
        content: str,
    ) -> tuple[AddOutcome, str | None]:
        """Apply the deterministic auto-resolve rules for an incoming entry."""
        existing_type = self._store.get_entry_type(entry_id)
        if existing_type is None:
            return AddOutcome.CREATED, None
        if existing_type != kind.value:
            return AddOutcome.CREATED, None

        existing = (
            self._store.get_decision(entry_id)
            if kind is EntryKind.DECISION
            else self._store.get_constraint(entry_id)
        )
        if existing is None:
            raise RuntimeError(f"entry {entry_id} vanished during auto-resolve")

        if self._store.is_deprecated(kind.value, entry_id):
            stamp = self._store.record_succession(
                kind.value,
                entry_id,
                replaced_by=entry_id,
                reason="superseded by re-added entry",
            )
            return AddOutcome.REVIVED, stamp

        stored_content = (
            existing.rationale if isinstance(existing, Decision) else existing.description
        )
        if word_overlap(content, stored_content) >= DUPLICATE_OVERLAP_THRESHOLD:
            return AddOutcome.DUPLICATE, None

        result = self._store.deprecate(
            kind.value,
            entry_id,
            reason="superseded by re-added entry",
            replaced_by=entry_id,
        )
        return AddOutcome.REPLACED, result["at"]

    def _successor_created_at(self, tombstone_at: str | None) -> str:
        """Stamp a fresh incarnation one microsecond after its tombstone."""
        if tombstone_at is None:
            return utc_now()
        return successor_timestamp(tombstone_at)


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


def _validate_scope_paths(scope: Sequence[str], base_dir: Path | None) -> list[str]:
    """Validate, normalize, and deduplicate scope paths for a rule write.

    Args:
        scope: Raw scope paths supplied by the caller.
        base_dir: Optional repository anchor used to canonicalize paths and
            refuse foreign-store paths.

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
            canonical = canonical_entity_path(base_dir, stripped)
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

    def __init__(self, store: RuleStore, base_dir: Path | None = None) -> None:
        """Initialize the writer with a target store and optional path anchor.

        Args:
            store: Plain-text :class:`RuleStore` to write and archive rules in.
            base_dir: Optional project root used to validate and canonicalize
                ``scope`` paths against foreign stores.
        """
        self._store = store
        self._base_dir = base_dir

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
        validated_scope = _validate_scope_paths(scope, self._base_dir)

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
