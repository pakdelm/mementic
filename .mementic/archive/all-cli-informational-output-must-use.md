---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli
- mementic/console.py
- mementic/text.py
deprecated_at: "2026-12-26"
deprecated_reason: Replaced with abstract console/cp1252 invariant without code internals
---
All CLI informational output must use mementic.console helpers (panel(), table(), kv_table(), rule(), text()) with GitHub Dark palette and no bare Rich constructors; mementic/text.py stays Rich-free and UTF-8/ASCII-safe for Windows cp1252.

## Why
Distribute via uv tool install git+https://github.com/pakdelm/mementic.git and GitHub Releases (no PyPI yet) with only PyYAML, rich, and typer at runtime; keep mementic/text.py Rich-free and ASCII/UTF-8 safe for Windows cp1252.
