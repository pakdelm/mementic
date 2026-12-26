---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- scripts/release.py
- CHANGELOG.md
- .github/workflows
---
CHANGELOG.md keeps [Unreleased] above the newest release, release automation refreshes uv.lock in the release commit, and CI only builds Docker tags that exist on origin.

## Why
Keeping release metadata and lockfiles synchronized makes releases deterministic, while gating Docker builds on existing origin tags avoids CI failures on unreleased pins.
