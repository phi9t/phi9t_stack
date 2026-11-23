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

`tests/test_guards_install.py` (7 tests) passed on Forge IDE.

The operator installed it on 2026-11-23 (`guards.py apply`).

- **Claude Code:** live in the installing session.
  - A push of `main` by name was blocked with R1; a push naming the full SHA
    ran.
  - Its first day also exposed a false positive. Markdown backticks inside a
    quoted heredoc body were read as command substitution. Heredoc bodies are
    now data: only unquoted bodies are scanned for `$(...)` and backticks.
    Five table cases cover this.
- **Codex 0.169:** skips an untrusted hook in `codex exec`. With trust
  bypassed for one invocation, PreToolUse blocked the push and the scratch
  remote did not move.
- **TRAE CLI:** reads the file and needs the same trust. Its deny trial is
  still blocked by a backend stall: turns start and never get a response.
- **Prose:** Armada `976b5d3b` removed the AGENTS.md landing warning that the
  guard now enforces. That docs-only change ran `git diff --check` only.

Remaining: the operator trusts the hook in interactive Codex and TRAE
sessions, then the TRAE deny trial is rerun.
