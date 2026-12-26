"""Project path constants and Git-bounded rules store resolution for mementic.

Inside a Git repository, read/write commands walk upward from the process
working directory to the nearest ancestor owning ``.mementic/rules/``,
stopping at the ``.git`` boundary (file or directory). Outside a Git repository
or during ``mementic init``, resolution stays strictly CWD-local. Entity paths
are stored relative to ``base_dir`` while CLI path arguments are resolved from
``cwd``. Ancestors of an entity-path input are inspected to refuse paths owned
by another directory's store.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

MEMORY_DIR_NAME: str = ".mementic"
RULES_DIR_NAME: str = "rules"
ARCHIVE_DIR_NAME: str = "archive"

_SOURCE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".c",
        ".cc",
        ".cfg",
        ".clj",
        ".cljs",
        ".cmake",
        ".conf",
        ".cpp",
        ".cs",
        ".css",
        ".cxx",
        ".dart",
        ".ex",
        ".exs",
        ".fish",
        ".fs",
        ".go",
        ".gradle",
        ".groovy",
        ".h",
        ".hh",
        ".hpp",
        ".hrl",
        ".htm",
        ".html",
        ".hxx",
        ".ini",
        ".java",
        ".jl",
        ".js",
        ".json",
        ".json5",
        ".jsonc",
        ".jsx",
        ".kt",
        ".kts",
        ".less",
        ".lua",
        ".m",
        ".md",
        ".mdx",
        ".mjs",
        ".mm",
        ".php",
        ".pl",
        ".pm",
        ".ps1",
        ".py",
        ".pyi",
        ".pyx",
        ".r",
        ".rb",
        ".rs",
        ".rst",
        ".sass",
        ".scala",
        ".scss",
        ".sh",
        ".sql",
        ".svelte",
        ".swift",
        ".toml",
        ".ts",
        ".tsx",
        ".txt",
        ".vue",
        ".xml",
        ".yaml",
        ".yml",
        ".zsh",
    }
)
_LINE_SUFFIX = re.compile(r":\d+(?::\d+)?$")
_DOUBLE_COLON_SYMBOL = re.compile(r"::[A-Za-z_][\w.]*$")
_SINGLE_COLON_SYMBOL = re.compile(r":[A-Za-z_][\w.]*$")
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_WINDOWS_DRIVE_RELATIVE = re.compile(r"^[A-Za-z]:[^\\/]")
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def resolve_base_dir() -> Path:
    """Return the resolved process working directory.

    Returns:
        The resolved process working directory.
    """
    return Path.cwd().resolve()


def _find_git_root(cwd: Path) -> Path | None:
    """Return the nearest ancestor (or ``cwd``) containing ``.git``.

    Checks ``(candidate / ".git").exists()`` so both normal repositories
    (``.git`` directory) and linked Git worktrees (``.git`` file) act as a
    repository boundary.
    """
    for candidate in (cwd, *cwd.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _discover_store_root(cwd: Path) -> Path:
    """Return the nearest rules-store owner up to the enclosing Git root.

    Outside any Git repository, returns ``cwd`` without walking upward. Inside
    a Git repository, walks upward from ``cwd`` to the first ancestor owning
    ``.mementic/rules/``, stopping at the ``.git`` boundary. Falls back to
    ``cwd`` when no store exists within the repository.
    """
    git_root = _find_git_root(cwd)
    if git_root is None:
        return cwd
    for candidate in (cwd, *cwd.parents):
        if rules_dir(candidate).is_dir():
            return candidate
        if candidate == git_root:
            break
    return cwd


def clean_entity_path(raw: str) -> str:
    """Strip symbol and position qualifiers from a path reference.

    Accepted suffixes are ``::symbol``, ``:line``, ``:line:column``, and
    ``:symbol`` when the prefix ends in a known source-file extension. A
    reference may carry a position and a symbol together, so these suffixes
    are stripped in either order. The extension guard preserves legitimate
    POSIX filenames containing a colon. Windows drive prefixes (``C:\\``,
    ``C:/``, ``C:relative``) are preserved.

    Args:
        raw: Path reference supplied by a user or agent.

    Returns:
        The path without its symbol and position suffixes.
    """
    path = raw.strip()
    while True:
        stripped = _strip_qualifiers_once(path)
        if stripped == path:
            return path
        path = stripped


def _strip_qualifiers_once(path: str) -> str:
    """Strip at most one position and one symbol suffix from ``path``.

    One pass is not enough for every ordering: ``a.py:42::handler`` only
    exposes its position once the symbol is gone, so the caller repeats the
    pass until the reference stops shrinking.
    """
    path = _LINE_SUFFIX.sub("", path)
    path = _DOUBLE_COLON_SYMBOL.sub("", path)
    match = _SINGLE_COLON_SYMBOL.search(path)
    if match is not None and _looks_like_source_path(path[: match.start()]):
        path = path[: match.start()]
    return path


def _looks_like_source_path(prefix: str) -> bool:
    """Return True when ``prefix`` ends in a known source-file extension."""
    return Path(prefix).suffix.lower() in _SOURCE_EXTENSIONS


def has_uri_scheme(raw: str) -> bool:
    """Return True when ``raw`` starts with a URI scheme such as ``https://``."""
    return _URL.match(raw) is not None


