---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/cli/check.py
---
mementic check is informational-only (always exits 0 when rules match), covers uncommitted and untracked non-ignored files, and caps global rules in its listing.

## Why
Diff-time check surfaces relevant scoped and global rules deterministically while leaving semantic compliance verdicts to the agent.
