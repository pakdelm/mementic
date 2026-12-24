"""Typer application assembly for the mementic CLI."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any

import typer
import typer.main
from typer.core import TyperGroup

from mementic.text import configure_utf8_streams

configure_utf8_streams()


@dataclass(frozen=True, slots=True)
class _LazyCommand:
    """Deferred CLI command or subcommand group target."""

    module: str
    attr: str
    is_group: bool = False


_LAZY_COMMANDS: dict[str, _LazyCommand] = {
    "init": _LazyCommand("mementic.cli.init", "init"),
    "query": _LazyCommand("mementic.cli.query", "query_app", is_group=True),
    "add": _LazyCommand("mementic.cli.add", "add"),
    "reject": _LazyCommand("mementic.cli.add", "reject"),
    "deprecate": _LazyCommand("mementic.cli.deprecate", "deprecate"),
    "list": _LazyCommand("mementic.cli.browse", "list_rules"),
    "history": _LazyCommand("mementic.cli.browse", "history"),
    "skill": _LazyCommand("mementic.cli.skill", "skill_app", is_group=True),
    "status": _LazyCommand("mementic.cli.status", "status"),
    "check": _LazyCommand("mementic.cli.check", "check"),
}


class LazyTyperGroup(TyperGroup):
    """Root command group that imports each command module on demand."""

    def list_commands(self, ctx: Any) -> list[str]:
        """Import every command so help and completion list the full surface."""
        for name in _LAZY_COMMANDS:
            self._load(name)
        return super().list_commands(ctx)

    def get_command(self, ctx: Any, cmd_name: str) -> Any:
        """Import the requested command module before resolving it."""
        self._load(cmd_name)
        return super().get_command(ctx, cmd_name)

    def _load(self, name: str) -> None:
        """Import and register one command module when it is first used."""
        target = _LAZY_COMMANDS.get(name)
        if target is None or name in self.commands:
            return

        source = getattr(importlib.import_module(target.module), target.attr)
        command: Any
        if target.is_group:
            command = typer.main.get_group(source)
        else:
            wrapper = typer.Typer(add_completion=False)
            wrapper.command(name=name)(source)
            command = typer.main.get_command(wrapper)

        command.name = name
        self.add_command(command)


app = typer.Typer(
    cls=LazyTyperGroup,
    help="Mementic: semantic memory for engineering teams and AI agents",
)


def _version_callback(value: bool) -> None:
    """Print the installed version and exit when ``--version`` is set."""
    if value:
        from mementic import __version__

        typer.echo(f"mementic {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show the installed mementic version and exit.",
    ),
) -> None:
    """Run before any subcommand; present so Typer builds a command group."""
