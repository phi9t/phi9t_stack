# Argonaut Insula executor follow-up

The controller under test came from `231c298d509ecd6f4be87264cea1099141b3d636`.
Both Argonaut probes used Codex CLI 0.163.0 and app-server stdio.

| Environment | Probe | Observed result |
| --- | --- | --- |
| Argonaut host, existing Codex setup | `initialize`, `thread/start`, `turn/start`, `thread/read` | The turn failed with workspace routing discovery HTTP 401. `codex login status` reported a ChatGPT login. |
| Vaso Insula, scratch Codex home | `codex --version`, `initialize`, `thread/start`, `thread/read` | Codex started. The app-server returned the same thread ID on readback. |
| Vaso Insula, scratch controller database | `init`, `ready`, `dispatch planner`, then `status` and `reconcile 1` in a new Insula command | Dispatch timed out with the thread and turn IDs recorded. A new app-server read the same turn as interrupted. Verification and duplicate dispatch exited 2. `ready` returned an empty list. |
| Vaso Insula, network probe | Enumerate network interfaces and resolve `chatgpt.com` | Only the loopback interface was present. DNS resolution failed. |

The host probe is in `/mnt/data_infra/playground/workspace/phi9t-executor-check.sKKp4L`.
The Insula database and controller logs are under
`/vaso/tmp/phi9t-codex-insula-20261129/controller-18xnoqfa`.
The scratch binary matched the host binary's SHA-256
`399ff69c431c066e40de318fba45c2b07f45a76b19939d247ee4828fc70c4215`.
The Insula probes used empty Codex homes and left the host login in place.

The unchanged `3e90b49` quick-job test failed on Argonaut Linux because
`job run` returned an already-exited receipt. A quick subprocess can finish
before the launcher reads the receipt. The test now permits both successful
initial states and still checks `job wait` output, the final state, and exit code.

The account owner refreshed the Argonaut host login after the first probe.
A fresh app-server completed the original sum task and returned 16. The
successful probe is in the Argonaut workspace under
`phi9t-executor-authenticated.0OrPoF`. A live turn from within Vaso still
requires an authorized Insula configuration with model endpoint access.

## Authenticated Workbench evidence audit

Workbench main `ed09e2cd7c58236453b896b51d620e055e6d135e` already had
qualified Python and Rust execution. On Argonaut, the public
`scripts/editor.py replay` command passed against the retained
`.local/editor-04` deployment. The evidence checkout at `b7235bb` has
the same Git tree as Workbench main. The audit used copies of seven retained
engineering evidence files. Their hashes matched the source before and after
acceptance.

One read-only Codex planner used the scout evidence to define an audit of
Python prerelease ordering and Rust executable reuse. A separate read-only
executor turn produced a graph with two parallel workers and an integrated
audit. The operator validated the graph, pinned the verifier and dispatched the
workers using the controller. The two worker dispatches used separate stdio
app-server processes and one SQLite database. The integrated audit became ready
only after both worker verifiers passed.

| Artifact | Identity |
| --- | --- |
| Python worker commit | `0d0054f02324735123b3524211f367086821c17f` |
| Rust worker commit | `0d5056938132a01d4914b3d6c4e43446ba5efc59` |
| Combined Workbench scratch commit | `a6e6a4c5f188ae4299b1829499029c5c0eaad29f` |

Both workspace-write workers committed in separate scratch clones because the
linked worktree Git metadata was read-only. The operator imported the exact
worker commits and composed them in a third Workbench worktree. A separate Codex
reviewer inspected the code and receipts. The controller then ran the independent
verifier against the combined commit and marked all three tasks accepted. The
same committed scripts passed all six cases again inside the offline Vaso Insula.

| Case | Python verifier | Rust verifier |
| --- | --- | --- |
| Retained evidence copy | Exit 0 | Exit 0 |
| Altered observation | Exit 1 for reversed prerelease ordering | Exit 1 for a changed reconnect inode |
| Missing engineering receipt | Exit 2 | Exit 2 |

The reviewer found that the Rust verifier could bind the reconstructed guest
report to the phase digest, as the Python verifier does. The Rust result covers
the captured output and executable identities. The combined audit covers
recorded observations. The public replay checks the existing deployment, which
already has its own retained execution receipt.

A restart test recovered all five authenticated turns after their dispatches
ended. An earlier read through a second app-server reported the live Python turn
as interrupted. The original server later returned completed for the same turn.
The operator waited for the original dispatch and retained its terminal result.
The live trial therefore requires that dispatch has stopped before reconciliation.

The Argonaut workspace directory `phi9t-workbench-role-trial.yyVWAE` retains
both planning turns, `approved-plan.json`, `mission.db`, worktrees, verifier
and acceptance receipts. Vaso retains the independent repeat in
`/vaso/tmp/phi9t-codex-insula-20261129/workbench-audit.XMjh58/insula-acceptance.json`.
The Workbench commits are trial artifacts. The trial used manual dispatch and
integration. It did not exercise autonomous wake-up, a fresh deployment,
an all-agent restart, or comparative cost and throughput.
