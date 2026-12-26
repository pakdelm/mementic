---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic
deprecated_at: "2026-12-26"
deprecated_reason: Coding-style rule already covered in .agents/rules/python-style.md
---
Never write section-banner comments, narration comments, or spec/ticket breadcrumb tags (e.g. Spec 30, JIRA-123) in source code; declare module-level constants near the top of the module before code that uses them.
