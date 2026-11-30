# Codex-only executor trial

Status: in-progress
Owner: executor scout

Approved direction: planner / executor / worker; Codex app-server on Argonaut
manages thread lifecycle, phi9t_stack owns role and tool contracts.

Initial slice: local explicit DAG, atomic task claim, durable attempt and event
records, thread/turn identity, reconcile uncertain completion, independent
verification. No new daemon, no model table and no automatic landing.

The Argonaut host still returns HTTP 401 on a fresh model turn. The Vaso
Insula can run Codex app-server and reconcile an interrupted turn after
restart. The tested Insula exposes only loopback networking. See the
[Argonaut follow-up receipt](../../docs/evidence/2026-11-29-argonaut-insula-executor.md).

Next action for the trial owner: after the Argonaut account login is refreshed,
repeat the scoped host probe and run the planner, executor, and workers on
Workbench L1. A live in-Insula trial requires authorized model endpoint access
from the Insula. Complete independent workload acceptance before closing the
experiment.
