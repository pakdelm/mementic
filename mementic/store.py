"""Plain-text Markdown storage layer for mementic rules."""

from __future__ import annotations

import datetime
import itertools
import json
import os
import posixpath
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Any

from mementic.models import RULE_FORMAT_VERSION, VALID_RULE_KINDS, Rule, RuleKind

# Matches Markdown fenced code block openings (``` or ~~~) so "## " headings
# inside code examples do not split rule body sections.
_MARKDOWN_CODE_FENCE_RE: re.Pattern[str] = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_WHY_HEADING_RE: re.Pattern[str] = re.compile(r"^##\s+Why\s*$", re.IGNORECASE)
_INSTEAD_HEADING_RE: re.Pattern[str] = re.compile(r"^##\s+Instead\s*$", re.IGNORECASE)
_ISO_DATE_PREFIX_RE: re.Pattern[str] = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_URL_SCHEME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


class RuleFormatError(ValueError):
    """Raised when a Markdown rule file has malformed frontmatter or body."""


def _is_relative_path(path: str) -> bool:
    """Return True when ``path`` is a non-empty relative path without a drive prefix."""
    if not path or path.startswith(("/", "\\")):
        return False
    return not (len(path) >= 2 and path[1] == ":")


def _ancestor_directories(path: str) -> list[str]:
    """Return shallowest-first ancestor directories for a relative POSIX ``path``.

    Absolute and drive-prefixed paths yield no ancestors so callers only match
    their exact stored path.
    """
    if not _is_relative_path(path):
        return []
    return [
        parent.as_posix()
        for parent in reversed(PurePosixPath(path).parents)
        if parent != PurePosixPath(".")
    ]


def _binding_candidates(path: str) -> list[str]:
    """Return every stored binding key that matches ``path``."""
    candidates = [path]
    for ancestor in _ancestor_directories(path):
        candidates.append(ancestor)
        candidates.append(f"{ancestor}/")
    return candidates


def _normalize_scope_path(raw: str) -> str:
    """Normalize a hand-edited scope path to a relative POSIX form."""
    text = raw.strip().replace("\\", "/")
    if not text:
        return ""
    if _URL_SCHEME_RE.match(text):
        return text
    had_trailing_slash = text.endswith("/")
    normalized = posixpath.normpath(text)
    if normalized == ".":
        return ""
    if had_trailing_slash and normalized != "/" and not normalized.endswith("/"):
        return f"{normalized}/"
    return normalized


def _rule_binding_candidates(path: str) -> list[str]:
    """Return all normalized scope entries that overlap ``path``."""
    normalized = _normalize_scope_path(path)
    if not normalized:
        return []
    if _URL_SCHEME_RE.match(normalized):
        return [normalized]
    base = normalized.rstrip("/") if normalized != "/" else normalized
    candidates = _binding_candidates(base)
    if _is_relative_path(base):
        trailing = f"{base}/"
        if trailing not in candidates:
            candidates.append(trailing)
    return candidates


def _split_frontmatter_and_body(content: str, path: Path) -> tuple[str, str]:
    """Split a Markdown rule file into raw YAML frontmatter and verbatim body.

    Args:
        content: Full UTF-8 file text.
        path: Source file path used in error messages.

    Returns:
        ``(raw_frontmatter, raw_body)`` where ``raw_body`` preserves the exact
        characters following the closing ``---`` delimiter line.

    Raises:
        RuleFormatError: If opening or closing ``---`` delimiters are missing.
    """
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise RuleFormatError(f"{path}: missing opening '---' YAML frontmatter delimiter")
    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break
    if closing_idx is None:
        raise RuleFormatError(f"{path}: missing closing '---' YAML frontmatter delimiter")
    raw_frontmatter = "".join(lines[1:closing_idx])
    raw_body = "".join(lines[closing_idx + 1 :])
    return raw_frontmatter, raw_body


