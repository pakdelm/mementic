---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Pathless-by-default rules with optional ancestor-directory scopes

## Why
Decisions and constraints are repo-wide (pathless) by default to avoid Day-0 friction and junk-drawer file bindings; --entity is opt-in for specific files or ancestor directories. Rejected: mandatory --entity on constraints, --global flag, and glob patterns (*.py, **/*.py).
