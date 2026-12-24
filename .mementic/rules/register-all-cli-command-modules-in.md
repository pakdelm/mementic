---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli/__init__.py
- mementic/__init__.py
---
Register all CLI command modules in _LAZY_COMMANDS in mementic/cli/__init__.py; keep root app import free of command modules, rich.markdown, and importlib.metadata.

## Why
Distribute via uv tool install git+https://github.com/pakdelm/mementic.git and GitHub Releases (no PyPI yet) with only rich and typer at runtime; keep mementic/text.py Rich-free and ASCII/UTF-8 safe for Windows cp1252. Rejected: adding heavy runtime deps (including Pydantic) and importing Rich on compact query paths.
