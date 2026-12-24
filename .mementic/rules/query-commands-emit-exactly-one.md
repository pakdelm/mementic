---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli/query.py
- mementic/cli/query_files.py
---
Query commands emit exactly one [mementic: ...] summary line; compact -c output emits plain text via typer.echo with no Rich panels.

## Why
Distribute via uv tool install git+https://github.com/pakdelm/mementic.git and GitHub Releases (no PyPI yet) with only rich and typer at runtime; keep mementic/text.py Rich-free and ASCII/UTF-8 safe for Windows cp1252. Rejected: adding heavy runtime deps (including Pydantic) and importing Rich on compact query paths.
