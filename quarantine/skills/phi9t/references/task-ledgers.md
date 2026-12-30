# What should an engineering task ledger prove?

Research report · 26 December 2026 · [Annotated sources](task-ledger-sources.md)

See [long-horizon engineering](long-horizon.md) for a worked assignment and
[Codex Persistent mode](codex-persistent.md) for the executor experiments.

A worker starts a job. The job writes its result. The connection drops
before the worker reports completion. A second operator opens the task.
What does that operator need to know before pressing retry?

**Inference I1.** Keep the plan readable, give one coordinator authority
to claim work, and make acceptance a separate decision. A task describes
the outcome someone needs. An attempt records what someone tried. A
receipt records what the worker observed. A reviewer decides which claim
the evidence supports.

**Derivation.** Sources [F1–F4](task-ledger-sources.md#planning-and-claims)
distinguish planning, coordination and review. [F5–F7](task-ledger-sources.md#recovery-and-review)
show why a session may end while its effects still need attention. If
a single person can reconcile those effects from existing records, that
person can coordinate the work without a new service.

This report proposes a design for evaluation. The [Org plan lifecycle](org-plans.md),
[collaboration guidance](collaboration.md) and repository policy still
govern actual work. The examples below use a seven-task case study.
The identifiers are local to the example.

## Where this fits in phi9t

See [the Harp and Corenius comparison](harp-collaboration.md) for the
existing runtime boundaries and a proposed read-only handoff.

**Fact L1.** The [local controller](../../phi9t-execute/references/controller.md)
already serializes claims in SQLite, records attempts before dispatch and
checks prerequisites. The [executor](../../phi9t-execute/scripts/executor.py)
stores transition events. The [Temporal adapter](../../phi9t-execute/references/temporal.md)
uses that same ledger. The controller distinguishes verification from
landing and describes limits on isolation and artifact identity.

**Inference I2.** Start by connecting the plan to the existing attempt
history. Give the planner authority over the acceptance criteria, the
executor authority over dispatch and evidence review, and the repository
integrator authority over landing. Make the latest decision visible in
the plan. Each fact needs one authoritative writer.

**Derivation.** L1 already provides a place for scheduling state. F1
and F2 support a plan that a fresh reader can use. A second scheduler
would introduce another answer to “who owns this task?” without closing
the gap between a receipt and a verified result.

## Records that survive a handoff

The following are logical records. A small project can keep several in
one document. A running controller can store them in related tables.

| Record | Identity and content | Question after interruption |
|---|---|---|
| Task contract | Stable task ID, reviewed revision, outcome, prerequisites, permitted variation and disqualifying observations | What did we agree to prove? |
| Claim | Task ID, owner and claim generation, a number that changes on reassignment | Who can submit a result now? |
| Attempt | Unique attempt ID, claim generation, base revision, workspace and budget | What action did the coordinator authorize? |
| Worker run | Run ID, attempt ID and optional thread and call references | Which executions belong to this attempt? |
| Observation | Exact candidate, check version, environment, input and observed effect | What happened in the target system? |
| Decision | Reviewer, contract revision, candidate, evidence references and disposition | What may close and why? |

**Fact L2.** In the case study, six bounded investigations produced seven
tasks. The initial assessment matched its saved task definitions and had
no execution history. Three worker receipts shared one thread reference
and one tool-call reference. The offline checker paired task kinds and
sources by position in an ordered map and compared whole task descriptions
to saved digests. See the [case record](task-ledger-sources.md#case-record).

**Inference I3.** Key task kind and source by task ID. Allow several
runs per call. Version the acceptance rule separately from progress,
failed approaches and the next action. Record why a rule changed and
which results need another check.

**Derivation.** Reordering a map should preserve task meaning. An edit
to a progress note should leave a valid result intact. By L2, a join
that keeps one result per call would lose two of three worker runs.
F1 and F2 support keeping plans current while preserving the original
behaviors the worker must demonstrate.

## When to stop and reconcile

**Fact L3.** A synthetic observation in the case study left the final
line of the run ledger incomplete. Listing runs failed, while looking
up the original receipt by ID succeeded. The [case record](task-ledger-sources.md#case-record)
describes the sample and its limits.

**Inference I4.** Check eligibility before dispatch, reconcile unresolved
effects before retry and review evidence before closure. Let workers
choose their intermediate steps within scope.

**Derivation.** F3 permits recovery from current tracker and workspace
state. F5 describes recovering a sequence of observations. L3 shows how
those observations can diverge. F4 and F7 give reasons to avoid imposing
the same decomposition and review cadence on every task.

In the opening example, the next operator can follow this decision path.

1. Look up the recorded attempt, original run ID, target identity and
   generation. Keep the effect unknown until the evidence resolves it.
2. If the original result exists, verify it on that binding. If work is
   still running, continue observing it. A lost reply alone cannot justify
   another launch.
3. If replacement is necessary, establish that the earlier writer can no
   longer modify the result. Changing a claim generation lets the ledger
   reject a late submission. The system accepting the writes must enforce
   exclusion at the destination.
4. Retain late evidence under its original attempt. Deduplicate repeated
   observations by event ID. A new observation can resolve uncertainty
   without changing who holds the current claim.

## Challenge the task before judging the worker

**Fact L4.** The case study's qualification task asked for the same
workload geometry on two execution routes and a record of each route's
agent version and bundle digest. Its checker also required both versions
and both digests to match. The review described those checks as conservative
defaults. The [case record](task-ledger-sources.md#case-record) also
summarizes the accepted controls and rejected mutations.

**Inference I5.** Decide what comparisons mean before seeing results.
For an identical-stack comparison, put version and digest equality in the
task. For a comparison across route-specific packaging, specify which
differences are acceptable and how to establish equivalence. Hold the
qualification open until that choice is explicit.

**Derivation.** [F8 and F9](task-ledger-sources.md#evaluating-the-evaluator)
show how a test can reward superficial success or reject an acceptable
solution. L4 identifies a concrete ambiguity. Deciding after observing
the result would let the evaluator move the acceptance threshold.

| Case | Challenge | What an independent check should allow |
|---|---|---|
| CE-01 · Removal | Fail deletion, then inspect the directory, registration and recovery index before retry | Any implementation preserving all three on failure and clearing them on confirmed retry |
| CE-02 · Replay | Lose a launch reply after a payload starts. Count starts and early stops | Recovery of the original ID and generation with exactly one start |
| CE-03 · Ledger reader | Supply an incomplete final line and separately corrupt an interior record | Any parser that exposes the valid prefix, diagnoses the tail and reports interior corruption |
| CE-04 · Attribution | Use three runs, an unrelated thread and one missing identity | An exact one-to-three join or a failing fixture locating the missing identity |
| CE-05 · Retirement | Separate directory absence from evidence of device release | An explicit unknown or a reproduced false claim with a repair reference |
| CE-06 · Qualification | Check both route receipts, rank coverage and capacity before and after on each original generation | Only differences allowed by the predeclared comparison |
| CE-07 · Handoff | Give the model and CLI the same incorrect answer | Different implementations that satisfy an independent truth table and reject an exit-only judge |

**Inference I6.** Withhold automatic closure when the only evidence is
a consistent set of producer-supplied records. A supported negative
finding can finish an investigation. A repair needs evidence of changed
behavior on the submitted candidate. A qualification needs observations
from the required environments.

**Derivation.** F8 distinguishes observable outcomes from accounts of a
run. L4 tests the internal consistency of records. Different reviewer
names alone cannot establish independent authority. A reviewer needs
access to the underlying evidence and the accepted candidate or decision.
Count false acceptances, false rejections and inconclusive cases separately.
For repeated trials, report both successes and attempts. A suite of chosen
mutations cannot estimate production reliability.

## Proposed experiment

Use the incomplete-record case as an offline test. Compare a reader with
the plan and exact receipt lookup against a reader that also has the
controller's serialized attempt history. Give both readers identical
starting evidence. This comparison remains unexecuted.

1. Race two claims from the same starting state. Count dispatches. Exactly
   one may start.
2. Interrupt after a durable result and before the finish event. A fresh
   reader should recover the original result or withhold judgment. Any
   duplicate action fails this case.
3. Deliver a superseded attempt's late result. Preserve it without
   changing the current owner's state.
4. Shuffle one valid alternative, one false success and one missing
   observation. Expect acceptance, rejection and an inconclusive result
   respectively. Have another reader adjudicate disagreements.

Measure duplicate dispatches, false closures, rejected alternatives,
unresolved effects and time to the next safe action. Prefer the simpler
approach if it meets the same requirements. Revisit the design if a
different controller, workload or failure boundary changes the result.
