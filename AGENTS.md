# Working on phi9t_stack

Own shared skills and their installer for coding agents, not unrelated integrations. Start with [phi9t](skills/phi9t/SKILL.md); load only methods needed for the task. Use [shared architecture](skills/phi9t/references/architecture.md) as the canonical design guidance, not copies of its rules.

## Owners

- `skills/<name>/SKILL.md`: sole method entrypoint; specific trigger, plain `name`, JSON-quoted YAML `description`; package linked resources. Add independently useful methods only; use capability discovery, not model tables.
- `pyproject.toml`, `uv.lock`: pinned development checks; `VERSION`, `releases/`, [release procedure](docs/releases.md): release identity and promotion.
- `scripts/stack.py`: validation, installation profiles (full, focused, minimal), identity, backups and restoration. `legacy.json`: retire exact legacy matches only, never modified user content.
- `scripts/release.py`: deterministic bundles, safe unpacking and artifact qualification; no automatic tags, publishing or global installation.
- `skills/phi9t-land/scripts/land.py`: cooperative local landing, not scheduling or remote publication. `skills/phi9t-scrub/scripts/scrub.py`: policy-driven non-leaking screening; private policies stay outside this repository.
- `scripts/automata.py`, `scripts/automata_ops/`, `cohort/`, `formal/`, `scripts/run-tlc.sh`, [protocol](docs/automata-protocol.md): generic workspace, estate, mainline, model and delegation contracts. Private overlays never enter this repository.

## Change and verify

Follow [workspace policy](skills/phi9t/references/workspaces.md): task-owned checkout, managed Automata jj landing or the owning Git-only workflow, preserve concurrent work, verify the exact candidate, and integrate linearly within authority. Do not bypass failed gates. Leave unlanded work assigned with evidence and a next action. A draft is not delivery.

For package, installer or restoration changes use [repository verifier](.agents/skills/verify-phi9t-stack/SKILL.md). Run `uv sync --locked` and `./scripts/verify.sh`; exercise installer bytes, modes and side effects in isolated roots. No global installation or network calls in automated checks. Use [behavior map](docs/verification.md); update it when a journey changes.

[Dogfooding](docs/dogfooding.md) covers real entrypoints, success, refusal and restart paths. Record each surface as verified, failed, blocked or not run; a source gate is not a live trial or instruction-quality result. Retain dated evidence in `docs/evidence/`. Substantial method changes require realistic task trials when practical.

Never replace user-global customizations, change runtime permissions, publish or merge unrelated work without authorization. Report implementation, verification, installation and publication separately.

## Agent tasks

- Track substantial features in `TASK.org`, not `.scratch/`. Read [issue tracker](docs/agents/issue-tracker.md).
- Read [triage labels](docs/agents/triage-labels.md) before assigning status; use the five default roles.
- Read [domain guide](docs/agents/domain.md) before terminology/architecture exploration; use one context.
