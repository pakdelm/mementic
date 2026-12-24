---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- docker/sbx-mementic
- .gitattributes
---
Pin docker/sbx-mementic/mementic to LF line endings in .gitattributes (CRLF breaks /bin/sh in sandboxes) and keep mementic.yaml and mementic.dockerfile stem-matched.

## Why
Ship docker/sbx-mementic/ as an on-demand sbx v3 mixin whose mementic.yaml and mementic.dockerfile share a stem and install the pinned release tag (args.version) into /opt/mementic so the workload keeps its own Python. Rejected: publishing a separate container image and installing from an unpinned working tree.
