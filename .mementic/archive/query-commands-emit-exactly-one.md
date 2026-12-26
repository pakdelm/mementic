---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli/query.py
- mementic/cli/query_files.py
deprecated_at: "2026-12-26"
deprecated_reason: CLI output detail already covered by tests rather than an architectural
  invariant
---
Query commands emit exactly one [mementic: ...] summary line; compact -c output emits plain text via typer.echo with no Rich panels.

## Why
Distribute via uv tool install git+https://github.com/pakdelm/mementic.git and GitHub Releases (no PyPI yet) with only PyYAML, rich, and typer at runtime; keep mementic/text.py Rich-free and ASCII/UTF-8 safe for Windows cp1252.
