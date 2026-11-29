# Argonaut Codex executor scout

Base: 3e90b49. Codex CLI: 0.163.0. Host-native uv Python controller experiment,
not a qualification of Codex inside an Insula. No auth settings changed.

Observed initialize, model/list, thread/start and turn/start. The server returned
a list containing its default gpt-6.1-sol; refresh later failed (the listing is
not evidence of current model entitlement). The first scout turn failed with
workspace routing discovery unauthorized (401). A fresh server read the same
persisted thread and its failed turn. The second scout through the actual
controller stored thread and turn identities, terminal failed state and error,
refused verification and duplicate dispatch, and left the dependent task blocked.
Server logs identified invalid_jwt and failed token refresh. No model-generated
work or live acceptance was established. No additional retries until login repair.

Host artifacts are under the owned phi9t-executor-scout-20261128.oDx92g directory:
probe.py, probe-events.jsonl, probe-identity.json, live-plan.json and live.db.
Keep these local; no credentials or unrelated thread history were read.
The live verifier is a deliberate refusal control, not a completed workload.

Offline CLI tests drive a protocol fixture and real independent subprocess
verification. They cover DAG cycles, dependency gating, explicit retry, failure,
negative verification, and reading a turn after a simulated lost completion.
They do not qualify concurrent active servers, production artifact isolation,
lease recovery, model planning, or a successful authenticated turn.

Source gate: Ruff, type checks for existing typed programs, shellcheck, vendor
and package validation passed. The full suite was bounded at 75 seconds and
did not finish. It reported a pre-existing job test failure:
test_run_then_wait_reports_success_and_output expected running but observed
exited on a quick successful process. The same test failed in the untouched
3e90b49 checkout. Do not land until the gate is resolved and rerun.
The final targeted controller suite includes six passing cases, including a
corrupted byte-level artifact and completion notification before the start
reply. The pilot is not a full production scheduler or live three-role trial.
