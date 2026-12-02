# Local Temporal executor qualification

The pilot adopts Pelagos's local SQLite and execution-journal split.
[Pelagos's Go embedding trial](https://github.com/phi9t/pelagos/blob/750386b4e941ee5ec88ce2091ec9ea4538bba7c5/embedded-go/README.md)
used the upstream server with a SQLite WAL and FULL synchronization. This pilot
uses that upstream server through the Temporal CLI. The Mac had under 400 MiB
free at setup. It already had the CLI, so this trial skipped a native engine
build. The Python SDK is pinned separately from the manual executor.

## Observations

The trial ran on Apple Silicon macOS with Temporal CLI 1.6.2, server 1.30.2,
Temporal Python SDK 1.37.0 and Codex CLI 0.172.0. It used a headless, loopback
server and private scratch paths.

| Trial | Observation |
|---|---|
| Two real Codex tasks | An authenticated producer wrote `3,5,8,13` and a newline. A second thread computed the SHA-256 in a separate worktree. Both ledger receipts had verifier exit code 0. Temporal history contained two activity completions and one workflow completion. |
| Lost activity reply | The fixture paused the server before releasing the first verifier. The first task was accepted in SQLite and the second had zero launches. The test killed the server and worker process group. After reopening the same databases, the original run had zero recorded activity completions before the worker restarted. It then completed with two activity completions and exactly one Codex launch per task. |
| Worker ownership | A second worker and a manual reconcile command were refused while the first worker owned the ledger. The test confirmed the lock was released before recovering. |
| Lost thread identity | The app-server fixture dropped the thread creation reply. The ledger stayed in `dispatching`. A resume signal ran another activity, with zero additional launches. Manual reconciliation and retry were refused and the dependent task stayed pending. |
| Corrupted artifact | The independent verifier rejected the first attempt. The resume signal did not start a second attempt. An explicit manual retry produced valid bytes, and the same workflow accepted the retry and its dependent. |
| Empty workflow store | A different SQLite file at the same endpoint refused to start a replacement for an already bound run. |
| Installed skill | The disposable installation exposed the locked adapter CLI. The installer verified 209 managed files after the adapter ran, and reinstall reported unchanged. Generated Python cache files were outside the managed catalog. |

The real checkpoint's SHA-256 was
`9426b6e6a704e58516591769c42f9d79d43dab8ee58bac93ad4f215aa48b82da`.
The live run supplied model and verifier evidence. The crash and refusal
controls used a deterministic Codex protocol fixture and real Temporal state.

Run the controls with the commands in the
[verification map](../verification.md). The [operator guide](../../skills/phi9t-execute/references/temporal.md)
describes the manual recovery path. Qualification covers a single macOS host.
Linux, the in-process Pelagos engine, power loss and cross-host recovery were
outside this trial.
