---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic
- pyproject.toml
---
Internal data containers must be keyword-only dataclasses; Pydantic is reserved for validation boundaries and must not return as a runtime CLI dependency.

## Why
Distribute via uv tool install git+https://github.com/pakdelm/mementic.git and GitHub Releases (no PyPI yet) with only PyYAML, rich, and typer at runtime; keep mementic/text.py Rich-free and ASCII/UTF-8 safe for Windows cp1252.
