# Native CLI worker on OSS inputs

On 2026-12-28 Pacific, the Westphalia instance registered an OSS-only directory
agent with an absolute native CLI executable selected from its installed release.
The backend declares transport `codex-native` and uses
`exec_args` of the form `["exec","-c","model_provider=\"PROVIDER\""]`.
The chosen provider, native model, effort, executable path and agent instructions
live in the host instance. Keep its restricted worker lists unchanged. The native
CLI uses its existing sign-in and ignores user configuration for the run.
The launcher supplies no additional credential directory or transport grants.

A supervised read-only probe with the previous canonical CLI at `7346ff701f39`
and a provider-free configuration returned the exact requested marker in
11.65 seconds. Its native startup record showed CLI 0.180.0, the configured
provider, model and xhigh effort, on-request approvals and a session UUID.
This checked real model admission. It did not exercise the new permissions
or automatic receipt checks. The run ID is retained with host evidence.

The new path admits only direct OSS requests. A task must name a repository
in both the OSS manifest and the profile selection. A writable source directory
must be a registered jj workspace under the instance work directory. Supply
the workspace root with `--workdir`. Otherwise writes stay in the Estate and
approved OSS sources are read-only. A native permission profile requests
minimal platform reads and explicitly selected sources, without enabling
network access for shell commands. No provider handoff or extra directory
grant is admitted. Apply the host's normal approval rules.

Read `native_session` on the receipt for effective CLI version, provider,
model, effort, approval, sandbox and native session ID from the CLI preamble.
This is the native CLI report, not server-side inference telemetry. An
ephemeral native session ID does not imply that the session can resume.
A missing or mismatched native report prevents success even on process
exit zero. Task acceptance still requires the independent task checks.

`tests/test_agents.py` exercises synthetic startup records, mismatches, prompt
echoes, omitted fields, policy refusals and rejection of a task absent from
the public catalog. A live rollout also needs an independent artifact check
and a safe read-denial control outside the approved source set.
