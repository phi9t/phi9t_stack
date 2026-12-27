# Supervised repository tasks

Use this when the project already uses Automata or the user asks for it.
Use the host-approved absolute CLI path and private state. Keep raw records
local. A job, mission, logical task, numbered attempt, checkout and supervisor
run have different identities. A job exit, directory or worker message alone
cannot establish acceptance.

## Recover first

Recover the existing job and paths from the task record. If the ledger,
checkout or identity is missing, preserve state. Never initialize over it.
For a status question stop after the authorized reads.

```sh
"$AUTOMATA" task --db "$DB" board
"$AUTOMATA" task --db "$DB" show "$ID"
# Only if that attempt reserved a run
"$AUTOMATA" inspect "$RUN_ID" --json
```

Match mission and plan digest, task and base, attempt number, run ID,
scope, worker, saved input and result digests, receipt and actual checkout.
Check the owner, job and effects separately. A pending receipt says nothing
about liveness. On conflicting reads reconcile the original records again.
Keep dependent work blocked until prerequisites are accepted.

| Observation | Safe next step within existing authority |
|---|---|
| Live owner | Observe the same job. Never start a competing writer. |
| Missing or foreign receipt, timeout, invalid Estate or unknown effect | Hold. Inspect the exact run and affected state. A different run's success is irrelevant. |
| Owner gone during preparation, execution or checking | After reconciliation use `resume` on the same task. It cannot dispatch. An unmatched receipt can still leave the effect unknown. |
| `check_error` | Restore the pinned checking environment and resume the same snapshot. Never substitute an easier check. |
| Rejected or refused | Inspect the failed rule and reconcile effects. A repair requires a separately authorized new attempt. Editing an old Estate cannot change the frozen result. |
| Accepted | Reuse the accepted snapshot. A changed candidate needs fresh evidence for landing. Do not rerun an accepted task. |
| No ready task | Inspect blockers and owners. Empty readiness alone cannot establish completion. |

For an authorized recheck or recovery, run
`"$AUTOMATA" task --db "$DB" resume "$ID"`, then inspect the ledger again.
Only an operator who established that the exact unknown run stopped and all
effects are reconciled may attest retirement with its run ID and reason.
An unknown attempt is ineligible for retry. Only a rejected, refused or
retired attempt is retryable after review. Retirement never accepts work or
starts a worker. A retry creates a new attempt.

## Start one ready task

Only for an authorized dispatch, refresh the board. Check the named task
is still ready, the assigned checkout is free, the prerequisites and pins
match and there is time to finish verification before the cutoff. Set
`ID` to that specific task. Omitting it can select different work.

```sh
"$AUTOMATA" task --db "$DB" run "$ID"
```

Check `show` and the exact receipt even after an error. A refused claim
or lost response calls for a fresh observation. Never loop over `run`
until it succeeds.

## Define new work

1. Choose the smallest independently observable result. Freeze the input,
   allowed effects, full base, checkout, owned paths and expected output.
   Identify the next consumer and what must block it. Separate writers and
   their Estates. Treat an Estate as write organization, not confinement.
2. Give a trusted checker independent inputs outside the worker's writable
   scope. Check actual behavior, ancestry and allowed changes. For a report,
   recompute the claim from raw inputs. Test a valid alternative, a plausible
   wrong answer for each invariant, and an unavailable checker. Verify that
   only accepted work releases consumers.
3. Make requirements hard checks. Use scores only for graded outcomes with
   an explicit population, units, minimum and tie rule. Each score must meet
   its own floor. A perfect score cannot compensate for a failed check.
4. Review checker commands, tool versions and authority before initializing
   a fresh private ledger for a new graph. Follow the project's CLI help and
   task schema. An edited plan cannot change an initialized mission.
   Record owners, job and attempt identities, evidence and next action in
   the existing task record.

For example, a report can preserve every row count while converting four
predictions to timeouts. Compare per-input results and errors before scoring
latency. See [Benchmark](../../phi9t-benchmark/SKILL.md).
