"""Record the README terminal demo with VHS.

``terminal.tape`` types the demo commands into a real terminal and records the
resulting GIF. This script prepares a throwaway git repository with a modified
``src/payments.py`` so ``mementic init`` updates ``.gitignore`` and
``mementic check`` surfaces rules bound to changed files, puts the repository's
virtualenv on PATH, and runs VHS from inside that project:

    uv run python scripts/demo/make_terminal.py

The demo commands and the project layout follow the README quick start, so the
recording shows the same flow a reader gets when they try mementic themselves.
Requires ``vhs`` (with ``ttyd`` and ``ffmpeg``) and ``git`` on PATH. The tape
runs PowerShell; on macOS or Linux change ``Set Shell`` in ``terminal.tape``
first.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TAPE = HERE / "terminal.tape"
OUTPUT = HERE / "terminal.gif"
DEFAULT_SANDBOX = Path.home() / "dev" / "shop"


def venv_bin_dir() -> Path:
    """Return the virtualenv executable directory, honouring ``UV_PROJECT_ENVIRONMENT``."""
    env_override = os.environ.get("UV_PROJECT_ENVIRONMENT")
    venv_root = Path(env_override) if env_override else ROOT / ".venv"
    if not venv_root.is_absolute():
        venv_root = ROOT / venv_root
    return venv_root / ("Scripts" if os.name == "nt" else "bin")


def sandbox_dir() -> Path:
    """Return the throwaway project directory, honouring ``MEMENTIC_DEMO_DIR``."""
    override = os.environ.get("MEMENTIC_DEMO_DIR")
    return Path(override).expanduser().resolve() if override else DEFAULT_SANDBOX


def find_vhs() -> str:
    """Return the VHS executable, or exit with an install hint."""
    vhs = shutil.which("vhs")
    if vhs is None:
        raise SystemExit(
            "vhs not found on PATH. Install it from https://github.com/charmbracelet/vhs "
            "(it also needs ttyd and ffmpeg)."
        )
    return vhs


def find_git() -> str:
    """Return the git executable, or exit if unavailable."""
    git = shutil.which("git")
    if git is None:
        raise SystemExit("git not found on PATH. Install git to prepare the demo repository.")
    return git


def find_cli() -> Path:
    """Return the mementic console script from this repository's virtualenv."""
    name = "mementic.exe" if os.name == "nt" else "mementic"
    cli = venv_bin_dir() / name
    if not cli.exists():
        raise SystemExit(f"mementic console script not found at {cli}. Run 'uv sync' first.")
    return cli


def _run_git(git: str, sandbox: Path, *args: str) -> None:
    result = subprocess.run(
        [git, *args],
        cwd=sandbox,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")


def prepare_sandbox(sandbox: Path, git: str) -> None:
    """Create a throwaway git repo with a dirty src/payments.py for ``mementic check``."""
    if sandbox.exists():
        raise SystemExit(
            f"{sandbox} already exists. Remove it, or point MEMENTIC_DEMO_DIR at "
            "another directory outside the repository."
        )
    payments = sandbox / "src" / "payments.py"
    payments.parent.mkdir(parents=True)
    payments.write_text(
        "def charge(order_id: str, amount: int) -> None:\n    pass\n", encoding="utf-8"
    )

    _run_git(git, sandbox, "init")
    _run_git(git, sandbox, "config", "user.email", "demo@example.com")
    _run_git(git, sandbox, "config", "user.name", "Demo")
    _run_git(git, sandbox, "add", "src/payments.py")
    _run_git(git, sandbox, "commit", "-m", "Initial payments module")

    payments.write_text(
        "def charge(order_id: str, amount: int, idempotency_key: str) -> None:\n    pass\n",
        encoding="utf-8",
    )


def record(sandbox: Path, vhs: str, cli: Path) -> None:
    """Run VHS inside the sandbox and move the recording next to this script."""
    env = dict(os.environ)
    env["PATH"] = str(cli.parent) + os.pathsep + env.get("PATH", "")
    result = subprocess.run([vhs, str(TAPE)], cwd=sandbox, env=env, check=False)
    if result.returncode != 0:
        raise SystemExit(f"vhs failed with exit code {result.returncode}")
    gif = sandbox / "terminal.gif"
    if not gif.exists():
        raise SystemExit(f"vhs did not write {gif}")
    shutil.move(str(gif), str(OUTPUT))


def _remove_sandbox(sandbox: Path) -> None:
    """Remove the throwaway sandbox, clearing read-only git object flags on Windows."""
    if not sandbox.exists():
        return
    for entry in sandbox.rglob("*"):
        try:
            entry.chmod(stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
    shutil.rmtree(sandbox, ignore_errors=True)


def main() -> None:
    """Prepare the demo project, record the tape, and report the result."""
    vhs = find_vhs()
    git = find_git()
    cli = find_cli()
    sandbox = sandbox_dir()
    prepare_sandbox(sandbox, git)
    try:
        record(sandbox, vhs, cli)
    finally:
        _remove_sandbox(sandbox)
    print(f"wrote {OUTPUT} ({OUTPUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
