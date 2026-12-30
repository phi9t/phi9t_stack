# Codex-only controller pilot

Use an owned scratch target and a managed uv Python environment. The controller
uses Codex app-server stdio; no Herdr dependency or model table. Discover models
in the runtime, or inherit its default. No credentials or settings are changed.

The operator approves a JSON task graph. Each task has an id, role (planner,
executor, worker, or scout), absolute cwd, prompt, sandbox (read-only or
workspace-write), verify argv, optional model and depends (list of task ids).
For this pilot planners, executors and scouts run read-only; their results
remain in Codex threads. Implementation workers need distinct owned worktrees.
Keep the independent verifier outside the worker's writable boundary in real
missions. The command must check the actual artifact, not the worker summary.
Do not put secrets in task specs or evidence. The ledger is local and contains
task prompts and verifier output. Protect it as project data.

Run from the source checkout, replacing SCRATCH with a private owned path:

    uv run --locked python skills/phi9t-execute/scripts/executor.py --db SCRATCH/mission.db init SCRATCH/plan.json
    uv run --locked python skills/phi9t-execute/scripts/executor.py --db SCRATCH/mission.db ready
    uv run --locked python skills/phi9t-execute/scripts/executor.py --db SCRATCH/mission.db dispatch TASK
    uv run --locked python skills/phi9t-execute/scripts/executor.py --db SCRATCH/mission.db status
    uv run --locked python skills/phi9t-execute/scripts/executor.py --db SCRATCH/mission.db verify ATTEMPT

Use dispatch TASK --retry only after a known failed, interrupted or rejected
attempt. A timeout, lost reply or missing thread id is uncertain, not failure.
Confirm the original dispatch process has stopped before running
`reconcile ATTEMPT`. During the live Workbench trial, a second app-server
reported an active worker turn as interrupted. The original server later
completed the turn. Reconciliation reads the persisted thread without sending
a second turn. An unbound thread or an ambiguous turn requires operator
investigation before retry. A lost
verification process also requires operator investigation. No automatic retry
or cleanup of uncertain effects. Accepted tasks cannot be dispatched again.

The SQLite ledger serializes claims, stores attempt identity before external
dispatch, records thread and turn ids, and keeps transition events. No task is
ready until its prerequisites are accepted. A failed verification prevents
dependents from being ready. A passing verification is separate from landing;
use the repository's landing lane. The verifier must be chosen by the executor,
not an untrusted worker. This pilot does not enforce immutable artifact identity
or filesystem isolation; worktrees are cooperative and not a security boundary.

This is the single-host manual path. The [local Temporal backend](temporal.md)
can drive the same ledger when ordered dispatch must survive process restarts.
Stop its worker before issuing manual dispatch, reconcile or verify commands.
The controller refuses these commands while that worker owns the ledger.

The manual path has no autonomous scheduling,
parallel app-server multiplexing, lease expiry, cancellation, dynamic DAG
revision, automatic plan approval, or independent reviewer thread yet. A
persistent app-server daemon may be useful only after measuring the actual
thread lifecycle and failure modes. Do not treat a passing offline harness
test as a successful authenticated model turn.
