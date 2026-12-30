# Harness Ablation — 2026-12-30

## Scope

This note records the public `phi9t_stack` slice of a harness ablation across
skills, runtime adapters and repository guidance. Host-local client configs,
MCP servers and third-party plugins are audited locally and never mutated by
package builds or installer runs.

## Changes

| Surface | Before | After |
|---|---|---|
| `AGENTS.md` | Duplicated policy prose, retired `TRAE CLI` references, hardcoded worker names, Git-only worktree wording | Concise owner index linking to canonical references, agent-agnostic wording, colocated Jujutsu (`jj`) primary workflow |
| `skills/phi9t/references/traecli.md` | Retired runtime adapter linked from `tools.md` | Removed; `tools.md`, `pocock-planning.md` and `guard.py` comments updated |
| `skills/phi9t/references/workspaces.md` | Git worktree sections listed before Jujutsu | `Automata and Jujutsu` promoted first; Git worktree sections scoped to Git-only projects (existing anchor preserved) |
| `scripts/stack.py` profiles | `full` (all `SKILL.md` entrypoints) and `focused` (top-level only) | Added `--profile minimal` (single `skills/phi9t/SKILL.md` router; all other entrypoints projected to `METHOD.md` with link rewriting) |

Vendored packages (`skills/phi9t-pocock/`, `skills/phi9t-pstack/`) remain
untouched so `scripts/vendor.py check` continues to match upstream pins.

## Why `--profile minimal`

Installing `phi9t_stack` with `--profile full` exposes nested vendor leaves as
separate `SKILL.md` entrypoints (`86` total including vendored subskills, `19`
top-level packages). Clients then accumulate manual per-skill suppression lists
(`enabled = false`, `name-only` overrides) to protect context budgets.

`--profile minimal` reduces discovered `SKILL.md` entrypoints to `1`
(`skills/phi9t/SKILL.md`) while keeping every sibling and vendored guide
reachable as `METHOD.md` and preserving all script bytes and executable modes.
Install and restore use the existing backup transaction and shadow-entry
refusal guards.

## Verification

- `scripts/stack.py check` passes for `full` (default), `focused` and `minimal`.
- `tests/test_focused.py` verifies `minimal` install, repeat no-op, cross-profile
  refusal, router link integrity, script bytes/modes, shadow-entry refusal and
  backup restore against the shipped catalog.
- Full verification (`./scripts/verify.sh`) results are recorded in the PR.
- No global roots, MCP configurations or user settings were modified.