def _parse_frontmatter(raw_frontmatter: str, path: Path) -> dict[str, Any]:
    """Parse and validate YAML frontmatter lazily with PyYAML."""
    import yaml

    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        parsed = yaml.load(raw_frontmatter, Loader=loader)
    except yaml.YAMLError as exc:
        raise RuleFormatError(f"{path}: invalid YAML frontmatter: {exc}") from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise RuleFormatError(f"{path}: YAML frontmatter must be a mapping")
    return dict(parsed)


def _validate_format_version(data: dict[str, Any], path: Path) -> str:
    """Validate the ``mementic`` format version, coercing unquoted YAML floats."""
    raw_version = data.get("mementic")
    if raw_version is None:
        return RULE_FORMAT_VERSION
    if isinstance(raw_version, bool) or not isinstance(raw_version, (str, int, float)):
        raise RuleFormatError(
            f"{path}: unsupported mementic format version {raw_version!r}; "
            f"expected {RULE_FORMAT_VERSION!r} — upgrade mementic to read this rule file"
        )
    version = str(raw_version).strip()
    if version != RULE_FORMAT_VERSION:
        raise RuleFormatError(
            f"{path}: unsupported mementic format version {version!r}; "
            f"expected {RULE_FORMAT_VERSION!r} — upgrade mementic to read this rule file"
        )
    return version


def _coerce_iso_date(value: Any, *, field_name: str, path: Path) -> str:
    """Coerce string, ``datetime.date``, or ``datetime.datetime`` to ISO text."""
    if isinstance(value, datetime.datetime):
        iso = value.isoformat()
        if value.tzinfo == datetime.timezone.utc:
            return iso.replace("+00:00", "Z")
        return iso
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    raise RuleFormatError(f"{path}: '{field_name}' must be an ISO date string")


def _parse_scope(data: dict[str, Any], path: Path) -> list[str]:
    """Validate and normalize the optional ``scope`` list."""
    raw_scope = data.get("scope")
    if raw_scope is None:
        return []
    if not isinstance(raw_scope, list):
        raise RuleFormatError(f"{path}: 'scope' must be a list of paths")
    normalized: list[str] = []
    for item in raw_scope:
        if not isinstance(item, str):
            raise RuleFormatError(f"{path}: 'scope' entries must be strings")
        cleaned = _normalize_scope_path(item)
        if cleaned:
            normalized.append(cleaned)
    return list(dict.fromkeys(normalized))


def _parse_body_sections(raw_body: str, path: Path) -> tuple[str, str, str]:
    """Parse leading statement, optional ``## Why``, and optional ``## Instead``.

    ``## `` lines inside fenced code blocks (backticks or tildes) are ignored
    so Markdown examples inside rule text do not split sections.

    Args:
        raw_body: Markdown text after the frontmatter closing delimiter.
        path: Source file path used in error messages.

    Returns:
        ``(statement, why, instead)`` stripped strings.

    Raises:
        RuleFormatError: If the leading statement section is empty.
    """
    sections: dict[str, list[str]] = {"statement": [], "why": [], "instead": []}
    current = "statement"
    fence_char = ""
    fence_len = 0

    for line in raw_body.splitlines():
        if fence_char:
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            if (
                indent <= 3
                and len(stripped.rstrip()) >= fence_len
                and set(stripped.rstrip()) == {fence_char}
            ):
                fence_char = ""
                fence_len = 0
            sections[current].append(line)
            continue

        fence_match = _MARKDOWN_CODE_FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group(1)
            if not (marker[0] == "`" and "`" in line[fence_match.end() :]):
                fence_char = marker[0]
                fence_len = len(marker)
                sections[current].append(line)
                continue

        if _WHY_HEADING_RE.match(line):
            current = "why"
            continue
        if _INSTEAD_HEADING_RE.match(line):
            current = "instead"
            continue

        sections[current].append(line)

    statement = "\n".join(sections["statement"]).strip()
    if not statement:
        raise RuleFormatError(f"{path}: rule statement body cannot be empty")
    why = "\n".join(sections["why"]).strip()
    instead = "\n".join(sections["instead"]).strip()
    return statement, why, instead


