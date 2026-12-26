---
mementic: "0.1"
kind: rejected
created_at: "2026-12-26"
---
Execute deterministic regex check predicates in rule frontmatter

## Why
Regex predicates are brittle across formatting changes and create a false sense of verification for semantic architectural rules.

## Instead
Keep rules pure prose and verify semantically via mementic check -c and agentic review.
