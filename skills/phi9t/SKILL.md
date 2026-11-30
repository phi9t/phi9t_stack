---
name: phi9t
description: "Use phi9t_stack for an engineering task or to choose its focused methods. Follow the requested explain, review, diagnose or implement scope."
---

# phi9t

Begin with why the user needs the result, what substantive answer or behavior
would satisfy that purpose, and what evidence would establish it. Choose methods
and tools to serve that outcome. Completed searches, checks or commits alone do
not establish that the user's problem is solved. Keep this proportionate; a small
task needs no purpose template. Read the target's instructions and current state.
Use its existing tools and owners. Repository policy controls authority and integration.

Use [explain](../phi9t-explain/SKILL.md) when the user asks for an explanation
and when you report technical findings or decisions from another method. Lead
with the answer, name the actor and action, and put each condition beside the
action it controls. Scale the explanation to the question and honor the
requested format. For a short status update, apply the same principles in one
or two sentences.

Load [phi9t-pstack](../phi9t-pstack/SKILL.md) when `phi9t` starts. Apply the
pstack principles and playbooks that fit the task. Use explain for the wording
of technical findings. Follow the user's scope, session permissions, and
repository policy when a playbook calls for further action.

For actual changes, follow [Git workspace hygiene](references/workspaces.md):
trunk/mainline development, task-owned worktrees, prompt integration of small
increments, and rebase followed by fast-forward landing for linear history.

For codebase organization, program/data-model boundaries, execution selection or
explaining architecture to an MTS, read the shared
[architectural defaults](references/architecture.md). They own the semantic
layout, Insula vocabulary and exceptions, program contracts, MTS legibility and
composition preferences used across these methods.
For Python implementation or review, also apply its
[Python engineering principles](references/architecture.md#python-engineering).

Use [phi9t-pocock](../phi9t-pocock/SKILL.md) when the user asks for Wayfinder
or when a planning effort spans sessions and needs a shared map of open
decisions.

Choose only the method the current uncertainty calls for:

| Need | Method |
|---|---|
| Write a clear technical explanation for a reader | [explain](../phi9t-explain/SKILL.md) |
| Explore unfamiliar ground and identify promising leads | [scout](../phi9t-scout/SKILL.md) |
| Turn an exploratory recipe into production code | [codify](../phi9t-codify/SKILL.md) |
| Organize and execute a multi-agent mission | [execute](../phi9t-execute/SKILL.md) |
| Salvage task code and deliver it to mainline | [land](../phi9t-land/SKILL.md) |
| Understand behavior, ownership or rationale | [understand](../phi9t-understand/SKILL.md) |
| Investigate an open question against primary sources | [research](../phi9t-research/SKILL.md) |
| Choose a consequential interface or architecture | [design](../phi9t-design/SKILL.md) |
| Reproduce and repair a failure | [debug](../phi9t-debug/SKILL.md) |
| Assess a change and its downstream effects | [review](../phi9t-review/SKILL.md) |
| Check facts/derivations, establish behavior or maintain a behavior map | [verify](../phi9t-verify/SKILL.md) |
| Make a repository usable by the next agent | [bootstrap](../phi9t-bootstrap/SKILL.md) |
| Eliminate a recurring mistake | [correct](../phi9t-correct/SKILL.md) |
| Assess a performance claim | [benchmark](../phi9t-benchmark/SKILL.md) |
| Resolve feasibility or compare concrete alternatives | [prototype](../phi9t-prototype/SKILL.md) |

Use scout to find questions worth pursuing, research to establish what the
evidence supports and prototype to test what needs execution. Scout and prototype
can call research as a scoped subroutine and retain their own mission ownership.
Feed measured findings back into the canonical research or
design note. Choose the next method by the remaining uncertainty, rather than
requiring every task to pass through a fixed sequence.

For a small change, inspect, change and exercise the result directly. For work
spanning dependent steps or sessions, keep enough state in the project's existing
task record for a fresh reader to continue: purpose, candidate and dirty work,
observations and evidence, unsettled questions, next action and its owner. Update
it when the user steers the work. Logs preserve history; a handoff selects the
current state; durable project guidance belongs to AGENTS.md. No new ledger or
fixed format is required. Task state must outlive the execution instance it
needs to recover from; an Insula or current context window is not its sole owner.
Before retrying an uncertain external effect, reconcile what actually happened.

For handoffs or multi-agent work, read [collaboration](references/collaboration.md).
Delegate only when session policy permits it and the benefit warrants the cost.
Use session model defaults; diversity is useful only when it actually exists.
Keep every delivery unit independently checkable. Coding tasks finish through
[mainline landing](../phi9t-land/SKILL.md); a ready branch or queue entry does
not complete delivery. Preserve exact candidates and blockers until landed.

For work that outlives one tool call, start it with
[`job run <id> -- <cmd>`](scripts/job.py) and block on `job wait <id>` instead
of sleeping and rereading logs. For file existence, search and bounded reads,
use [`probe`](scripts/probe.py); absent paths and empty searches are data, not
failures. [`guard.py`](scripts/guard.py) is the pre-execution hook that denies
pushing a default branch by name, raw-address SSH and sleep polling.

Runtime details belong in [Codex](references/codex.md) or
[TRAE CLI](references/traecli.md). Read the relevant adapter when selecting tools,
not for ordinary engineering decisions. For unavailable tools, use an equivalent
observable path or report the exact capability gap.

Finish with what changed or what was learned, the observed evidence, remaining
limits and the actual integration state. Keep the final answer self-contained.
For coding and executable behavior, use cheap checks for early signals and real
end-to-end verification for final acceptance of the claimed scope. Otherwise name
the remaining proof and keep acceptance unverified. For research, verify facts
against primary evidence and check inference derivations; use experiments when
the claim requires empirical evidence.
