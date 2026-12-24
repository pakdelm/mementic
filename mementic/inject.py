"""Enforcement section sync for AGENTS.md, bundled skills, and memory-directory hygiene.

The mementic enforcement block is marker-wrapped and synced into AGENTS.md:
created when absent, replaced in place when present, and everything outside
the section is preserved byte-for-byte. Re-running sync with a newer
template upgrades the section in existing files. Bundled Agent Skills are
discovered from package resources and synced atomically into target skill
directories.

Writes go through a temporary file in the same directory and ``os.replace``,
so a failed write cannot leave a half-written file. Read-only targets return a
warning instead of a traceback.
"""

from __future__ import annotations

import importlib.resources
import os
import tempfile
from importlib.resources.abc import Traversable
from pathlib import Path

from mementic.git import is_git_work_tree
from mementic.paths import MEMORY_DIR_NAME

START_MARKER = "<!-- mementic:start -->"
END_MARKER = "<!-- mementic:end -->"
SKILL_FILENAME: str = "SKILL.md"
GITIGNORE_MEMORY_DIR_HINT: str = (
    ".gitignore ignores .mementic/; remove '.mementic/' from .gitignore "
    "so rules are tracked in Git."
)


def load_template() -> str:
    """Load the enforcement template from package resources."""
    ref = importlib.resources.files("mementic") / "templates" / "enforcement.md"
    return ref.read_text(encoding="utf-8")


def _rendered_block() -> str:
    """The marker-wrapped enforcement block without a trailing newline."""
    return load_template().strip()


def _current_umask() -> int:
    """Return the process umask without permanently changing it."""
    current = os.umask(0)
    os.umask(current)
    return current


def _read_text_preserving_newlines(path: Path) -> str:
    """Read UTF-8 text without translating line endings.

    ``surrogateescape`` keeps bytes that are not valid UTF-8 intact, so a
    rewrite round-trips the original file instead of raising.
    """
    with path.open("r", encoding="utf-8", errors="surrogateescape", newline="") as handle:
        return handle.read()


def _write_text_atomic(path: Path, content: str) -> None:
    """Write text through a temporary file in the same directory.

    ``os.replace`` swaps the finished file into place, and a failed write
    removes the temporary file. Line endings and invalid UTF-8 bytes are
    preserved, and an existing target keeps its mode.
    """
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        try:
            mode = path.stat().st_mode
        except FileNotFoundError:
            mode = 0o666 & ~_current_umask()
        os.chmod(tmp_name, mode)
        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
            errors="surrogateescape",
            newline="",
        ) as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _ignore_pattern(line: str) -> str | None:
    """Return the path a non-negated ignore line covers, if any.

    Leading ``**/`` and trailing ``/**`` or ``/*`` are removed, so
    ``/.mementic/``, ``.mementic``, and ``.mementic/**`` all compare equal.
    """
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "!")):
        return None
    pattern = stripped
    while pattern.startswith("**/"):
        pattern = pattern[3:]
    pattern = pattern.strip("/")
    for suffix in ("/**", "/*"):
        if pattern.endswith(suffix):
            pattern = pattern[: -len(suffix)]
            break
    return pattern.rstrip("/")


def is_memory_dir_gitignored(base_dir: Path) -> bool:
    """Return ``True`` when ``base_dir / '.gitignore'`` ignores ``.mementic/``.

    Read-only: never creates or modifies ``.gitignore``. Returns ``False`` when
    ``.gitignore`` does not exist, cannot be read, or only ignores sub-paths
    such as ``/.mementic/graph.db*``.

    Args:
        base_dir: Directory that owns ``.mementic/``.

    Returns:
        ``True`` if an active ignore rule covers ``.mementic/``.
    """
    gitignore = base_dir / ".gitignore"
    if not gitignore.is_file():
        return False
    try:
        content = _read_text_preserving_newlines(gitignore)
    except OSError:
        return False
    return any(_ignore_pattern(line) == MEMORY_DIR_NAME for line in content.splitlines())


def sync_gitignore(base_dir: Path, *, label: str | None = None) -> str | None:
    """Ensure the memory directory is ignored by Git.

    Does nothing outside a Git work tree or when the entry already exists.
    Returns a status or warning message in the other cases.

    Args:
        base_dir: Directory that owns ``.mementic/``.
        label: Path to show in the status message. Defaults to the full path.

    Returns:
        A status message when the file changed or could not be written, and
        ``None`` when the directory is not a Git work tree or the entry is
        already present.
    """
    if not is_git_work_tree(base_dir):
        return None

    gitignore = base_dir / ".gitignore"
    entry = f"{MEMORY_DIR_NAME}/"
    shown = label or str(gitignore)

    try:
        content = _read_text_preserving_newlines(gitignore) if gitignore.exists() else ""
    except OSError as exc:
        return f"Warning: could not read {shown}: {exc}. Add '{entry}' manually."

    if any(_ignore_pattern(line) == MEMORY_DIR_NAME for line in content.splitlines()):
        return None

    newline = "\r\n" if "\r\n" in content else "\n"
    separator = ""
    if content:
        separator = newline if content.endswith("\n") else newline * 2

    try:
        _write_text_atomic(gitignore, f"{content}{separator}{entry}{newline}")
    except OSError as exc:
        return f"Warning: could not write {shown}: {exc}. Add '{entry}' manually."

    return f"Added {entry} to {shown}."


