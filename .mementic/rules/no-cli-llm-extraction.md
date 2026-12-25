---
mementic: "0.1"
kind: rejected
created_at: "2026-12-25"
---
Bundle LLM extraction or API keys inside the mementic CLI

## Why
Embedding LLM calls inside the CLI requires managing API keys, network access, and model drift for a task the coding agent already performs.

## Instead
Use the opt-in mementic-extract skill with the agent already running.
