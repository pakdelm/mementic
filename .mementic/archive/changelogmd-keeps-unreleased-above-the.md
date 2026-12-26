---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- scripts/release.py
- CHANGELOG.md
- .github/workflows
deprecated_at: "2026-12-26"
deprecated_reason: Replaced with abstract release/CI invariant and accurate rationale
---
CHANGELOG.md keeps [Unreleased] above the newest release and scripts/release.py refreshes uv.lock in the release commit; CI docker job builds the descriptor pin when refs/tags/v<pin> exists on origin and keeps kit workflows reusable.

## Why
Ship docker/sbx-mementic/ as an on-demand sbx v3 mixin whose mementic.yaml and mementic.dockerfile share a stem and install the pinned release tag (args.version) into /opt/mementic so the workload keeps its own Python.
