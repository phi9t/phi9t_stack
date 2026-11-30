# Codex-only executor trial

Status: manual role handoff accepted on Argonaut
Owner: phi9t_stack executor trial

Approved direction: planner / executor / worker; Codex app-server on Argonaut
manages thread lifecycle, phi9t_stack owns role and tool contracts.

Initial slice: local explicit DAG, atomic task claim, durable attempt and event
records, thread/turn identity, reconcile uncertain completion, independent
verification. No new daemon, no model table and no automatic landing.

The [Argonaut follow-up receipt](../../docs/evidence/2026-11-29-argonaut-insula-executor.md)
records a successful authenticated role handoff and independent acceptance of a
Workbench evidence audit. The Vaso Insula ran Codex app-server, recovered an
interrupted turn, and independently executed the accepted audit scripts.

An app-server read during active dispatch can report an interruption before the
original turn completes. Confirm the original dispatch has stopped before
reconciliation. The trial owner retains the mission state on Argonaut. A live
model turn in Vaso requires an authorized profile with model endpoint access.
