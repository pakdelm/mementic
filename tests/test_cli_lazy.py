"""Tests for lazy CLI startup: deferred imports and version lookup."""

from __future__ import annotations

import subprocess
import sys


def test_cli_import_does_not_load_command_modules() -> None:
    """Importing the root CLI app must not import any command module."""
    code = (
        "import sys\n"
        "import mementic.cli\n"
        "loaded = sorted(name for name in sys.modules if name.startswith('mementic.cli.'))\n"
        "assert loaded == [], loaded\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr


def test_version_resolves_on_first_access() -> None:
    """The package version is resolved through the lazy module attribute."""
    import mementic

    assert mementic.__version__


def test_sanitize_is_available_without_rich_console() -> None:
    """Sanitizing text does not require importing the Rich console module."""
    from mementic.text import sanitize

    assert sanitize("a \u2014 b") == "a -- b"


def test_retired_log_command_removed() -> None:
    """The legacy ``mementic log`` command and module are retired cleanly."""
    from pathlib import Path

    from typer.testing import CliRunner

    from mementic.cli import _LAZY_COMMANDS, app

    assert "log" not in _LAZY_COMMANDS
    assert not (Path(__file__).resolve().parents[1] / "mementic" / "cli" / "log.py").exists()

    runner = CliRunner()
    help_result = runner.invoke(app, ["--help"])
    assert help_result.exit_code == 0
    assert "\n  log " not in help_result.output

    log_result = runner.invoke(app, ["log"])
    assert log_result.exit_code != 0


def test_pyyaml_not_imported_at_cli_root() -> None:
    """``mementic --version`` and ``mementic --help`` must not import PyYAML."""
    for argv in (["--version"], ["--help"]):
        code = (
            "import sys\n"
            "from typer.testing import CliRunner\n"
            "from mementic.cli import app\n"
            f"result = CliRunner().invoke(app, {argv!r})\n"
            "assert result.exit_code == 0, result.output\n"
            "assert 'yaml' not in sys.modules, 'yaml was imported eagerly'\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, f"{argv}: {result.stderr}"
