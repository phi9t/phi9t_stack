---
name: phi9t
description: "Start an engineering task, resume interrupted work or choose the next check. Use a named method directly when the request already selects it."
---

# phi9t

What should the caller observe? What plausible wrong result could pass the
current check? Read the target's instructions and current state. Keep a question,
plan, review or diagnosis read-only beyond requested artifacts. For a known
answer, answer directly. For a clear small fix, change the owner and exercise
the caller. Neither needs a new plan or a delegation round.

## Execution first

[Insula execution](references/architecture.md#2-insula-execution) is the default
for all engineering work, including small edits. Discover and enter the
admitted Linux Insula before editing or running commands; keep workers and
verification there. Do not fall back to a host shell if admission fails.

## Choose by the next missing fact

Follow links in this installation. Start with one method. Change methods
when its result changes the decision. Keep the user's requested outcome and
authority through every handoff.

| Need | Next step |
|---|---|
| Resume interrupted Automata work | [Reconcile the existing run](../phi9t-execute/references/automata.md) before dispatch |
| Explain a known fact or trace an unfamiliar path | [Explain](../phi9t-explain/SKILL.md) |
| Find a practical pathway and gather a recipe | [Scout](../phi9t-scout/SKILL.md) |
| Settle a question or test a specific bet | [Research](../phi9t-research/SKILL.md) or [Prototype](../phi9t-prototype/SKILL.md) |
| Choose a boundary or turn decisions into deliverable slices | [Design](../phi9t-design/SKILL.md) or [Pocock](../phi9t-pocock/SKILL.md) |
| Trace a failure, check a fix or assess a diff | [Debug](../phi9t-debug/SKILL.md), [Verify](../phi9t-verify/SKILL.md) or [Review](../phi9t-review/SKILL.md) |
| Improve speed or cost | [Benchmark](../phi9t-benchmark/SKILL.md) before changing code |
| Make setup repeatable, turn a recipe into a tool or prevent recurrence | [Bootstrap](../phi9t-bootstrap/SKILL.md) or [Codify](../phi9t-codify/SKILL.md) |
| Run a mission, integrate a candidate or screen an export | [Execute](../phi9t-execute/SKILL.md), [Land](../phi9t-land/SKILL.md) or [Scrub](../phi9t-scrub/SKILL.md) |
| Apply a named practice or playbook | [pstack](../phi9t-pstack/SKILL.md) |

When a suitable Poteto practice can improve a bounded part of the work, use
[pstack assimilation](../phi9t-pstack/SKILL.md#assimilate-poteto-through-real-work)
without replacing the owning Phi9t method.

## Carry a change through

- Follow [workspace policy](references/workspaces.md) and [architecture and
  execution defaults](references/architecture.md) including [Python](references/architecture.md#python-engineering).
  Use [runtime tools](references/tools.md) for jobs, probes and host adapters.
- Take one user-visible slice through its real entrypoint. Check the intended
  effect and a counterexample. If two fixes fail the same way, [test the shared
  premise](../phi9t-pstack/principle-attack-the-premise/SKILL.md) before a third.
- For [collaboration](references/collaboration.md) or [handoff](references/org-plans.md),
  record the exact candidate, owners, dirty work, evidence, unresolved effects
  and next action in the existing record. Reconcile uncertainty before retry.
  See [ledger design](references/task-ledgers.md) for durable task systems.
- [Verify](../phi9t-verify/SKILL.md) the integrated result and [land](../phi9t-land/SKILL.md)
  within authority. Report the outcome, decisive observation, gaps and actual
  delivery state in the [default voice](../phi9t-explain/SKILL.md#default-voice).
