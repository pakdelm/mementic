"""Entry lifecycle operations for decisions and constraints."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from mementic.models import Decision
from mementic.refs import resolve_store_ref, resolve_store_refs
from mementic.schema import successor_timestamp, utc_now
from mementic.store import MementicStore
from mementic.text import slugify

DECISION_ID_MAX_LENGTH: int = 40
CONSTRAINT_ID_MAX_LENGTH: int = 40
DUPLICATE_OVERLAP_THRESHOLD: float = 0.8
MISSING_DECISION_MESSAGE: str = "enforcing decision '{decision_id}' does not exist"
MISSING_SUCCESSOR_DETAIL: str = "not found"
DEPRECATED_SUCCESSOR_DETAIL: str = "is deprecated; name a live entry"
SELF_SUCCESSOR_DETAIL: str = "is being deprecated in the same command"
INVALID_ENTITY_PATH_MESSAGE: str = (
    "Entity path '.' or empty path is not valid; omit --entity for repo-wide rules."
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