def _read_utf8_text(path: Path) -> str:
    """Read UTF-8 text from ``path``, wrapping decode errors in :class:`RuleFormatError`."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise RuleFormatError(f"{path}: invalid UTF-8: {exc}") from exc


def _validate_frontmatter(
    data: dict[str, Any],
    path: Path,
) -> tuple[RuleKind, str, list[str], dict[str, Any] | None]:
    """Validate common frontmatter fields and return normalized values."""
    _validate_format_version(data, path)

    raw_kind = data.get("kind", "rule")
    if raw_kind is None:
        raw_kind = "rule"
    if not isinstance(raw_kind, str) or raw_kind not in VALID_RULE_KINDS:
        raise RuleFormatError(f"{path}: unknown kind {raw_kind!r} (expected 'rule' or 'rejected')")
    kind: RuleKind = "rejected" if raw_kind == "rejected" else "rule"

    raw_created_at = data.get("created_at")
    created_at = (
        ""
        if raw_created_at is None
        else _coerce_iso_date(raw_created_at, field_name="created_at", path=path)
    )
    scope = _parse_scope(data, path)

    raw_check = data.get("check")
    if raw_check is not None and not isinstance(raw_check, dict):
        raise RuleFormatError(f"{path}: 'check' must be a YAML mapping")
    check: dict[str, Any] | None = dict(raw_check) if isinstance(raw_check, dict) else None
    return kind, created_at, scope, check


def _parse_rule_file(path: Path, *, archived: bool) -> Rule:
    """Read and parse one Markdown rule file into a :class:`Rule`."""
    content = _read_utf8_text(path)
    raw_frontmatter, raw_body = _split_frontmatter_and_body(content, path)
    data = _parse_frontmatter(raw_frontmatter, path)
    kind, created_at, scope, check = _validate_frontmatter(data, path)

    deprecated_at: str | None = None
    deprecated_reason: str | None = None
    if archived:
        raw_dep_at = data.get("deprecated_at")
        if raw_dep_at is not None:
            deprecated_at = _coerce_iso_date(raw_dep_at, field_name="deprecated_at", path=path)
        raw_dep_reason = data.get("deprecated_reason")
        if raw_dep_reason is not None:
            if not isinstance(raw_dep_reason, str):
                raise RuleFormatError(f"{path}: 'deprecated_reason' must be a string")
            deprecated_reason = raw_dep_reason

    statement, why, instead = _parse_body_sections(raw_body, path)
    return Rule(
        id=path.stem,
        kind=kind,
        statement=statement,
        why=why,
        instead=instead,
        created_at=created_at,
        scope=scope,
        check=check,
        archived=archived,
        deprecated_at=deprecated_at,
        deprecated_reason=deprecated_reason,
    )


def _dump_yaml_field(key: str, value: Any) -> str:
    """Serialize one YAML mapping field using lazy PyYAML import."""
    import yaml

    return yaml.safe_dump(
        {key: value},
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).rstrip("\n")


def _format_frontmatter(data: dict[str, Any]) -> str:
    """Format rule frontmatter with ``mementic`` first and quoted timestamps."""
    lines: list[str] = [f"mementic: {json.dumps(RULE_FORMAT_VERSION, ensure_ascii=False)}"]
    kind = "rule" if data.get("kind") is None else data["kind"]
    lines.append(f"kind: {kind}")

    created_at = data.get("created_at")
    if created_at is not None and created_at != "":
        lines.append(f"created_at: {json.dumps(str(created_at), ensure_ascii=False)}")

    scope = data.get("scope")
    if scope:
        lines.append(_dump_yaml_field("scope", list(scope)))

    check = data.get("check")
    if check is not None:
        lines.append(_dump_yaml_field("check", check))

    deprecated_at = data.get("deprecated_at")
    if deprecated_at is not None and deprecated_at != "":
        lines.append(f"deprecated_at: {json.dumps(str(deprecated_at), ensure_ascii=False)}")

    deprecated_reason = data.get("deprecated_reason")
    if deprecated_reason is not None and deprecated_reason != "":
        lines.append(_dump_yaml_field("deprecated_reason", deprecated_reason))

    known_keys = {
        "mementic",
        "kind",
        "created_at",
        "scope",
        "check",
        "deprecated_at",
        "deprecated_reason",
        "id",
        "status",
    }
    for key, value in data.items():
        if key not in known_keys and value is not None:
            lines.append(_dump_yaml_field(key, value))

    return "\n".join(lines)


def _format_rule_markdown(rule: Rule) -> str:
    """Serialize a :class:`Rule` to UTF-8 Markdown with YAML frontmatter."""
    fm_data: dict[str, Any] = {
        "mementic": RULE_FORMAT_VERSION,
        "kind": rule.kind,
        "created_at": rule.created_at,
    }
    if rule.scope:
        fm_data["scope"] = list(rule.scope)
    if rule.check is not None:
        fm_data["check"] = rule.check
    if rule.archived:
        if rule.deprecated_at:
            fm_data["deprecated_at"] = rule.deprecated_at
        if rule.deprecated_reason:
            fm_data["deprecated_reason"] = rule.deprecated_reason

    frontmatter = _format_frontmatter(fm_data)
    body_parts = [rule.statement.strip()]
    if rule.why.strip():
        body_parts.append(f"## Why\n{rule.why.strip()}")
    if rule.instead.strip():
        body_parts.append(f"## Instead\n{rule.instead.strip()}")
    body = "\n\n".join(body_parts)
    return f"---\n{frontmatter}\n---\n{body}\n"


def _current_umask() -> int:
    """Return the process umask without permanently changing it."""
    current = os.umask(0)
    os.umask(current)
    return current


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text to ``path`` via a temp file in the same dir.

    Preserves the mode of an existing target file, or applies the process umask
    for newly created files so rules are not locked to ``0600`` on POSIX.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        try:
            mode = path.stat().st_mode
        except FileNotFoundError:
            mode = 0o666 & ~_current_umask()
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _next_archive_path(archive_dir: Path, slug: str, deprecated_at: str) -> Path:
    """Return a non-colliding archive file path for ``slug``."""
    date_match = _ISO_DATE_PREFIX_RE.match(deprecated_at.strip())
    prefix = f"{slug}-{date_match.group(1)}" if date_match is not None else slug
    candidates = itertools.chain(
        [archive_dir / f"{slug}.md"],
        [archive_dir / f"{prefix}.md"] if date_match is not None else [],
        (archive_dir / f"{prefix}-{n}.md" for n in itertools.count(2)),
    )
    return next(path for path in candidates if not path.exists())


class RuleStore:
    """Plain-text Markdown store for active and archived rules.

    Active rules live in ``rules_dir/<slug>.md`` and deprecated rules live in
    ``archive_dir/<slug>.md``. Read methods never create directories or mutate
    files on disk.
    """

    def __init__(self, rules_dir: Path, archive_dir: Path) -> None:
        """Initialize the store with active and archive directory paths.

        Args:
            rules_dir: Directory containing active rule Markdown files.
            archive_dir: Directory containing archived rule Markdown files.
        """
        self._rules_dir = Path(rules_dir)
        self._archive_dir = Path(archive_dir)

    def close(self) -> None:
        """No-op close for context-manager support."""

    def __enter__(self) -> RuleStore:
        """Return this store for use as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the store when exiting a ``with`` block."""
        self.close()

    def list_rules(
        self,
        *,
        archived: bool = False,
        kind: RuleKind | None = None,
    ) -> list[Rule]:
        """List active or archived rules ordered by ``(created_at, id)``.

        Args:
            archived: When ``True``, read from ``archive_dir``; otherwise read
                from ``rules_dir``.
            kind: Optional filter (``"rule"`` or ``"rejected"``).

        Returns:
            Parsed :class:`Rule` objects matching the filter.

        Raises:
            RuleFormatError: If any Markdown file in the directory is malformed.
        """
        directory = self._archive_dir if archived else self._rules_dir
        if not directory.is_dir():
            return []
        rules: list[Rule] = []
        for path in sorted(directory.glob("*.md")):
            if not path.is_file():
                continue
            rule = _parse_rule_file(path, archived=archived)
            if kind is None or rule.kind == kind:
                rules.append(rule)
        rules.sort(key=lambda rule: (rule.created_at, rule.id))
        return rules

    def get_rule(self, rule_id: str, *, include_archived: bool = True) -> Rule | None:
        """Load one rule by slug ID from active rules (or archive).

        Args:
            rule_id: Rule slug (filename stem without ``.md``).
            include_archived: When ``True``, fall back to ``archive_dir`` if no
                active file exists.

        Returns:
            The parsed :class:`Rule`, or ``None`` if not found.

        Raises:
            RuleFormatError: If the matching file is malformed.
        """
        active_path = self._rules_dir / f"{rule_id}.md"
        if active_path.is_file():
            return _parse_rule_file(active_path, archived=False)
        if include_archived:
            archived_path = self._archive_dir / f"{rule_id}.md"
            if archived_path.is_file():
                return _parse_rule_file(archived_path, archived=True)
        return None

    def has_archived_slug(self, slug: str) -> bool:
        """Return ``True`` if ``slug`` or a disambiguated archive variant exists.

        Matches ``<slug>.md`` as well as date-disambiguated collision filenames
        ``<slug>-YYYY-MM-DD.md`` and ``<slug>-YYYY-MM-DD-N.md``.

        Args:
            slug: Rule slug to check.

        Returns:
            ``True`` when a matching archived file exists.
        """
        if not self._archive_dir.is_dir():
            return False
        if (self._archive_dir / f"{slug}.md").is_file():
            return True
        variant_re = re.compile(rf"^{re.escape(slug)}-\d{{4}}-\d{{2}}-\d{{2}}(?:-\d+)?$")
        return any(
            entry.is_file() and variant_re.match(entry.stem) is not None
            for entry in self._archive_dir.glob(f"{slug}-*.md")
        )

    def write_rule(self, rule: Rule, *, overwrite: bool = False) -> Path:
        """Atomically write ``rule`` to disk as UTF-8 Markdown.

        Args:
            rule: Rule model to serialize.
            overwrite: When ``False``, refuse to overwrite an existing file.

        Returns:
            Path to the written Markdown file.

        Raises:
            ValueError: If the rule already exists (when ``overwrite=False``),
                ``rule.kind`` is invalid, or ``rule.statement`` is empty.
        """
        if rule.kind not in VALID_RULE_KINDS:
            raise ValueError(f"Unknown rule kind {rule.kind!r}; expected 'rule' or 'rejected'")
        if not rule.statement.strip():
            raise ValueError(f"Rule '{rule.id}' statement cannot be empty")
        target_dir = self._archive_dir if rule.archived else self._rules_dir
        target_path = target_dir / f"{rule.id}.md"
        if not overwrite and target_path.exists():
            raise ValueError(f"Rule '{rule.id}' already exists at {target_path}")
        content = _format_rule_markdown(rule)
        _atomic_write_text(target_path, content)
        return target_path

    def archive_rule(
        self,
        rule_id: str,
        *,
        deprecated_at: str,
        reason: str | None = None,
    ) -> Path:
        """Move an active rule to ``archive_dir``, preserving its body verbatim.

        Updates only the YAML frontmatter (adding ``deprecated_at`` and
        optional ``deprecated_reason``), disambiguates archive filename
        collisions rather than overwriting, and removes the active file after
        the archive file is atomically written.

        Args:
            rule_id: Active rule slug to archive.
            deprecated_at: ISO 8601 deprecation date or timestamp.
            reason: Optional human-readable deprecation reason.

        Returns:
            Path to the newly written archive file.

        Raises:
            FileNotFoundError: If no active rule exists for ``rule_id``.
            RuleFormatError: If the active rule file is malformed.
        """
        source_path = self._rules_dir / f"{rule_id}.md"
        if not source_path.is_file():
            raise FileNotFoundError(f"Active rule '{rule_id}' not found at {source_path}")
        raw_content = _read_utf8_text(source_path)
        raw_frontmatter, raw_body = _split_frontmatter_and_body(raw_content, source_path)
        data = _parse_frontmatter(raw_frontmatter, source_path)
        kind, created_at, _scope, _check = _validate_frontmatter(data, source_path)
        _parse_body_sections(raw_body, source_path)

        data["kind"] = kind
        if created_at:
            data["created_at"] = created_at
        data["deprecated_at"] = deprecated_at
        if reason:
            data["deprecated_reason"] = reason
        else:
            data.pop("deprecated_reason", None)

        updated_frontmatter = _format_frontmatter(data)
        archived_content = f"---\n{updated_frontmatter}\n---\n{raw_body}"
        target_path = _next_archive_path(self._archive_dir, rule_id, deprecated_at)
        _atomic_write_text(target_path, archived_content)
        source_path.unlink()
        return target_path

    def get_rules_for_path(self, path: str, *, prefix: bool = False) -> list[Rule]:
        """Return active rules whose normalized scope overlaps ``path``.

        Args:
            path: Relative POSIX query path.
            prefix: When ``True``, match scopes starting with ``path`` instead
                of anchored directory/exact equality.

        Returns:
            Matching active rules ordered by ``(created_at, id)``.
        """
        normalized_query = _normalize_scope_path(path)
        if not normalized_query:
            return []
        active_rules = self.list_rules(archived=False)
        if prefix:
            return [
                rule
                for rule in active_rules
                if any(scope_path.startswith(normalized_query) for scope_path in rule.scope)
            ]
        candidates = set(_rule_binding_candidates(normalized_query))
        return [
            rule
            for rule in active_rules
            if any(scope_path in candidates for scope_path in rule.scope)
        ]

    def get_rules_for_paths(
        self,
        paths: Sequence[str],
        *,
        rules: Sequence[Rule] | None = None,
    ) -> tuple[list[tuple[Rule, list[str]]], list[str]]:
        """Return active rules matching any of ``paths`` and any unmatched paths.

        Args:
            paths: Sequence of query paths. Duplicates collapse in input order.
            rules: Optional preloaded active rules to match against instead of
                re-scanning ``rules_dir``.

        Returns:
            ``(matched, unmatched)`` where ``matched`` is a list of
            ``(rule, matched_query_paths)`` pairs in ``(created_at, id)`` order
            and ``unmatched`` lists query paths that matched zero active rules.
        """
        unique_paths = list(dict.fromkeys(paths))
        if not unique_paths:
            return [], []

        queries_by_binding: dict[str, set[str]] = {}
        input_order = {path: idx for idx, path in enumerate(unique_paths)}
        for query_path in unique_paths:
            for binding in _rule_binding_candidates(query_path):
                queries_by_binding.setdefault(binding, set()).add(query_path)

        matched_pairs: list[tuple[Rule, list[str]]] = []
        all_matched_queries: set[str] = set()
        candidate_rules = self.list_rules(archived=False) if rules is None else rules
        for rule in candidate_rules:
            hit_queries: set[str] = set()
            for scope_path in rule.scope:
                if scope_path in queries_by_binding:
                    hit_queries.update(queries_by_binding[scope_path])
            if hit_queries:
                ordered_hits = sorted(hit_queries, key=input_order.__getitem__)
                matched_pairs.append((rule, ordered_hits))
                all_matched_queries.update(hit_queries)

        unmatched = [path for path in unique_paths if path not in all_matched_queries]
        return matched_pairs, unmatched

    def get_pathless_rules(self) -> list[Rule]:
        """Return active rules that have no ``scope`` paths."""
        return [rule for rule in self.list_rules(archived=False) if not rule.scope]

    def stats(self) -> dict[str, int]:
        """Return counts of active rules, rejected rules, scoped paths, and archived rules."""
        active = self.list_rules(archived=False)
        archived = self.list_rules(archived=True)
        distinct_scopes = {scope_path for rule in active for scope_path in rule.scope}
        return {
            "rules": sum(1 for rule in active if rule.kind == "rule"),
            "rejected": sum(1 for rule in active if rule.kind == "rejected"),
            "scoped_paths": len(distinct_scopes),
            "archived": len(archived),
        }
