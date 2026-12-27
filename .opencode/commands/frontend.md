---
description: Design, build, or review Hope's frontend with phased UX, architecture, visual, and accessibility guidance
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
7. Implement only the approved scope. Preserve existing behavior and avoid
   unrelated refactors. Provide loading, empty, success, partial, failure,
   offline, and retry states where applicable.
8. After implementation, load `web-design-guidelines`, audit every changed UI
   file, fix applicable findings, and report automated and manual verification.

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
