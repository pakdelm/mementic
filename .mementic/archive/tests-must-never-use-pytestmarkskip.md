---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- tests
deprecated_at: "2026-12-26"
deprecated_reason: Test-style rule outside architectural invariants
---
Tests must never use @pytest.mark.skip; rewrite incompatible tests for the new architecture or delete them if the feature was removed.
