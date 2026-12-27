---
description: Implement an approved Hope frontend plan from a compact handoff
agent: build
model: kiro/gpt-5.6-sol
subagent: false
---

Implement the approved Hope frontend work described by this handoff or task:

$ARGUMENTS

Start by reading the handoff path when one is provided. Re-check branch and
working-tree state because handoff claims may be stale. Read referenced plans,
commits, PRs, and design artifacts from their source paths; do not ask the user
to repeat content already referenced there.

Load only the skills needed for implementation:

- `human-centered-product-design` for workflow, state completeness, and WCAG;
- `codebase-design` for scoped frontend module interfaces and test seams;
- `ui-ux-pro-max` for the approved design tokens and stack guidance;
- `frontend-design` for visual self-critique;
- `prototype` only if the approved plan explicitly requires variants.

Preserve the approved scope and non-goals. Do not introduce a framework,
Tailwind, component library, font dependency, or build system without explicit
approval. Implement in small verifiable slices and run the validation named in
the handoff. After implementation, load `web-design-guidelines`, fix applicable
findings, and run the repository tests.

When the build is complete, explicitly load `handoff` and create a compact,
secret-free review handoff under `%TEMP%`. Include the fixed comparison base,
changed files, acceptance criteria, tests run, known limitations, and exact
review focus.

End by giving the review handoff path and asking the user to start a fresh
session with:

`/frontend-judge <absolute-review-handoff-path>`
