# Install guards with human approval; delete superseded prose

Status: ready-for-human

Spec: `../spec.md`, Unit 1 acceptance. Depends on 01 and 02.

Add `scripts/stack.py --dry-run` output for the Claude Code PreToolUse hook,
the TRAE CLI `pre_tool_use` hook and the Codex `prefix_rule` file, and an
`--apply-guards` path with byte-identical backup and uninstall. A human runs
`--apply-guards`, because it changes runtime permissions. Afterwards remove the
prose landing and SSH warnings that the guard now enforces, from AGENTS.md
files and skills, citing this ticket.
