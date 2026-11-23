# Install guards with human approval; delete superseded prose

Status: in-progress

Spec: `../spec.md`, Unit 1 acceptance. Depends on 01 and 02.

Provide `scripts/guards.py plan|apply|uninstall` for the Claude Code, TRAE CLI
and Codex PreToolUse hook files. Installing changes runtime permissions, so it
needs the operator's approval. Afterwards, citing this ticket, remove the
prose landing and SSH warnings that the guard now enforces from AGENTS.md
files and skills.

## Resolution

`scripts/guards.py plan|apply|uninstall` merges one PreToolUse entry into
each harness's hook file. Claude Code, TRAE CLI and Codex all read the same
format:

- `~/.claude/settings.json`;
- `~/.trae/cli/hooks.json` (TRAE no longer reads `.trae/hooks.json`);
- `~/.codex/hooks.json` (Codex 0.169 supports PreToolUse).

`apply` is idempotent, backs each file up first, and keeps unrelated
settings. `uninstall` removes exactly the guard entries. The hook runs
`/usr/bin/env python3 <guard> check`.

The guard reads all three payload shapes:

- TRAE sends `{tool_name: Bash, tool_input: {command}}`, captured in a real
  TRAE session;
- a payload with no command (another tool) is allowed;
- an argv list is joined before parsing.

`tests/test_guards_install.py` (6 tests) passed on Forge IDE.

Remaining:

- install the stack so the guard exists at
  `~/.agents/skills/phi9t/scripts/guard.py`, then run `apply`;
- a TRAE deny trial (a TRAE backend stall blocked it on 2026-11-22);
- a Codex trial;
- the TRAE hook trust prompt;
- deleting the superseded prose.