def resolve_store_path(
    base_dir: Path,
    raw: str,
    *,
    input_dir: Path | None = None,
) -> str:
    """Resolve a path reference relative to a rules store's ``base_dir``.

    Args:
        base_dir: Directory that owns the rules store.
        raw: Path reference, optionally with a symbol or position suffix.
        input_dir: Optional directory relative ``raw`` inputs originate from.
            Defaults to ``base_dir``.

    Returns:
        A relative POSIX path under ``base_dir`` when possible, otherwise an
        absolute POSIX path (or the cleaned reference for URIs / drive-relative
        Windows paths).

    Raises:
        ForeignGraphPathError: When the path belongs to another directory's store.
        ValueError: When a Windows drive-absolute path is used on POSIX.
    """
    cleaned = clean_entity_path(raw)
    if has_uri_scheme(cleaned) or _WINDOWS_DRIVE_RELATIVE.match(cleaned):
        return cleaned
    if os.name != "nt" and _WINDOWS_DRIVE.match(cleaned):
        raise ValueError(f"Windows drive-prefixed path is not portable on this platform: {raw}")

    anchor = input_dir if input_dir is not None else base_dir
    absolute = Path(os.path.normpath(str(anchor / cleaned)))
    owner = _owning_graph_dir(absolute, base_dir)
    if owner is not None:
        raise ForeignGraphPathError(owner, absolute, anchor)
    return display_path(absolute, base_dir)


def memory_dir(base_dir: Path) -> Path:
    """Return the memory directory under ``base_dir``.

    Args:
        base_dir: Directory that owns the rules store.

    Returns:
        Path to the ``.mementic`` directory.
    """
    return base_dir / MEMORY_DIR_NAME


def rules_dir(base_dir: Path) -> Path:
    """Return the active rules directory under ``base_dir``.

    Args:
        base_dir: Directory that owns the rules store.

    Returns:
        Path to ``rules`` inside the memory directory.
    """
    return memory_dir(base_dir) / RULES_DIR_NAME


def archive_dir(base_dir: Path) -> Path:
    """Return the archived rules directory under ``base_dir``.

    Args:
        base_dir: Directory that owns the rules store.

    Returns:
        Path to ``archive`` inside the memory directory.
    """
    return memory_dir(base_dir) / ARCHIVE_DIR_NAME


