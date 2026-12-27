---
name: phi9t-execute
description: "Use when the user asks to organize a multi-agent mission into planner, executor and worker roles, or run a scoped Codex app-server execution trial."
---

# Execute a mission

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people.

The planner owns the objective, evidence, architecture and acceptance contract.
Delegate scoped read-only scout missions and revise the plan against findings.
The executor owns decomposition, dependencies, dispatch, reconciliation,
integration and acceptance. Workers own scoped implementation and behavioral
evidence. Scout is a worker mode. Do not turn the executor into a super-worker.

Use [collaboration](../phi9t/references/collaboration.md) and
[workspace hygiene](../phi9t/references/workspaces.md). Preserve the repository's
landing authority. A task and an attempt have distinct identities. A completed
agent turn is not accepted work. Only the executor may admit the next task
after checking independent evidence. Escalate changes to the approved design
to the planner. Never silently change acceptance criteria.

For a Codex-only pilot, use the [local controller](references/controller.md).
Use the [local Temporal backend](references/temporal.md) when the mission
must resume across process restarts. Both paths use the same task ledger.

For a design review involving Harp, consult the
[collaboration comparison](../phi9t/references/harp-collaboration.md).
