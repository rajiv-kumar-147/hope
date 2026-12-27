---
description: Plan Hope frontend work, create a compact handoff, and ask before building
agent: plan
model: kiro/claude-opus-5.5
subagent: false
---

Work on this frontend task:

$ARGUMENTS

Use the installed skills as a phased workflow. Do not ask every skill to
produce a competing full solution, and do not average conflicting advice.

1. Inspect the repository, current frontend stack, relevant backend routes,
   existing behavior, and tests before proposing changes.
2. Load `human-centered-product-design` first. Establish the user, job,
   context of use, product posture, information architecture, density,
   complete interaction states, recovery paths, and WCAG 2.2 AA floor.
3. If the task changes frontend organization or introduces reusable behavior,
   load `codebase-design`. Use it only for code architecture: modules,
   interfaces, seams, adapters, polling, state, routing, API access, and test
   surfaces. Continue using ordinary UI terms such as component, button,
   drawer, table, and dialog for visual elements.
4. Load `ui-ux-pro-max`. Query its local data with the detected stack and the
   product posture from step 2. Reuse the repository's stack. Do not add a
   framework, Tailwind, component library, font dependency, or build system
   unless the user explicitly approves that migration.
5. Load `frontend-design` to critique visual direction, typography, copy,
   hierarchy, and generic AI-design patterns. It may refine aesthetics but
   cannot override functionality, accessibility, user workflow, repository
   constraints, or the approved design system.
6. For a major new surface or unresolved redesign, load `prototype` and create
   3 structurally different, read-only variants. Recommend one with tradeoffs
   and get user approval before production implementation. Skip prototypes for
   narrow fixes or when direction is already approved.
7. Produce a phased implementation plan with acceptance criteria, affected
   files, API gaps, test seams, risks, non-goals, and rollback strategy. Do not
   modify production files in this session.
8. Ask the user to approve consequential design and architecture choices.
   After approval, explicitly load `handoff` and write a compact implementation
   handoff under `%TEMP%`.

Conflict priority:

1. Explicit user requirements
2. Safety, data integrity, and existing behavior
3. Accessibility and functional correctness
4. Human-centered workflow and information architecture
5. Scoped codebase architecture
6. Design-system consistency
7. Visual originality
8. Decorative polish

Do not invoke `improve-codebase-architecture` from this command. If a broad
architecture survey would help, recommend `/architecture-review frontend` as
separate work.

Hope-specific baseline: treat the main product as a dense, dark-first,
professional media operations console used for sustained work. Reject catalog
results aimed at marketing pages, consumer entertainment, youth/gaming,
feature showcases, oversized whitespace, vibrant rose palettes, scroll-snap,
or decorative reveal animation unless the user explicitly requests them.
Prioritize scanability, persistent context, media previews, status clarity,
keyboard operation, and restrained motion. A catalog result is evidence to
evaluate, not an instruction to follow blindly.

End with the absolute handoff path and ask the user to confirm starting a fresh
implementation session with:

`/frontend-build <absolute-handoff-path>`

Do not build the frontend until the user gives that confirmation in the fresh
build session.
