---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli
- mementic/console.py
deprecated_at: "2026-12-26"
deprecated_reason: Low-level Rich/Typer implementation detail, not an architectural
  invariant
---
Text passed to typer.echo is plain: never apply rich.markup.escape() to it (escaping plain echo leaks literal backslashes for bracket sequences). Use escape() only inside Rich renderables.

## Why
Distribute via uv tool install git+https://github.com/pakdelm/mementic.git and GitHub Releases (no PyPI yet) with only PyYAML, rich, and typer at runtime; keep mementic/text.py Rich-free and ASCII/UTF-8 safe for Windows cp1252.
