# Codex-only executor trial

Status: in-progress
Owner: executor scout

Approved direction: planner / executor / worker; Codex app-server on Argonaut
manages thread lifecycle, phi9t_stack owns role and tool contracts.

Initial slice: local explicit DAG, atomic task claim, durable attempt and event
records, thread/turn identity, reconcile uncertain completion, independent
verification. No new daemon, no model table and no automatic landing.

Live model trial blocked by expired/invalid authentication (401 invalid_jwt).
Reauthenticate using the supported interactive Codex login, repeat the scoped
scout, then run planner -> executor -> worker on a real task. Do not mark
the overall experiment resolved until live behavior and integration pass.
