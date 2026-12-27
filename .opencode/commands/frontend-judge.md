---
description: Independently judge a Hope frontend implementation against its approved handoff
agent: plan
model: kiro/claude-opus-5.5
subagent: false
---

Independently review the Hope frontend implementation described by:

$ARGUMENTS

This is a review-only session. Do not modify production files.

1. Read the review handoff, then re-check branch, working tree, comparison
   base, commits, and referenced artifacts.
2. Review the actual diff and behavior against the approved acceptance
   criteria and non-goals. Do not trust the builder's summary without checking.
3. Load `human-centered-product-design` for workflow, density, recovery,
   complete states, and WCAG 2.2 AA.
4. Load `web-design-guidelines` and audit every changed UI file.
5. Load `frontend-design` for visual hierarchy and generic-design regressions.
6. Load `codebase-design` only to judge changed module interfaces, seams,
   locality, and testability; do not start a broad architecture survey.
7. Run focused tests and inspect responsive behavior where tooling permits.

Report findings first, ordered by severity, with file and line references.
Separate verified defects from subjective recommendations. State acceptance
criteria that passed, tests run, and residual manual checks. Give one verdict:
`approve`, `approve with fixes`, or `request changes`.

If changes are required, explicitly load `handoff` and produce a compact fix
handoff for a fresh `/frontend-build` session. If approved, ask the user whether
to commit, push, or open/update the PR; do not perform those actions without
their instruction.
