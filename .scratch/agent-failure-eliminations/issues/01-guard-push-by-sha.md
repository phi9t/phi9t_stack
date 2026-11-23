# Guard R1: push the default branch only by reviewed SHA

Status: resolved

Spec: `../spec.md`, Unit 1 (interface, parsing, R1).

Build `skills/phi9t/scripts/guard.py check` with the shared stdin contract,
the `shlex` splitter with nested `-c` recursion, rule G0 (unparsable means
deny) and rule R1. Include a table test: the two incident commands (a
`git merge --ff-only … | tail -1` followed by `git push origin main`, and the
`set -euo pipefail` variant) must deny; `git push origin <40-hex>:refs/heads/main`
and feature-branch pushes must allow.

Done when the table test passes in `./scripts/verify.sh` and a Claude Code
hook trial, in an isolated settings file, shows a denied push never runs.

## Resolution

`skills/phi9t/scripts/guard.py` implements the stdin contract, the nested
shell parser, G0 and R1, and also reads Claude Code's native hook payload.
`tests/test_guard.py` covers 19 denials (both incident commands verbatim,
minus paths), 10 allowed lookalikes, the Claude payload and malformed input.

Real Claude Code trial (2026-11-22), isolated `--settings` file with only
this PreToolUse hook, scratch repository with a bare remote:

- `git push origin main`: blocked with R1; the agent did not retry; remote
  stayed at its previous commit.
- `git push origin <full sha>:refs/heads/main`: allowed; remote advanced to
  that commit.

Command substitutions (`$(…)`, including inside double quotes, and
backticks) are checked too. This is deliberately conservative: a literal
`'$(git push …)'` inside single quotes is also denied.

Not installed: installing is ticket 05. Codex coverage awaits ticket 05.
