---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/inject.py
---
Instruction file and skill syncs must be atomic and preserve user content, permissions, and line endings, warning instead of crashing on I/O errors.

## Why
Atomic, byte-preserving syncs prevent corrupting user-owned instruction files on interrupted writes or mixed Windows/Linux checkouts.
