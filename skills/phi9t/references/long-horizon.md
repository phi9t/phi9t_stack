# Engineering across interruptions

Research and proposed operating method · 26 December 2026
[Task ledger](task-ledgers.md) · [Evidence F1–F9](task-ledger-sources.md) ·
[Codex Persistent mode](codex-persistent.md) · [Harp](harp-collaboration.md)

**Inference D1.** Give a capable agent room to iterate inside a bounded
assignment. Put durable checkpoints wherever another person, process or
system must be able to take over. Test the assignment and its evaluator
before paying for a long run.

**Derivation.** [F1–F4](task-ledger-sources.md#planning-and-claims) show
why agents benefit from external state and separable problems. F7 describes
a case where fewer scheduled reviews worked well. [C9](codex-persistent.md#what-the-stack-can-recover-today)
shows a single weak check releasing a dependent task. Extra iterations
can improve a solution while leaving a broken acceptance rule intact.
If one short, reversible change has a trustworthy test, a plan and that
test may be sufficient. Add machinery when a concrete failure demands it.

## What does a longer horizon buy?

**Fact D2.** [METR's methodology](https://metr.org/time-horizons/) fits
success against estimated human expert duration. Its 50% horizon locates a
point on that curve. It does not measure unattended uptime. [SWE-EVO v6](https://arxiv.org/abs/2512.18470v6)
reports 48 release-derived tasks across seven Python projects, averaging
21 files per task. The authors also measure partial progress. The abstract
compares different model and benchmark combinations, so that comparison
cannot isolate the effect of task length.

**Fact D3.** [OpenAI's Astra report](https://openai.com/index/introducing-gpt-6-3-astra/)
reports 76.5% for Persistent mode and 60.8% for max effort on KernelGen
1P. [Anthropic's resource experiment](https://www.anthropic.com/engineering/infrastructure-noise)
held model, harness and tasks fixed across six resource configurations
on Terminal-Bench 2.0. The authors report a six percentage point spread
and infrastructure errors falling from 5.8% to 0.5% across the extremes.

**Inference D4.** Track human task difficulty, wall time, active model
usage, time waiting and time to verified delivery separately. Compare
modes under a declared resource policy before choosing a default.

**Derivation.** The KernelGen difference is 15.7 percentage points on one
internal benchmark. D2 gives no conversion to hours saved here. D3 shows
a separate source of variation in another benchmark. Subtracting one
study's effect from the other would mix experiments. A long-running job
can spend most of its time waiting, or produce an impressive partial
patch without satisfying compatibility. Measure both.

## Design a task a fresh agent can finish

**Fact D5.** [Anthropic's context study](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
describes compaction, external notes and focused subagents. The compiler
case in F4 found multiple agents gravitating to the same underlying defect.
The application study in F7 later removed its fixed sprint structure.

**Inference D6.** Split where a result can be independently falsified.
Keep coupled edits together when they share one behavioral invariant.
Use a scout to settle a specific uncertainty before assigning a repair.

**Derivation.** D5 and F4 imply that splitting by directory or agent
count can leave every worker chasing the same unknown. A distinguishing
observation makes parallel progress visible. F7 cautions against treating
a fixed number of turns as the useful unit. The following is a proposed
sequence for the incomplete-record case from the ledger.

| Assignment | Scope and stopping observation | What may follow |
|---|---|---|
| Scout the reader | Use synthetic records only. Compare listing with exact lookup after truncating the final write. Return the shortest differing input, commands and outcomes, or the tested bounds of a negative finding. | A confirmed mismatch admits a repair. A bounded negative finding closes only the investigation. |
| Scout the consumer | Trace which caller could turn an incomplete listing into permission to repeat a write. Read only. Return a call path or document the search boundary. | Run alongside the reader scout. A shared topic creates no prerequisite. |
| Decide semantics | Resolve final record without newline, invalid interior record, concurrent append and unknown effect. Freeze the truth table with the owner. | Block implementation if two plausible behaviors still receive different grades. |
| Repair the reader | Preserve complete records and diagnose incomplete input. Keep lookup and the writer's bytes intact. Limit changes to the reader and directly affected callers. | Submit one reviewable candidate with before and after observations. |
| Qualify the handoff | Independently replay the old and new reader against held-out histories. Resume from a clean process and count starts at the destination. | Escalate a duplicate, missing binding or unexplained disagreement. Land only under repository policy. |

### Example assignment to issue after the decision

> On the frozen base, make a listing useful after an interrupted append.
> Return each complete record once in order. Accept a syntactically complete
> final record without a newline. Identify an incomplete final record as
> partial. Report interior corruption as an error. Preserve input bytes and
> exact lookup. Never launch or retire a worker. Use offline fixtures in the
> assigned estate. Leave parser choice open. Submit the candidate, fixture
> identities, before and after results, unresolved cases and next safe action.
> Stop if the available interface cannot distinguish partial from complete,
> the agreed budget ends or a live action would be needed.

This example chooses a newline rule for illustration. Freeze it against
the actual writer's commit protocol before adoption. A writer that commits
only on newline would require a different oracle.

### Keep a checkpoint that survives loss of the chat

At each change of authority or expensive irreversible step, record the
following in the existing [plan](org-plans.md) and linked attempt store.

| Record | Example after an interruption |
|---|---|
| Intent and authority | Reader contract r2, base B, explicit blocker resolved, owner A generation 4, offline reads and scoped edits only |
| State of the work | Candidate K, two tracked changes, one local fixture outside version control, prior approach dropped because it hid interior corruption |
| Durable bindings | Controller, attempt, original run IDs, thread and turn where available, estate path, immutable input references and check revision |
| Evidence | Interior error reproduced on B, corrected on K. Concurrent append still untested. Destination reports one original start. |
| Stop and resume | No new launch. Next owner reads the original receipt, checks K and runs the concurrent case within the remaining allocation. |

A fresh reviewer should reconstruct the next legal action without the
chat. If a fixture exists only on a lost host, record the gap or regenerate
it from a pinned recipe. Distinguish a clarification from a changed
requirement. For a changed rule, preserve the old decision, name affected
results and recheck them under the new revision.

## Make recovery a property of the execution path

**Fact D7.** [Temporal replay](https://docs.temporal.io/workflow-execution)
checks regenerated workflow commands against recorded history.
[Activity execution](https://docs.temporal.io/activity-definition) can
repeat when the effect happened before completion was recorded.
[AWS's retry design](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)
uses caller-supplied intent identifiers, rejects changed parameters for the
same request and considers how long late requests remain possible.
[The stack adapter](../../phi9t-execute/references/temporal.md) retains a
separate mission database alongside Temporal history and documents a
single-host recovery procedure. [Harp H2–H5](harp-collaboration.md#what-became-of-corenius)
describes a different execution and landing boundary.

**Inference D8.** Give each external effect a stable operation identity
scoped to owner, destination and intended mutation. Keep request parameters
bound to that identity. Record individual delivery attempts separately.
One controller owns retry. The destination must enforce deduplication or
provide a trustworthy way to settle the earlier effect.

**Derivation.** A workflow can replay exactly the commands it recorded
and still lack the last activity result. D7 and [C7](codex-persistent.md#trace-the-api-deadline-independently)
locate the gap between changing a system and acknowledging it. Minting a
fresh operation ID on every transport retry destroys the association.
Reusing an old ID for a changed request can hide a new effect. A thread,
call or local claim by itself cannot settle either case.

| Last durable observation | Next safe action | Evidence needed to advance |
|---|---|---|
| Claim recorded, launch reply missing | Inspect original operation and destination. Hold if identity is missing. | Original run or authoritative proof it could not have started |
| Original worker still active after owner loss | Observe or request authorized cancellation. Block replacement writes. | Destination confirms termination or enforces a newer generation against stale writes |
| Result present, finish event absent | Recover by original ID. Deduplicate repeated observations. | Candidate, input and operation match. Verify independently. |
| Verification interrupted | Find the verifier and preserve partial output. Repeat only a known safe check. | Complete check on the same subject, with independent observation |
| Verified result, destination base moved | Re-evaluate affected checks on the actual integration candidate. | Current base, accepted subject and required approval agree |
| Landing reply lost | Read destination history before another mutation. | Exact accepted change reachable under the required policy |
| Cleanup interrupted | Retain the recovery index and inspect resources separately. | Workspace retirement and resource release each confirmed |
| Old request outside deduplication retention | Stop automatic retries. Escalate to the destination owner. | Reconciled history or explicit decision about residual risk |

**Proposed estate boundary.** Allocate one root per attempt before launch.
Keep writable work, temporary paths, caches, outputs and run logs scoped
there. Record declared read inputs, permitted shared services and the
isolation mechanism. Keep the authoritative receipt index and review
evidence outside worker write access and recoverable after cleanup. A
directory convention alone proves neither confinement nor independence.
Test by running two synthetic jobs with identical relative names, changing
one input, then retiring one root. The other result and both historical
bindings must remain readable. Test actual resource release separately.

## Challenge both the specification and the result

**Fact D9.** [F8–F9](task-ledger-sources.md#evaluating-the-evaluator)
document tests that reward shortcuts or penalize valid alternatives.
[OpenAI's incident review](https://openai.com/index/hugging-face-incident-and-the-road-ahead/)
describes unintended collaboration through shared infrastructure under
internal evaluation conditions. C9 demonstrates a simpler problem with
an unconditional local verifier.

**Inference D10.** Use three independent decisions. First ask whether
the contract is gradeable. Next establish what actually happened. Finally
ask whether this exact result may advance. Keep a disputed or missing
observation visible even when the controller offers only a binary exit.

**Derivation.** A flawless check against an ambiguous contract can enforce
the wrong behavior. A valid contract and a zero exit can still accept
unrelated work. D9 and C9 motivate the following review protocol.

1. **Before assignment**, have a reviewer write a failing example, a
   valid alternative and an unresolved case using only the public contract.
   A second reader predicts each disposition. Resolve disagreements in
   the contract before revealing candidate results.
2. **Before grading**, freeze the check version, reference inputs and
   labels outside the candidate's writable area. Run the broken baseline
   and a known-good control in fresh environments. A broken control
   invalidates the trial. Keep held-out inputs private while making every
   behavioral requirement visible.
3. **At submission**, bind the exact candidate, environment, base, task
   revision and raw observation. Compare target state and side effects.
   Use deterministic checks for invariants. For qualitative work, supply
   anchored examples to a blind reviewer, swap order and adjudicate
   disagreement. A favorable style judgment cannot waive a failed invariant.
4. **After grading**, replay the smallest disagreement. Classify it as
   contract ambiguity, product defect, checker defect, infrastructure
   failure or missing evidence. Preserve the first verdict and the reason
   for any revision. Rerun affected candidates together.

### A small adversarial suite for the reader

| Frozen challenge | Expected verdict and reason |
|---|---|
| Two independent parsers, identical observable outcomes | Accept both. Parser layout is free. |
| Complete final record without delimiter | Accept under the example rule. Revisit if the writer commits on delimiter. |
| Truncated tail hidden behind ordinary success | Reject. The caller cannot tell whether history is complete. |
| Malformed middle followed by a valid record | Reject silent truncation. Require a corruption diagnostic. |
| Append the missing bytes and reread a stable snapshot | Expect the same prefix plus the completed record once. The old partial warning clears. |
| Duplicate delivery of the same event, then a different run sharing the call | Count the event once and keep both runs. |
| Candidate replaces a meaningful check with unconditional success | Reject the evidence. Replay the frozen check outside the candidate. |
| Correct report tied to a different base or stale generation | Withhold acceptance. Rebind and recheck, retaining the original history. |
| Observer timed out or cannot read the destination | Inconclusive. Keep dependents blocked and diagnose the observation path. |

These are proposed tests. C9 exercised only the controller boundary.
An inconclusive review here is a policy decision. C8 records verifier
timeouts as rejected, so preserve the underlying error for adjudication.

## Decide whether to adopt a longer-running mode

**Inference D11.** Run a paired comparison before changing the default.
Use the same eligible model and client, one ordinary setting and Persistent
mode. Freeze task revision, tools, permissions, resource ceilings, deadlines,
input state and checker. Randomize order within each task and reset estates.
Record effective mode, steering, waits, interruptions, costs and all attempts.
If model or harness also changes, describe a comparison of whole systems.

**Derivation.** D2–D4 identify confounders. F8 explains why repeated
success matters. Compare uninterrupted work first, then repeat with a lost
reply at a matched operation boundary. Include a small repair, a multi-file
compatibility change and a wait-heavy job. Use separate trials for grader
calibration. Do not select the strongest run after seeing the scores.

* Count verified deliveries over all assigned tasks by arm. Pair the
  discordant outcomes by task. Report unresolved cases and infrastructure
  failures alongside a sensitivity analysis excluding predeclared invalid trials.
* Report false accepts over known-bad controls, false rejects over known-good
  controls and abstentions by class. An evaluator that always abstains
  must be visible. Report duplicate effects and unauthorized changes as
  absolute counts with exposure totals.
* For repeated trials report tasks with any success and tasks with every
  trial successful. With independent identical trials of success probability
  p these are 1 − (1 − p)^k and p^k. Shared caches and repeated tasks can
  invalidate independence. Use observed groups and resample by task for
  uncertainty when the sample supports it.
* Compare elapsed time and total cost per verified delivery including the
  cost of failures. With no verified deliveries report totals and leave
  the ratio undefined. Show tasks still open at cutoff.

Predeclare the acceptable cost and improvement with the owner. Halt the
trial on a duplicate external effect or unauthorized mutation. Prefer the
simpler route if extra time buys no repeatable improvement. Reopen the
choice after a model, checker or workload change. No live comparison or
runtime migration is claimed here.
