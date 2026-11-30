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

Authenticated model work and integrated Workbench acceptance remain pending.
The next host probe requires a working login. A live turn from within Vaso
requires an authorized Insula configuration with model endpoint access.
