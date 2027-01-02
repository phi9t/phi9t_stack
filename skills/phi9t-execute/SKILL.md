---
name: phi9t-execute
description: "Run or resume a supervised Automata graph, organize a multi-agent mission or run a scoped Codex app-server trial."
---

# Execute a mission

For engineering commands and edits, follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution).

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people.

For an existing mission, identify its controller before acting. Follow
[Automata task recovery](references/automata.md) for supervised repository
tasks. Do not move a running mission between backends. For a simple local
change, keep one owner. Split when independent context, authority or
parallel work justifies the handoff cost.

The planner owns the objective, evidence, architecture and acceptance contract.
Use read-only scouts for independent uncertainties. Revise the plan against findings.
The executor owns decomposition, dependencies, dispatch, reconciliation,
integration and acceptance. Workers own scoped implementation and behavioral
evidence. Scout is a worker mode. One operator may cover several roles.
Keep the acceptance decision independent of worker claims.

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
