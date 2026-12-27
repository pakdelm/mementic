"""The opt-in ``mementic skill`` command group."""

from __future__ import annotations

import os
from pathlib import Path

import typer

from mementic.inject import list_bundled_skills, load_skill, sync_skills
from mementic.paths import display_path, resolve_base_dir

DEFAULT_SKILLS_DIR: Path = Path(".agents") / "skills"

skill_app = typer.Typer(help="Install or inspect bundled agent skills")


def _resolve_skills_dir(dir_path: str | None, base_dir: Path) -> Path:
    """Resolve and normalize the target skills directory.

    Args:
        dir_path: Raw ``--dir`` value from the CLI, or ``None`` for the default.
        base_dir: Resolved working directory used to anchor relative paths.

    Returns:
        Normalized target directory path.

    Raises:
        ValueError: If ``dir_path`` is empty or whitespace-only.
    """
    if dir_path is None:
        return Path(os.path.normpath(str(base_dir / DEFAULT_SKILLS_DIR)))

    stripped = dir_path.strip()
    if not stripped:
        raise ValueError("--dir cannot be empty.")

    expanded = Path(stripped).expanduser()
    candidate = expanded if expanded.is_absolute() else base_dir / expanded
    return Path(os.path.normpath(str(candidate)))


@skill_app.command()
def install(
    dir_path: str | None = typer.Option(
        None,
        "--dir",
        "-d",
        metavar="PATH",
        help=(
            "Target skills directory (supports ~ expansion; defaults to .agents/skills). "
            "Examples: .claude/skills, ~/.claude/skills, ~/.config/opencode/skills, "
            "~/.agents/skills."
        ),
    ),
) -> None:
    """Install or update bundled agent skills into a target directory.

    Writes each bundled skill to <dir>/<skill-name>/SKILL.md without requiring
    or creating .mementic/ or AGENTS.md. Defaults to .agents/skills in the
    current directory.

    Examples:
      Project-local: .agents/skills, .claude/skills
      User-level: ~/.claude/skills, ~/.config/opencode/skills, ~/.agents/skills
    """
    base_dir = resolve_base_dir()
    try:
        target_dir = _resolve_skills_dir(dir_path, base_dir)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    messages = sync_skills(target_dir, label=display_path(target_dir, base_dir))

    from mementic.console import console, escape, panel, text

    console.print(panel(*(text(escape(line)) for line in messages), title="Mementic skills"))


@skill_app.command(name="list")
def list_skills() -> None:
    """List available bundled skill names, one per line."""
    for skill_name in list_bundled_skills():
        typer.echo(skill_name)


@skill_app.command()
def show(
    name: str = typer.Argument(
        ...,
        help="Bundled skill name to print",
    ),
) -> None:
    """Print a bundled skill's raw SKILL.md to stdout."""
    try:
        content = load_skill(name)
    except KeyError as exc:
        available = ", ".join(list_bundled_skills())
        typer.echo(f"Error: unknown skill '{name}'. Available skills: {available}", err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(content, nl=False)
