---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Stem-matched on-demand sbx v3 mixin kit

## Why
Ship docker/sbx-mementic/ as an on-demand sbx v3 mixin whose mementic.yaml and mementic.dockerfile share a stem and install the pinned release tag (args.version) into /opt/mementic so the workload keeps its own Python. Rejected: publishing a separate container image and installing from an unpinned working tree.
