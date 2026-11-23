# Guard R1: push the default branch only by reviewed SHA

Status: ready-for-agent

Spec: `../spec.md`, Unit 1 (interface, parsing, R1).

Build `skills/phi9t/scripts/guard.py check` with the shared stdin contract,
the `shlex` splitter with nested `-c` recursion, rule G0 (unparsable means
deny) and rule R1. Include a table test: the two incident commands (a
`git merge --ff-only … | tail -1` followed by `git push origin main`, and the
`set -euo pipefail` variant) must deny; `git push origin <40-hex>:refs/heads/main`
and feature-branch pushes must allow.

Done when the table test passes in `./scripts/verify.sh` and a Claude Code
hook trial, in an isolated settings file, shows a denied push never runs.