def sync_enforcement(agents_md_path: Path, *, label: str | None = None) -> str:
    """Create or replace the mementic enforcement section in AGENTS.md.

    A marker-wrapped section is replaced between its markers; otherwise the
    block is appended, creating the file when missing. Content outside the
    section is preserved byte-for-byte.

    Args:
        agents_md_path: Path to AGENTS.md.
        label: Path to show in the status message. Defaults to ``agents_md_path``
            so callers can print a project-relative form.

    Returns:
        Status message describing the action taken, or a warning when the
        file cannot be read or written.
    """
    block = _rendered_block()
    shown = label or str(agents_md_path)

    try:
        if not agents_md_path.exists():
            _write_text_atomic(agents_md_path, f"{block}\n")
            return f"Created {shown} with enforcement block."

        content = _read_text_preserving_newlines(agents_md_path)
        newline = "\r\n" if "\r\n" in content else "\n"
        section = block.replace("\n", newline) if newline != "\n" else block

        if START_MARKER in content:
            if END_MARKER not in content:
                return (
                    f"Warning: mementic start marker without end marker in "
                    f"{shown}; manual fix required, no changes written."
                )
            head, _, tail = content.partition(START_MARKER)
            _, _, tail = tail.partition(END_MARKER)
            new_content = f"{head}{section}{tail}"
            if new_content == content:
                return f"Enforcement section already up to date in {shown}."
            _write_text_atomic(agents_md_path, new_content)
            return f"Updated enforcement section in {shown}."

        if content and not content.endswith(newline * 2):
            separator = newline if content.endswith(newline) else newline * 2
            new_content = f"{content}{separator}{section}{newline}"
        else:
            new_content = f"{content}{section}{newline}"
        _write_text_atomic(agents_md_path, new_content)
        return f"Appended enforcement block to {shown}."
    except OSError as exc:
        return f"Warning: could not update {shown}: {exc}. Check file permissions."


def _skills_root() -> Traversable:
    """Return the package resource directory holding bundled skills."""
    return importlib.resources.files("mementic") / "templates" / "skills"


def list_bundled_skills() -> list[str]:
    """Discover bundled skills shipped as package resources.

    Returns:
        Sorted skill names for bundled directories containing ``SKILL.md``.
    """
    root = _skills_root()
    if not root.is_dir():
        return []
    return sorted(
        entry.name
        for entry in root.iterdir()
        if entry.is_dir() and (entry / SKILL_FILENAME).is_file()
    )


def _read_skill_text(name: str) -> str:
    """Read a validated bundled skill resource normalized to LF line endings."""
    ref = _skills_root() / name / SKILL_FILENAME
    return ref.read_text(encoding="utf-8").replace("\r\n", "\n")


def load_skill(name: str) -> str:
    """Load a bundled skill's markdown text from package resources.

    Args:
        name: Bundled skill directory name (for example ``mementic-extract``).

    Returns:
        UTF-8 skill text normalized to LF line endings.

    Raises:
        KeyError: If ``name`` is not a bundled skill.
    """
    if name not in list_bundled_skills():
        raise KeyError(name)
    return _read_skill_text(name)


def sync_skills(skills_dir: Path, *, label: str | None = None) -> list[str]:
    """Install or update all bundled skills inside ``skills_dir``.

    Each bundled skill is written atomically to ``<skills_dir>/<name>/SKILL.md``.
    Existing files are compared after normalizing line endings so CRLF checkouts
    are not treated as drift, and CRLF endings are preserved on updates. Sibling
    directories and extra files inside each skill directory are left untouched.

    Args:
        skills_dir: Target directory that holds per-skill subdirectories.
        label: Optional display prefix used in returned status messages.

    Returns:
        One status or warning message per bundled skill, in sorted skill order.
    """
    messages: list[str] = []
    prefix = label.rstrip("/") if label else None

    for name in list_bundled_skills():
        target = skills_dir / name / SKILL_FILENAME
        shown = f"{prefix}/{name}/{SKILL_FILENAME}" if prefix is not None else str(target)
        canonical = _read_skill_text(name)

        try:
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                _write_text_atomic(target, canonical)
                messages.append(f"Installed {shown}.")
                continue

            existing = _read_text_preserving_newlines(target)
            if existing.replace("\r\n", "\n") == canonical:
                messages.append(f"Already up to date: {shown}.")
                continue

            newline = "\r\n" if "\r\n" in existing else "\n"
            rendered = canonical.replace("\n", newline) if newline != "\n" else canonical
            _write_text_atomic(target, rendered)
            messages.append(f"Updated {shown}.")
        except OSError as exc:
            messages.append(f"Warning: could not sync {shown}: {exc}. Check file permissions.")

    return messages
