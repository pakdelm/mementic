---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Local verification must run full-repo CI commands: uv run ruff check ., uv run mypy ., and uv run pytest (never narrower scopes like mypy mementic that skip tests/).
