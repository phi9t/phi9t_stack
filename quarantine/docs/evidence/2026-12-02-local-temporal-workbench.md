# Workbench Python and Rust through local Temporal

The trial used the installed `phi9t-execute` adapter from stack commit
`12e8a790d93558bd8f899e869ba4ba75a4280822`. The workload was the
`profiles/engineering/example` Python release index and Rust ledger from
Insula Workbench commit `ed09e2cd7c58236453b896b51d620e055e6d135e`.
A private Mac checkout supplied the reference bytes. A separate writable
worktree held the trial edits.

Temporal CLI 1.6.2 ran its server on loopback with SQLite WAL and FULL
synchronization. Codex CLI 0.172.0 ran live app-server turns. The verifier used
macOS Python 3.12.10, uv 0.7.8, the hash-checked `packaging==25.0` wheel, and
Rust 1.90.0 with the locked `itoa==1.0.18` crate. After acquiring the wheel,
application commands used the local wheel and Cargo caches offline. This
trial exercised native macOS application code and Temporal coordination.
The Linux Bundle, Estate and payload owner were outside its scope.

## A real failure and recovery

The first Codex turn completed, and the Python tests and application passed.
Rust's linker rejected architecture entries in the default macOS 27 SDK
stubs. The verifier exited nonzero. Temporal kept both dependent tasks
pending, with no Codex attempt for either.

A direct diagnostic passed with Rust 1.90.0 and the installed macOS 15.4 SDK.
The operator selected that SDK through `SDKROOT` for the scratch trial and
left the system default and the verification assertions intact. The operator
reopened the same Temporal store, explicitly retried the rejected task through
the executor CLI, then started the worker and signaled `resume`. The second
attempt passed its verifier in the original workflow run
`01a23935-fddd-7a4c-9e88-e640c59d9f5b`.

## Reconnect check on macOS

The first reconnect passed both language suites and produced the correct
application outputs. Cargo reported both packages as fresh. The verifier
rejected the top-level executable's changed inode. The executable hash and
modification time were identical. The local verifier was updated to check
the actual linked artifact in Cargo's `deps` directory before and after the
warm build, as well as the output executable's hash and modification time.
The executor retried reconnect explicitly and resumed the same workflow.

## Accepted workload

| Task | Python release index | Rust ledger |
| --- | --- | --- |
| Initialize | Four tests passed. Output was `["1.2", "1.10", "2.0"]`. | Three unit tests and one doc test passed. Output was `v1:42`. |
| Edit | A live Codex worker added `2.0rc1`. The verifier checked the exact input bytes, then the four tests and sorted output. | The same worker changed the revision to `v2`. The verifier checked the source bytes, ran the tests and observed a new executable hash and output `v2:42`. |
| Reconnect | A fresh venv installed from the retained offline cache. The tests and updated output matched. | Cargo reported both packages fresh. The linked artifact kept its inode, modification time and SHA-256. The executable still printed `v2:42`. |

Temporal history recorded five completed activities in the original run.
Two returned rejected task states. The final ledger had one accepted
attempt for each of the three tasks. Temporal completed the original run.

A second local run added an extra valid version, `0.1`, to a separate copy of
the Python input. The Python unit suite passed, but the executable produced an
unexpected sorted list. The artifact check rejected that result, and Temporal
left the dependent task pending with zero attempts. The Temporal server and
worker were stopped after collecting both histories.