def display_path(path: Path, base_dir: Path) -> str:
    """Return ``path`` as it should appear in CLI output.

    Paths under ``base_dir`` are shown relative to it with ``/`` separators, so
    the output does not leak the machine's directory layout. Paths outside the
    project keep their absolute form rather than escaping the project with
    ``..`` segments.

    Args:
        path: Path to render.
        base_dir: Directory the graph and entity paths anchor at.

    Returns:
        A project-relative path when possible, otherwise an absolute path.
    """
    try:
        return path.relative_to(base_dir).as_posix()
    except ValueError:
        return path.as_posix()


def _cwd_relative_display(path: Path, base_dir: Path) -> str:
    """Return ``path`` relative to ``base_dir``, keeping ``..`` segments.

    Unlike :func:`display_path`, a path outside ``base_dir`` is rendered as a
    relative reference such as ``../repo-b`` rather than an absolute path, so
    the refusal message names a directory the user can reach from here.

    Args:
        path: Path to render.
        base_dir: Directory to render relative to.

    Returns:
        A POSIX-relative path, or the absolute POSIX path when the two paths
        sit on different Windows drives and no relative form exists.
    """
    try:
        return Path(os.path.relpath(path, base_dir)).as_posix()
    except ValueError:
        return path.as_posix()


def _resolved_for_compare(path: Path) -> Path:
    """Return ``path`` with symlinks resolved for the ownership comparison.

    ``resolve_base_dir`` returns a resolved directory, while a target is only
    normalized when it is canonicalized. Resolving both sides of the ownership
    check prevents a path reached through a symlink alias -- ``/tmp`` links to
    ``/private/tmp`` on macOS, and project directories are sometimes symlinked
    -- from being mistaken for a foreign graph that is really the current one.
    The original lexical path is still used for existence checks and for the
    returned key; only the stop condition compares resolved paths. ``path`` is
    returned unchanged when resolution fails, for example on a symlink loop.

    Args:
        path: Path to resolve.

    Returns:
        The resolved path, or ``path`` when it cannot be resolved.
    """
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


def _owning_graph_dir(absolute: Path, base_dir: Path) -> Path | None:
    """Return the nearest directory around ``absolute`` that owns a rules store.

    The walk starts at the target itself, so a directory input is checked as a
    directory, and moves to its parents up to the filesystem root. The nearest
    directory whose ``.mementic/rules/`` directory exists owns the path, and it
    is the current store only when it is ``base_dir`` itself. A path owned by
    any other store -- a sibling, a nested store, or a store in an ancestor of
    ``base_dir`` -- is foreign. A path that no directory owns is left alone. An
    empty ``.mementic`` directory without ``rules/`` does not own anything.

    Args:
        absolute: Normalized absolute target path; the target need not exist.
        base_dir: Directory that owns the current invocation's store.

    Returns:
        The nearest directory whose ``.mementic/rules/`` exists and is not
        ``base_dir``, or ``None`` when no other directory on the path owns a
        store.
    """
    resolved_base = _resolved_for_compare(base_dir)
    candidate = absolute
    while True:
        resolved_candidate = _resolved_for_compare(candidate)
        if resolved_candidate == resolved_base:
            return None
        if rules_dir(candidate).is_dir():
            return candidate
        parent = candidate.parent
        if parent == candidate:
            return None
        candidate = parent


class ForeignGraphPathError(ValueError):
    """A path input belongs to another directory's graph.

    The message names the owning graph and the command to run from there.
    Existing CLI handlers catch ``ValueError`` and print the message to stderr
    with exit code 1, so refusing never writes to either graph.

    Attributes:
        owning_dir: Absolute directory that contains ``.mementic/rules/``.
        relative_path: POSIX path of the target relative to ``owning_dir``.
    """

    owning_dir: Path
    relative_path: str

    def __init__(self, owning_dir: Path, target: Path, display_base: Path) -> None:
        """Build the refusal message for a target owned by another store.

        Args:
            owning_dir: Absolute directory that owns the target's store.
            target: Normalized absolute target path.
            display_base: Directory used to render relative paths in the error
                message (the caller's CWD when available, else ``base_dir``).
        """
        self.owning_dir = owning_dir
        self.relative_path = target.relative_to(owning_dir).as_posix()
        owner_display = _cwd_relative_display(owning_dir, display_base)
        target_display = _cwd_relative_display(target, display_base)
        message = (
            f"{target_display} belongs to the rules store at {owner_display}.\n"
            f"Run: cd {owner_display}; mementic query file {self.relative_path}"
        )
        super().__init__(message)


