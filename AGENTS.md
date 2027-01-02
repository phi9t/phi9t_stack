# Working on phi9t_stack

Own shared skills, their installer, and release packaging for coding agents, not unrelated integrations. The Automata control plane lives in the separate `phi9t/automata` repository. Start with [phi9t](skills/phi9t/SKILL.md); load only methods needed for the task. Use [shared architecture](skills/phi9t/references/architecture.md) as the canonical design guidance, not copies of its rules.

## Owners

- `skills/<name>/SKILL.md`: sole method entrypoint; specific trigger, plain `name`, JSON-quoted YAML `description`; package linked resources. Add independently useful methods only; use capability discovery, not model tables.
- `pyproject.toml`, `uv.lock`: pinned development checks; `VERSION`, `releases/`: release identity and promotion.
- `scripts/stack.py`, `scripts/guards.py`: validation, installation profiles (full, focused, minimal), guards, identity, backups and restoration. `legacy.json`: retire exact legacy matches only, never modified user content.
- `scripts/vendor.py`, `vendor.json`: deterministic vendored skill synchronization and verification.
- `scripts/release.py`: deterministic bundles, safe unpacking and artifact qualification; no automatic tags, publishing or global installation.
- `skills/phi9t-land/scripts/land.py`: cooperative local landing, not scheduling or remote publication. `skills/phi9t-scrub/scripts/scrub.py`: policy-driven non-leaking screening; private policies stay outside this repository.

## Change and verify

Start engineering work inside an admitted Linux Insula; follow the shared
[execution policy](skills/phi9t/references/architecture.md#2-insula-execution).

Follow [workspace policy](skills/phi9t/references/workspaces.md): task-owned checkout, linear integration within authority, preserve concurrent work, and verify the exact candidate. Do not bypass failed gates. Leave unlanded work assigned with evidence and a next action. A draft is not delivery.

Run `uv sync --locked` and `./scripts/verify.sh`; exercise installer bytes, modes and side effects in isolated roots. No global installation or network calls in automated checks.

Never replace user-global customizations, change runtime permissions, publish or merge unrelated work without authorization. Report implementation, verification, installation and publication separately.

## Tasks

Track substantial skill-package and installer features in `TASK.org`, not `.scratch/`.
