# Automata repository tasks

Use `automata task` to schedule a reviewed graph of repository tasks on one
host. Each attempt runs through the same supervisor as `automata delegate`.
A task finishes when a matching successful receipt, a saved result, all hard
checks and every evaluator threshold agree. Only then can a consumer run.

The `automata workers` table shows `installed` when it finds paimodex on
PATH. The legacy `automata.workers/v1` JSON label `live` for this worker
has the same limited meaning. Neither checks service availability.
Use `automata inspect RUN_ID --json` and the task history to resolve
an interrupted attempt. A worker listing never authorizes replay.

## Write the acceptance test first

1. Start with an observable outcome and one counterexample. For example, a
   consumer must see the six reconciled starts even if a producer changes
   its output later. Include a mismatched call, a missing finish and a bad
   Estate with exit zero.
2. Specify the repo, full base commit, assigned paths, permitted actions,
   forbidden effects and exact JSON output. For a change, identify the
   candidate by immutable revision and specify its allowed diff. Assign
   disjoint writable checkouts. Make overlap a dependency. Work in a
   task-owned workspace and leave mirrors and integration clones unchanged.
3. Make each invariant a hard check against an independent observation.
   For a patch, verify ancestry, changed paths and actual behavior in a
   separate clean checkout. For a report, recompute it from pinned inputs.
   A worker saying its own tests passed is insufficient evidence.
4. Use an evaluator when a graded quantity has a meaningful denominator.
   Define the population, metric, units, floor and tie rule upfront. A
   score equal to the floor passes. A perfect score cannot waive a failed
   check. Treat an unusable checker as a verification error.
5. Run a known good answer, one plausible wrong answer per requirement
   and a broken checker. Check downstream eligibility as well as the
   verdict. Reject an oracle that accepts the wrong answer or fails the
   control. Keep the checker and its fixtures under separate ownership.

## Run one mission

Use an absolute path to the host's authorized Automata entrypoint. Keep
the database in a private local directory under durable state, outside
any checkout, worker Estate or shared filesystem. The [two examples](../examples/automata-tasks/README.md)
generate complete plans. Review every command before importing one.

```sh
umask 077
DB="$MISSION/tasks.db"
"$AUTOMATA" task --db "$DB" init "$MISSION/plan.json"
"$AUTOMATA" task --db "$DB" board
"$AUTOMATA" task --db "$DB" run
"$AUTOMATA" task --db "$DB" show "$ID"
```

Every response is JSON. `init` creates an exclusive ledger, validates the
whole graph and freezes the normalized plan. Changing the original plan
file does not update a running mission. A new plan needs a new ledger.
Retain the original and reconcile its effects before starting a replacement.

`board` lists task states, blockers, latest attempt numbers and run IDs.
`run` claims one ready task in ascending (priority, ID) order. `run ID`
selects a specific ready task. Independent callers can work in parallel
against the same path. An immediate SQLite transaction serializes selection.
A per-task advisory lock protects the attempt through dispatch and checking.
The process releases that lock on exit. Do not remove lock files. No daemon
is required. A refused claim, empty ready queue or unsuccessful attempt
returns nonzero. Check the board to distinguish an idle queue from completion.

### Rename a stopped local instance

For a movable mission, create its private database below `missions/` in the
configured runs directory, for example `$INSTANCE/runs/missions/build.db`.
Keep that runs directory directly under the instance root. Stop all writers
and reconcile live and uncertain attempts before renaming the entire instance
on the same filesystem. Point the CLI and database path at the new location.
An instance-relative configuration keeps the checkout and agent paths valid.

The ledger records the database's relative path and filesystem identities of
the instance directory, runs directory and database. A rename preserves those
identities. On the first execution at a new location, the supervisor verifies
stored receipt digests and refuses incomplete attempts. The location changes
with the first successful claim. Landing checks the same binding without
updating the ledger. `board` and `show` remain available for inspection.
An unchanged checker and intact receipt allow `resume` after a `check_error`.

This rule excludes copies, cross-device transfers, moving the runs directory
alone and changing its configured name. Existing literal-path ledgers and
databases outside `missions/` remain bound to the original runs path.
Absolute paths in reviewed plans, including checker and fixture paths,
stay unchanged. Restore the original location to reconcile unresolved work.

## Plan and result contract

The top-level JSON object has `schema` equal to `automata.tasks/v1` and
a nonempty `tasks` array. Unknown fields and duplicate keys are errors.

| Task field | Meaning |
| --- | --- |
| `id`, `repo`, `base` | Unique task name, logical repo name and full lowercase commit ID |
| `candidate` | Optional immutable revision for the worker to verify, exactly 40 lowercase hexadecimal digits |
| `worker` | Authorized worker, subject to current host policy at dispatch |
| `objective`, `scope` | Required deliverable and limits, including absolute authorized paths |
| `depends`, `priority` | Prerequisite IDs, default empty, and nonnegative rank, default 100 |
| `checks` | One or more hard rules with unique `id`, public `criterion` and trusted `argv` |
| `evaluators` | Optional rules with those fields and a `minimum` in [0, 1] |

### Pin checker inputs

At `init`, Automata includes each executable's resolved path and SHA-256 in
the stored plan. The normal script operand of Python, shell, Node, Ruby and
Perl commands is included automatically, for example in
`["/usr/bin/python3", "-I", "/srv/review/check.py", "/srv/review/golden.json"]`.
Add `"files": ["/srv/review/golden.json"]` to that rule to pin the fixture.
Both checks and evaluators accept this optional list of absolute paths.
Use it for helpers, imported modules, interpreter wrappers and any scripts
selected by custom options. Each file must already exist and be regular.
Inline code is part of the plan. Other arguments can refer to live data,
including a service readiness flag. Automata sends only the criteria, rule
IDs and thresholds to the worker.

