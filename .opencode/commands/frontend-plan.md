---
description: Plan a Hope frontend change, then create a compact implementation handoff
agent: plan
model: kiro/claude-opus-5.5
subagent: false
---

Plan this Hope frontend task:

$ARGUMENTS

This is a planning-only session. Do not modify production files.

1. Inspect the current repository, frontend stack, relevant API routes, tests,
   branch state, and existing design artifacts.
2. Load `human-centered-product-design` and establish user, job, sovereign or
   transient posture, information architecture, density, states, recovery,
   and accessibility floor.
3. Load `codebase-design` only where frontend module interfaces, polling,
   state, routing, API access, or test seams need design.
4. Load `ui-ux-pro-max` for local design-system and stack evidence. Reject
   consumer landing-page guidance that conflicts with Hope's dense,
   dark-first media operations console.
5. Load `frontend-design` for visual critique after UX and architecture are
   settled.
6. If visual direction is unresolved, load `prototype` and plan three
   structurally different read-only variants. Do not implement them yet.
7. Produce a phased plan with acceptance criteria, affected files, API gaps,
   test seams, risks, non-goals, and rollback strategy.
8. Ask the user to approve consequential choices. After approval, explicitly
   load `handoff` and write a compact implementation handoff to `%TEMP%`.

End by giving the handoff path and asking the user to start a fresh session
with:

`/frontend-build <absolute-handoff-path>`

Do not begin implementation in this session.
