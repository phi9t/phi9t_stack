---
name: phi9t-design
description: "Turn engineering intent into a design and independently verifiable tasks in TASK.org. Resolve consequential boundaries, data models and architecture choices."
---

# Design: intent to TASK.org

Work in an admitted [Insula](../phi9t/references/architecture.md#2-insula-execution).
Use [architecture](../phi9t/references/architecture.md) and the
[default voice](../phi9t-explain/SKILL.md#default-voice).

## Orient

Lead with why: user operation, intended outcome, constraints and non-goals.
Read the repository and its existing [task record](../phi9t/references/org-plans.md).
Answer settled questions directly; separate observed facts from assumptions.
For a substantial effort, capture intent there before decomposing it.
Keep read-only design requests read-only.

## Resolve decisions

Borrow [Wayfinder](../phi9t-pocock/engineering/wayfinder/SKILL.md) to map
decision dependencies and [grilling](../phi9t-pocock/productivity/grilling/SKILL.md)
for consequential choices. Resolve facts via [Scout](../phi9t-scout/SKILL.md),
[Research](../phi9t-research/SKILL.md) or [Prototype](../phi9t-prototype/SKILL.md).
Ask only decisions the user must make; choose reasonable reversible defaults.
Branch and backtrack on evidence; leave unknowns explicit.

Sketch the caller's usage, semantic owners, interfaces, data models, failure
behavior and invariants. [Model the domain](../phi9t-pstack/principle-model-the-domain/SKILL.md)
rather than scatter state. Compare alternatives; make every layer or durable
coordinator justify its complexity. Separate writers before coordinating them.
Name the decisive observation and tradeoff, not just the chosen mechanism.

## Specify and decompose

Use [to-spec](../phi9t-pocock/engineering/to-spec/SKILL.md) and
[to-tickets](../phi9t-pocock/engineering/to-tickets/SKILL.md) through the
[planning adapter](../phi9t/references/pocock-planning.md).
Keep intent, decisions, evidence and tasks in the repository's TASK.org
(or existing authoritative tracker); no parallel spec or ticket store.

A decision item settles a question. An implementation item delivers a behavior.
Sequence [verifiable units](../phi9t-pstack/principle-sequence-verifiable-units/SKILL.md):
small complete slices, each with inputs, permitted effects, observable acceptance,
a counterexample and actual blockers. Recurse only until one owner can execute
a slice in a fresh context. Derive edges from consumed results, not arbitrary
ordering. Unresolved decisions block dependent implementation; independent
exploration can proceed. Use stable named tasks; preserve existing entries.

Review the plan against the original intent and failure cases. Record evidence,
open choices, dependencies and the next ready action. Update the plan as
observations change; bind any dispatched mission to its accepted plan revision.
AUTOMATA owns attempts, receipts and execution state, not the intent.
A plan grants no new authority. Continue implementation only when requested;
[Codify](../phi9t-codify/SKILL.md) owns recipe-to-production delivery.