The supervisor verifies the pins before dispatch and on either side of
each checker call. A mismatch before launch records a refusal. A mismatch
at verification records `check_error` and blocks dependents. Restore the
reviewed files and use `resume` to recheck a frozen result. To change the
checker intentionally, initialize a new ledger after reconciling the old
one. Older ledgers without pins still allow `board`, `show` and retirement
of an exact unknown run. They cannot launch or recheck a task.

### Worker handoff

The supervisor starts the worker in its private Estate. It supplies
`artifacts/inputs.json`, an object keyed by direct prerequisite ID. The worker
writes `artifacts/result.json`, one UTF-8 JSON object. Both an empty object
and explicit null fields are valid data. Plans and individual results are
limited to 1 MiB each. Reject redirects, missing files, duplicate keys and
nonfinite values. Large outputs belong in immutable storage with a reference
and digest verified by the task's checks.

The controller saves the result bytes and a digest of the supervisor's
receipt before receipt publication. It matches the receipt by digest, run ID,
worker and attempt scope. Each checker gets one JSON object on stdin with
`task` (ID), `artifact` (decoded result) and `inputs` (decoded prerequisites).
The worker sees criteria and floors. Checker argv comes from the reviewed
plan alone. Each checker starts in a fresh temporary directory with a
minimal environment and an absolute executable, without an implicit shell.
Exit zero and print exactly one JSON object of at most 64 KiB.

```json
{"pass":true,"evidence":"Pinned source and binary path match"}
```

An evaluator instead returns a finite number from zero to one.

```json
{"score":0.6666666666666666,"evidence":"Two of three verdict counts match"}
```

Set `--timeout` and `--check-timeout` before the action to change the
600-second worker and 30-second per-rule defaults. Make checkers read-only,
repeatable and safe to interrupt. Return concise, sanitized evidence.
Keep inputs, plans and databases private. The ledger retains artifact
bytes, rule reports and the reasons for manual decisions.

## Recover without guessing

Inspect `show ID` first. It returns the definition, plan digest, attempts,
input run IDs and digests, result digest and chronological events. A worker
run ID differs from the mission ID and from a logical task ID. Use
`"$AUTOMATA" inspect "$RUN_ID" --json` for that exact run.

`show ID` reads attempts for that task and checks its direct prerequisites
when no attempt exists. New ledgers index events by task. Existing ledgers
still work without a schema upgrade; their event lookup scans the event table.
Neither `show` nor `board` changes the ledger.

| Observation | Action |
| --- | --- |
| Live owner | Wait. A second dispatch or recovery must refuse. |
| Abandoned preparation or running | `resume ID` reconciles the original attempt. Before ID reservation, an interrupted preparation becomes refused. |
| Missing or unmatched receipt, worker failure, timeout or invalid Estate | Hold as `unknown`. Inspect the original worker and effects. `resume ID` can recognize an exact restored receipt. It cannot launch. |
| Interrupted verification or `check_error` | Restore the trusted checking environment and use `resume ID`. Recheck the same snapshot. Earlier reports remain visible. |
| Rejected output or refused dispatch | Reconcile any effects, then `retry ID --reason TEXT` creates a distinct attempt. |
| Unrecoverable unknown | Only after establishing that the exact run stopped and its effects are reconciled, attest this with `retire ID --run-id RUN --reason TEXT`. Retiring never accepts or retries. A subsequent retry is a separate decision. |
| Accepted | Consumers use the saved snapshot. Editing or deleting the old Estate output cannot alter it. |

This is local coordination. The operator controls the plan, checker
executables, working copies and ledger. Preserve checker versions throughout
a mission. Digest checks detect drift at the time of each read. Keep code
and fixtures in operator-controlled storage throughout execution. Indirect
dependencies require explicit declarations, and a concurrent writer could
change and restore bytes between checks. An Estate scopes
ordinary writes and provides no OS confinement. Repo and base inform the
assignment. Only a source-aware checker establishes which revision was
actually delivered. Use authorized workers for restricted source and
approved sanitized evidence for host checks. This command grants no
provider access and does not allocate workspaces, merge, publish, roll back
external effects or run a separate Temporal service.

## Land an accepted candidate

For a local promotion, finish the proposed commit in a task workspace first.
Use its full immutable 40-digit ID as the task's `candidate`, the current
canonical bookmark as `base`, and the manifest name as `repo`. Have a trusted
checker read the candidate itself, compare the diff with its scope, and test
the behavior. The worker must return the same full ID in `result.json` under
`candidate`. A review without a candidate can still complete as an ordinary task.

```sh
"$AUTOMATA" task --db "$DB" show "$ID"
"$AUTOMATA" land "$REPO" "$CANDIDATE" --apply --db "$DB" --task "$ID"
"$AUTOMATA" land "$REPO" "$CANDIDATE"
```

An advancing apply needs an accepted task. Under the repository lock the CLI
checks the plan and current base, the frozen result, direct prerequisite
identities, checker identities, full rule report and supervisor receipt.
The returned `acceptance` links the administrative decision to the mission,
task, attempt and run. Save that JSON with the delivery evidence. A read-only
landing query only reports where the local bookmark points. A repeat apply
on the same tip makes no new commit. If main advances, rebase onto the new
base and review the new candidate in a new mission.

The operator owns the ledger and verification environment. A consistently
rewritten operator database, a weak test or direct changes made outside this
CLI are outside this guarantee. Publication and deployment are separate steps.
