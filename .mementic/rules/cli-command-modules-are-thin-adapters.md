---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli
- mementic/entries.py
---
CLI command modules are thin adapters (parse args, call RuleWriter or RuleStore, render one view); domain writes and atomic/pre-validated ref resolution live in mementic/entries.py.

## Why
Keep CLI handlers thin and testable by isolating write validation, slug allocation, and atomic archive moves in mementic/entries.py and mementic/store.py.
