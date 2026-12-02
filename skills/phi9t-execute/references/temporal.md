# Run a local Temporal mission

Use this opt-in backend on a trusted macOS or Linux host. It follows Pelagos's
[local SQLite pattern](https://github.com/phi9t/pelagos/blob/750386b4e941ee5ec88ce2091ec9ea4538bba7c5/embedded-go/README.md).
The [Temporal CLI development server](https://docs.temporal.io/cli/command-reference/server#start-dev)
runs in a separate foreground process and uses a private SQLite file. The
adapter uses the official Python SDK. It requires Python 3.11 or newer, uv,
Codex and the Temporal CLI with `--sqlite-pragma` support. The development
server has no client authentication. Use loopback on a trusted host.
The Pelagos Rust engine, multi-host failover and power loss need separate
qualification.

## Start an approved mission

Make a private scratch directory on a local disk. Prepare an approved plan
as described in the [manual controller guide](controller.md). Give each
implementation task its own worktree and choose an independent verifier.
Run the following from the source checkout. Set `state` to the private
directory with `plan.json`.

```sh
scripts="$PWD/skills/phi9t-execute/scripts"
uv run --locked python "$scripts/executor.py" --db "$state/mission.db" init "$state/plan.json"

temporal --disable-config-env --disable-config-file server start-dev \
  --ip 127.0.0.1 --port 17233 --headless \
  --db-filename "$state/temporal.sqlite" \
  --sqlite-pragma journal_mode=WAL --sqlite-pragma synchronous=FULL
```

In another terminal, set the same `scripts` and `state` values. Submit the
workflow, then start its worker. Run status commands from another terminal.

```sh
mission() {
  uv run --locked --script "$scripts/temporal_executor.py" \
    --db "$state/mission.db" --port 17233 "$@"
}
mission start
mission worker
# From another terminal with the same function
mission status
mission progress
```

The worker runs one task at a time, with prerequisites first. It invokes the
existing Codex app-server and verifier commands through the executor. Temporal
records workflow progress. The executor ledger owns task claims, Codex thread
and turn IDs, and verification receipts. An accepted task stays accepted after
a lost activity reply. Prompts, verifier commands and raw receipts stay in the
ledger. The workflow records task IDs and state.

`start` attaches to the existing run on repeat. `status` reports the run and
ledger states even while the worker is off. `progress` queries a running
workflow through its worker. The optional `--timeout` on `start` sets the
seconds per Codex operation and verifier for the lifetime of the run.
The workflow releases a dependent task when it receives the prerequisite's
accepted result from its activity.

## Resume after a stop

Restart the server with the same SQLite file and port and run `mission worker`
again. Preserve the workflow database and the mission ledger together. If the
server loses a bound run, `start` refuses to replace it. An activity interrupted
before Temporal receives its result can wait until its activity timeout before
Temporal invokes it again.

If the workflow reports a blocked task, stop the worker and confirm the
original app-server or verifier has exited. Inspect the task's attempt with
the [manual controller](controller.md). For a known thread and an uncertain
turn, run `reconcile ATTEMPT`. For a known failed, interrupted or rejected
attempt, the executor can authorize `dispatch TASK --retry`. A missing thread
ID or an interrupted verification needs investigation. The workflow preserves
the block until the ledger permits progress.

Restart the worker and run `mission resume`. The workflow rechecks the same
task. It verifies a completed turn and reuses an accepted receipt. A signal
alone cannot authorize another Codex launch.

The worker lock excludes a second worker and manual ledger mutations while
the worker runs. Keep the ledger at its original path on a local filesystem
and use the same host and user for recovery. The executor ledger retains
receipts independently of Temporal's completed workflow retention.

To reproduce the crash and refusal trial from source, first warm the locked
adapter environment with `uv run --locked --script "$scripts/temporal_executor.py" --help`.
Then run `uv run --locked python tests/qualify_temporal_executor.py /absolute/unused/path`.
