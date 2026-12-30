# Coordinating work across phi9t_stack and Harp

Companion to [What should an engineering task ledger prove?](task-ledgers.md)
Reviewed 26 December 2026 against Harp commit
[10faf251c143](https://github.com/phi9t/harp/tree/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5).
This is a source comparison and proposed handoff. No runtime bridge has been qualified.

**Inference H1.** Share the meaning of a task, an attempt and a decision.
Choose one execution authority before dispatch. A second controller may
observe the selected run but must never independently retry it.

**Derivation.** H2–H5 below identify overlapping claim and recovery
mechanisms with different execution requirements. Both can make locally
consistent decisions while starting the same work twice. A common task
identifier only helps if the dispatch decision also has one owner.

## What became of Corenius?

**Fact H2.** Harp's [accepted ownership decision](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/docs/adr/0001-lightweight-durable-runtime-ownership.md)
selects the imported Python and SQLite engine. The
[integration record](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/docs/corenius-integration.md) places the active
implementation in `durable/` and describes retirement of the duplicate
wrapper and controllers. The recursive tree at the reviewed commit has
no directory named `corenius`. Historical import records and the
[agent engineering library](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/lab/agentic_engineering/agentic_engineering_index.md)
preserve provenance and research. Use the [operator guide](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/docs/durable-runtime.md)
for the supported Linux coding path.

**Fact H3.** Harp's [intent contract](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/durable/intent/README.md)
and [record reader](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/durable/intent/records.py) distinguish a parent
that supplies context from a dependency that blocks work. The
[admission code](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/durable/jobs/coding/admission.py) resolves task
revision and implementation base separately. It checks for the admitted
cgroup backend and binds execution inputs. Editing an issue later does
not update those frozen inputs.

**Fact H4.** Harp's [runtime design](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/docs/runtime-architecture.md)
separates guardian completion, independent verification, human approval
and physical landing. Its [recovery tests](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/durable/runtime/test_recovery.py)
cover receipt recovery, uncertainty after launch and cleanup before
reuse. The [verifier](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/durable/jobs/coding/verification.py) checks the
candidate subject, task and acceptance inputs. The
[landing code](https://github.com/phi9t/harp/blob/10faf251c143c1ea897c9c9ef9385d7d29bdd7a5/durable/jobs/coding/landing.py) has separate approval
and mutation operations. These are source observations. This review did
not run the Linux tests or authorize any landing.

**Fact H5.** The stack's [manual controller](../../phi9t-execute/references/controller.md)
and [Temporal adapter](../../phi9t-execute/references/temporal.md) share
one local mission ledger. The [landing lane](../../phi9t-land/references/local-lane.md)
has its own qualification and recovery rules. The
[Org plan](org-plans.md) is a human handoff. Harp's committed Markdown
and acceptance JSON have different admission semantics. Neither document
format alone authorizes a provider call.

## Proposed division of responsibility

| Decision | Existing owner to retain | Information to exchange |
|---|---|---|
| What is in scope? | The repository's accepted plan or tracker | Stable task ID, intent revision, source base, scope, explicit blockers and check revision |
| Who may launch? | One selected controller for the assignment | Controller identity, claim generation, attempt ID and dispatch intent |
| What happened? | The runtime that owns the attempt | Run IDs, original binding, receipt references, effect state and cleanup state |
| Did the candidate meet the contract? | An independent check chosen by the accountable executor | Exact subject, frozen checks, observed outcomes and limits |
| May the destination change? | The destination's authorized landing mechanism | Approval when required, expected base, verified candidate and observed landing |
| What should the next agent know? | The original plan or tracker | A concise decision and links to evidence, including unresolved effects |

**Inference H6.** Keep runtime-specific evidence in its original store.
Link to that evidence from the plan through a read-only summary. A
controller outside the execution boundary should report an unknown field
when it cannot establish the corresponding claim.

**Derivation.** H3 separates context from prerequisites. H4 and H5
assign different meanings to completion. Flattening them into one status
can turn a successful process exit into permission to land. The table
therefore describes decisions rather than a migration of database rows.
Where a repository requires Jujutsu, a Harp Git landing receipt alone
cannot qualify a Jujutsu landing path.

## First comparison to run

Use offline fixtures and a read-only adapter before considering dispatch
or shared storage. Give both readers the same intent revision and base,
one open parent, one unresolved blocker and two worker receipts from one
call. Remove the blocker in a new revision. Withhold the final event
after one worker result, then deliver a late result from a superseded
attempt.

| Observation | Passing condition |
|---|---|
| Readiness | Only the explicit blocker prevents admission. The new revision leaves the earlier decision intact. |
| Attribution | Both run IDs remain visible. A shared call ID never collapses attempts. |
| Recovery | The original receipt is discoverable. No observer starts a replacement. An unresolved effect stays unknown. |
| Review | Changing the check inputs or candidate invalidates the old acceptance. |
| Landing | A verified proposal remains distinguishable from an approved and landed result. |

If the readers disagree, record the smallest differing history and the
owner of the disputed fact. Reuse a runtime only after demonstrating
equivalent behavior for its intended scope. Keep an existing route until
its callers, recovery history and qualification evidence have a verified
replacement.
