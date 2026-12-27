---
description: Compact the current session for a fresh planning, build, or review session
agent: build
model: kiro/claude-haiku-5.5
subagent: false
---

Explicitly load the `handoff` skill and create a compact handoff for this next
session purpose:

$ARGUMENTS

In addition to the handoff skill's required content, include:

- the exact repository path, branch, clean/dirty state, and relevant commits;
- the approved scope and explicit non-goals;
- paths or URLs for existing plans, PRs, design artifacts, tests, and decisions
  instead of copying their full content;
- unresolved decisions and known risks;
- the smallest validation commands the next session must run;
- a `Next session` section naming the recommended command and model from this
  project's frontend workflow:
  - planning: `/frontend-plan` with `kiro/claude-opus-5.5`;
  - implementation: `/frontend-build` with `kiro/gpt-5.6-sol`;
  - independent review: `/frontend-judge` with `kiro/claude-opus-5.5`.

Write the document under `%TEMP%` on Windows as required by the handoff skill.
Return only the absolute path, a 3-6 bullet summary, the recommended next
command, and any decision the user must confirm. Never include secrets.
