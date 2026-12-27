---
name: phi9t
description: "Use phi9t_stack for an engineering task. Choose a method by the answer, decision or working change the user needs."
---

# phi9t

Start with the result the user needs and the observation that would establish
it. Read the target's instructions and current state. Load
[phi9t-pstack](../phi9t-pstack/SKILL.md) and apply the practices that fit.
Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
people will read. The user's requested scope and the repository's authority
apply to every handoff.

## Choose the next method

Follow the link from this installation. A small fix with a clear cause can go
straight to the change and its check. When a question is open, pick the row
that supplies the missing result.

| What the user needs | Start here | What to bring back |
|---|---|---|
| Explain known behavior or findings to a reader | [Explain](../phi9t-explain/SKILL.md) | A direct answer and a concrete example |
| Find how a system works or why it was built this way | [Understand](../phi9t-understand/SKILL.md) | A traced operation, its owner and the evidence for any rationale |
| Find promising questions in unfamiliar territory | [Scout](../phi9t-scout/SKILL.md) | Ranked leads and the question each would settle |
| Settle a specific question from primary sources | [Research](../phi9t-research/SKILL.md) | A cited finding, its derivation and limits |
| See whether an approach actually works | [Prototype](../phi9t-prototype/SKILL.md) | A bounded experiment, its result and the decision it supports |
| Choose an interface, data model or ownership boundary | [Design](../phi9t-design/SKILL.md) | A caller example and the tradeoff behind the choice |
| Turn a working recipe into a maintained program | [Codify](../phi9t-codify/SKILL.md) | The production entrypoint exercising the recipe's behavior |
| Find what causes a failure | [Debug](../phi9t-debug/SKILL.md) | The failing input and its cause. Repair and rerun when requested |
| Assess a speed, resource or cost claim | [Benchmark](../phi9t-benchmark/SKILL.md) | Matched measurements and the conclusion they support |
| Review a proposed change | [Review](../phi9t-review/SKILL.md) | Actionable findings tied to the diff, or a clean review with coverage |
| Check a claim, behavior or instruction | [Verify](../phi9t-verify/SKILL.md) | Direct evidence for the claim and the scope it covers |
| Make a repo usable from a fresh checkout | [Bootstrap](../phi9t-bootstrap/SKILL.md) | An exercised setup and behavior map |
| Prevent a recurring mistake | [Correct](../phi9t-correct/SKILL.md) | A change at the cause and a replay of the old failure |
| Plan decisions, write a spec or implement its tickets | [Pocock](../phi9t-pocock/SKILL.md) | A decision map, verifiable slices or delivered work, as requested |
| Run a requested multi-agent mission | [Execute](../phi9t-execute/SKILL.md) | Independently checked work from the planner, executor and workers |
| Salvage or integrate completed work | [Land](../phi9t-land/SKILL.md) | The accepted mainline commit or the pinned candidate and its blocker |
| Verify zero secrets or internal leaks before OSS export or push | [Scrub](../phi9t-scrub/SKILL.md) | A non-leaking scrub receipt across files, archives and history |

For “why does this retry stall?”, start at the failing caller with Debug.
For “does this patch fix the retry?”, run that caller against the patch with
Verify. For “review this retry patch”, use Review and report the consequence
for callers. Keep a review or diagnosis read-only unless a repair is requested.
Scout and Prototype can ask Research a specific question and use its answer
in their own result. Return measured findings to the research or design owner.

## Execute and finish

- **Architecture and execution.** Use the [architectural defaults](references/architecture.md)
  for program boundaries, MTS walkthroughs, Insula selection and its native
  exceptions. Apply its [Python guidance](references/architecture.md#python-engineering)
  when implementing or reviewing Python.
- **Changes.** Follow [workspace hygiene](references/workspaces.md). Use a
  task-owned worktree, verify through the user's entrypoint, and land small
  increments by rebase and fast-forward under the repository's policy.
- **Continuation.** Keep purpose, candidate, dirty work, evidence, open
  questions and the next owner in the existing task record. Update it when the
  user steers the task. For Git-backed handoffs use the [Org plan lifecycle](references/org-plans.md).
  For task ledger design and evaluation, see the [research report](references/task-ledgers.md).
  Preserve state beyond the execution instance. Reconcile uncertain effects before retry.
- **Collaboration.** For handoffs and delegated work use [collaboration](references/collaboration.md).
  Delegate within session authority, use model defaults and check the combined result.
- **Tools.** Consult the [Codex](references/codex.md) or [TRAE CLI](references/traecli.md)
  adapter when selecting runtime tools. Use the packaged [job.py](scripts/job.py)
  for work that outlives a tool call and [probe.py](scripts/probe.py) for file
  checks, searches and bounded reads. Run the linked script with the managed
  Python interpreter. In the target project, set `skill_dir` to the directory
  containing this SKILL.md and `job_id` to a name unique to this logical run.
  Reuse that ID when reconnecting. For a Python project:

  ```sh
  python "$skill_dir/scripts/job.py" run "$job_id" -- python -m unittest discover
  python "$skill_dir/scripts/job.py" wait "$job_id"
  python "$skill_dir/scripts/probe.py" read README.md --lines 1:40
  ```

  Follow a read's `next_line` until null. If a line exceeds the byte limit,
  the error gives its line number and `required_bytes` for a larger read.
  An absent file or empty search exits successfully. The optional
  [guard.py](scripts/guard.py) pre-execution hook checks default-branch pushes,
  raw-address SSH and sleep polling.

Finish with the answer or changed behavior, the observation that supports it,
any missing proof and the actual landing state. Check research claims against
primary evidence and their derivations. Exercise executable changes end to end.
