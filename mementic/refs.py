"""Pure slug and unique-prefix resolution helpers for decisions and constraints."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mementic.text import sanitize

if TYPE_CHECKING:
    from mementic.models import Rule
    from mementic.store import MementicStore, RuleStore

MIN_PREFIX_LENGTH: int = 3
DEFAULT_REF_KINDS: tuple[str, ...] = ("decision", "constraint")
_CONTROL_WS_RE: re.Pattern[str] = re.compile(r"[\t\r\n]+")


def _flatten_label(text: str) -> str:
    """Sanitize text and collapse control whitespace to single spaces."""
    return _CONTROL_WS_RE.sub(" ", sanitize(text)).strip()


@dataclass(frozen=True, kw_only=True)
class RefCandidate:
    """Candidate entry considered during slug or prefix resolution."""

    kind: str
    id: str
    title: str


class AmbiguousRefError(ValueError):
    """Raised when a slug prefix matches multiple candidate entries."""

    def __init__(self, ref: str, candidates: Sequence[RefCandidate]) -> None:
        ordered = tuple(sorted(candidates, key=lambda c: (c.id, c.kind)))
        self.ref: str = ref
        self.candidates: tuple[RefCandidate, ...] = ordered
        lines = [f"ambiguous ID prefix '{_flatten_label(ref)}' matches {len(ordered)} entries:"]
        for candidate in ordered:
            lines.append(
                f"  {_flatten_label(candidate.kind)}  {_flatten_label(candidate.id)}  "
                f"{_flatten_label(candidate.title)}"
            )
        super().__init__("\n".join(lines))


def resolve_slug_ref(
    ref: str,
    candidates: Sequence[RefCandidate],
    *,
    min_prefix_length: int = MIN_PREFIX_LENGTH,
) -> RefCandidate | None:
    """Resolve an exact slug or unique case-insensitive slug prefix.

    Precedence:
    1. Exact ``c.id == ref`` match wins immediately if unique (even for short
       IDs or slugs that are prefixes of other slugs; raises
       :class:`AmbiguousRefError` if multiple entries collide).
    2. Case-insensitive exact ``c.id.lower() == ref.lower()`` match wins if
       unique (raises :class:`AmbiguousRefError` if multiple entries collide).
    3. References shorter than ``min_prefix_length`` return ``None``.
    4. Case-insensitive prefix matches: returns ``None`` for 0 matches, the
       sole candidate for 1 match, or raises :class:`AmbiguousRefError`.

    Args:
        ref: User-supplied slug or slug prefix.
        candidates: Candidate entries to match against.
        min_prefix_length: Minimum prefix length required for non-exact
            prefix matching.

    Returns:
        Matching :class:`RefCandidate`, or ``None`` if no candidate matches.

    Raises:
        AmbiguousRefError: If multiple candidates match ``ref``.
    """
    exact = [candidate for candidate in candidates if candidate.id == ref]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise AmbiguousRefError(ref, exact)

    lowered = ref.lower()
    ci_exact = [candidate for candidate in candidates if candidate.id.lower() == lowered]
    if len(ci_exact) == 1:
        return ci_exact[0]
    if len(ci_exact) > 1:
        raise AmbiguousRefError(ref, ci_exact)

    if len(ref) < min_prefix_length:
        return None

    matches = [candidate for candidate in candidates if candidate.id.lower().startswith(lowered)]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    raise AmbiguousRefError(ref, matches)


def resolve_store_ref(
    store: MementicStore,
    ref: str,
    *,
    kinds: Sequence[str] = DEFAULT_REF_KINDS,
    min_prefix_length: int = MIN_PREFIX_LENGTH,
) -> RefCandidate | None:
    """Resolve a single slug or unique prefix against entries in ``store``.

    Args:
        store: Open :class:`MementicStore` to read candidates from.
        ref: User-supplied slug or slug prefix.
        kinds: Entry kinds to include in candidate lookup.
        min_prefix_length: Minimum prefix length for non-exact matching.

    Returns:
        Matching :class:`RefCandidate`, or ``None`` if no entry matches.

    Raises:
        AmbiguousRefError: If multiple entries match ``ref``.
        ValueError: If ``kinds`` contains an unsupported entry kind.
    """
    return resolve_store_refs(
        store,
        [ref],
        kinds=kinds,
        min_prefix_length=min_prefix_length,
    )[0]


def resolve_store_refs(
    store: MementicStore,
    refs: Sequence[str],
    *,
    kinds: Sequence[str] = DEFAULT_REF_KINDS,
    min_prefix_length: int = MIN_PREFIX_LENGTH,
) -> list[RefCandidate | None]:
    """Resolve a batch of slugs or prefixes with one store query.

    Args:
        store: Open :class:`MementicStore` to read candidates from.
        refs: Sequence of slugs or slug prefixes to resolve.
        kinds: Entry kinds to include in candidate lookup.
        min_prefix_length: Minimum prefix length for non-exact matching.

    Returns:
        List aligned with ``refs`` containing the resolved
        :class:`RefCandidate` or ``None`` per item.

    Raises:
        AmbiguousRefError: If any item in ``refs`` matches multiple entries.
        ValueError: If ``kinds`` contains an unsupported entry kind.
    """
    candidates = [
        RefCandidate(kind=kind, id=entry_id, title=label)
        for kind, entry_id, label in store.list_ref_entries(kinds=kinds)
    ]
    return [resolve_slug_ref(ref, candidates, min_prefix_length=min_prefix_length) for ref in refs]


def _rule_candidate_kind(rule: Rule) -> str:
    """Return a display kind label that distinguishes archived rules from active ones."""
    return f"{rule.kind} (archived)" if rule.archived else rule.kind


def resolve_rule_ref(
    store: RuleStore,
    ref: str,
    *,
    include_archived: bool = False,
    min_prefix_length: int = MIN_PREFIX_LENGTH,
) -> Rule:
    """Resolve one exact slug or unique case-insensitive prefix against ``store``.

    Args:
        store: Plain-text :class:`RuleStore` to read candidate rules from.
        ref: User-supplied slug or slug prefix.
        include_archived: When ``True``, include archived rules alongside active
            rules.
        min_prefix_length: Minimum prefix length required for non-exact
            prefix matching.

    Returns:
        The uniquely matching :class:`Rule`.

    Raises:
        AmbiguousRefError: If ``ref`` matches multiple rules.
        ValueError: If ``ref`` is too short for prefix matching or matches no
            rule.
    """
    return resolve_rule_refs(
        store,
        [ref],
        include_archived=include_archived,
        min_prefix_length=min_prefix_length,
    )[0]


def resolve_rule_refs(
    store: RuleStore,
    refs: Sequence[str],
    *,
    include_archived: bool = False,
    min_prefix_length: int = MIN_PREFIX_LENGTH,
) -> list[Rule]:
    """Resolve a batch of rule slugs or unique prefixes with one store scan.

    Args:
        store: Plain-text :class:`RuleStore` to read candidate rules from.
        refs: Sequence of slugs or slug prefixes to resolve.
        include_archived: When ``True``, include archived rules alongside active
            rules.
        min_prefix_length: Minimum prefix length required for non-exact
            prefix matching.

    Returns:
        List of resolved :class:`Rule` objects aligned with ``refs``.

    Raises:
        AmbiguousRefError: If any item in ``refs`` matches multiple rules.
        ValueError: If any item in ``refs`` is too short for prefix matching or
            matches no rule.
    """
    if not refs:
        return []
    rules = store.list_rules(archived=False)
    if include_archived:
        rules.extend(store.list_rules(archived=True))

    candidates: list[RefCandidate] = []
    by_key: dict[tuple[str, str], Rule] = {}
    for rule in rules:
        kind_label = _rule_candidate_kind(rule)
        candidates.append(RefCandidate(kind=kind_label, id=rule.id, title=rule.statement))
        by_key[(kind_label, rule.id)] = rule

    resolved: list[Rule] = []
    for ref in refs:
        match = resolve_slug_ref(ref, candidates, min_prefix_length=min_prefix_length)
        if match is None:
            cleaned = _flatten_label(ref)
            if len(ref.strip()) < min_prefix_length:
                raise ValueError(
                    f"Rule reference '{cleaned}' is too short; pass an exact slug "
                    f"or a prefix of at least {min_prefix_length} characters."
                )
            raise ValueError(f"Rule '{cleaned}' not found.")
        resolved.append(by_key[(match.kind, match.id)])
    return resolved
