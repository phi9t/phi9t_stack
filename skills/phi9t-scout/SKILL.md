---
name: phi9t-scout
description: "Find a viable pathway for a scoped engineering objective by exploring alternatives, hacking scripts, running experiments and recording a reproducible recipe."
---

# Scout

Find out how to accomplish a concrete engineering objective when the pathway
is uncertain. Lead with why it matters and what observable result would count
as success. Set a scope, budget and authorized resources.

Work in an admitted [Insula](../phi9t/references/architecture.md#2-insula-execution)
and a [task-owned workspace](../phi9t/references/workspaces.md). Be pragmatic:
temporary scripts, adapters, small implementations and experiments are welcome.
Keep production systems and unrelated work intact.

1. Find useful data points: existing implementations, source, papers,
   measurements and prior attempts. Explore promising alternatives rather
   than committing to the first idea.
2. Try things. Build the smallest useful probe or script, run it against real
   representative inputs and observe the result. Branch out and backtrack:
   mark observed milestones and preserve checkpoints (code, inputs, results
   and assumptions) at useful decision points. Try distinct paths; when one
   stalls, return to a checkpoint and carry forward what worked or failed.
   Revisit a disproven path only with new evidence. Use independent subagents
   when useful and permitted; bound their scope and budget. Call [research](../phi9t-research/SKILL.md) for disputed facts.
3. Repeat until a viable pathway is demonstrated or the budget ends.
   Check the decisive observation and a meaningful negative control; distinguish
   measured results from plausible but untested approaches.

Preserve the useful output as a recipe (docs and scripts) in an explicit,
reusable location: purpose, prerequisites, commands, evidence, failed paths,
limitations and next step. Prefer working, repeatable instructions over a
polished report. Use the [default voice](../phi9t-explain/SKILL.md#default-voice).

Do not confuse a successful probe with production readiness or expand authority.
Use [prototype](../phi9t-prototype/SKILL.md) to qualify a specific bet and
[codify](../phi9t-codify/SKILL.md) to turn a demonstrated recipe into durable
engineering when requested.