class ProjectPaths:
    """Resolved paths for one CLI invocation.

    ``base_dir`` anchors entity paths, ``store_root`` owns the memory
    directory, and ``cwd`` records the process working directory where CLI
    path inputs originate.
    """

    def __init__(
        self,
        *,
        base_dir: Path,
        store_root: Path,
        cwd: Path | None = None,
    ) -> None:
        """Initialize resolved paths, defaulting ``cwd`` to ``base_dir``."""
        self._base_dir = base_dir
        self._store_root = store_root
        self._cwd = base_dir if cwd is None else cwd
        self._exists_cache: dict[str, bool] = {}

    @property
    def base_dir(self) -> Path:
        """Return the directory that anchors store-relative paths."""
        return self._base_dir

    @property
    def store_root(self) -> Path:
        """Return the directory that owns ``.mementic/``."""
        return self._store_root

    @property
    def cwd(self) -> Path:
        """Return the process working directory for CLI path inputs."""
        return self._cwd

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ProjectPaths):
            return NotImplemented
        return (
            self._base_dir == other._base_dir
            and self._store_root == other._store_root
            and self._cwd == other._cwd
        )

    def __repr__(self) -> str:
        return (
            f"ProjectPaths(base_dir={self._base_dir!r}, "
            f"store_root={self._store_root!r}, cwd={self._cwd!r})"
        )

    @classmethod
    def from_cwd(cls, *, walk_up: bool = True) -> ProjectPaths:
        """Resolve paths from the process working directory.

        Args:
            walk_up: When True, walk upward inside an enclosing Git repo to
                find the nearest ``.mementic/rules/`` directory. Pass False for
                ``mementic init`` so stores always initialize in CWD.
        """
        cwd = resolve_base_dir()
        base = _discover_store_root(cwd) if walk_up else cwd
        return cls(base_dir=base, store_root=base, cwd=cwd)

    @property
    def memory_path(self) -> Path:
        """Return the memory directory under the store root."""
        return memory_dir(self.store_root)

    @property
    def rules_dir(self) -> Path:
        """Return the active rules directory under the store root."""
        return rules_dir(self.store_root)

    @property
    def archive_dir(self) -> Path:
        """Return the archived rules directory under the store root."""
        return archive_dir(self.store_root)

    @property
    def agents_md(self) -> Path:
        """Return the AGENTS.md path under the entity-path anchor."""
        return self.base_dir / "AGENTS.md"

    def entity_path(self, stored: str) -> Path:
        """Resolve a stored entity path against ``base_dir``.

        Absolute stored paths are returned unchanged.
        """
        path = Path(stored)
        return path if path.is_absolute() else self.base_dir / path

    def entity_exists(self, stored: str) -> bool:
        """Return True when a stored entity path exists on disk.

        Results are cached for the lifetime of one invocation; the CLI never
        mutates the work tree mid-command, and context packs check the same
        paths across decisions and constraints.
        """
        if stored in self._exists_cache:
            return self._exists_cache[stored]
        exists = self.entity_path(stored).exists()
        self._exists_cache[stored] = exists
        return exists

    def resolve_store_path(self, raw: str) -> str:
        """Return ``raw`` resolved relative to ``base_dir``."""
        return resolve_store_path(self.base_dir, raw)

    def canonical_cli_path(self, raw: str) -> str:
        """Return CLI input ``raw`` resolved from ``cwd`` relative to ``base_dir``."""
        return resolve_store_path(self.base_dir, raw, input_dir=self.cwd)
