---
name: phi9t-pstack
description: "Apply pstack principles and playbooks when phi9t starts or the user asks for poteto style, /poteto-mode, or a pstack method such as swarm, interrogate, architect, how, why, unslop, blast-radius, statechart, formal verification or tdd."
---

# phi9t pstack

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people when working through this adapter.

Vendored copy of Lauren Tan's [pstack](https://github.com/cursor/plugins/tree/dc596cc050ee187d0a3d67360e764e4c8238f543/pstack)
0.15.51 (MIT; see [LICENSE](LICENSE)), pinned in `vendor.json`. The manifest records
the packaging patch and excluded Cursor-only or media-rendering items (`setup-pstack`,
`poteto-help`, `make-bot-ui`, `ketchup-video`, and `statechart/scripts/test`).
Refresh the selected files with `scripts/vendor.py refresh pstack` or `scripts/vendor.py sync`.
Start with [poteto-mode](poteto-mode/SKILL.md).

## Layout and read discipline

Use exact relative paths from this package root (`<dir>`):

- Sibling skills and principles sit at `<dir>/<name>/SKILL.md` (i.e. `../<name>/SKILL.md`
  from `poteto-mode/SKILL.md`), never under `poteto-mode/<name>/`.
- Playbooks sit at `<dir>/poteto-mode/playbooks/<title>.md`, never under `<dir>/playbooks/`.
- Worker instructions sit at `<dir>/poteto-mode/worker.md` and
  `<dir>/agents/poteto-agent.md`.

Read only the 1–3 skills or principles that genuinely shape a decision in the
current step. Once you have read `worker.md` or a leaf `SKILL.md` and captured
its constraints in your working notes, do not re-read unchanged copies on every
turn or after every compaction.

## Running it on Codex or TRAE CLI

Upstream targets Cursor. Map its runtime terms to the host instead of editing it:

- `Task` and `subagent_type: "poteto-agent"` mean the host's native child session
  (Codex subagent, TRAE CLI child session) with the poteto-agent text in its prompt.
  Use the host's own model names and reasoning levels; ignore Cursor model tables.
- `AskQuestion` is the host's user-question tool, or a plain question when none exists.
- `cursor-team-kit` skills (`deslop`, `control-cli`, `control-ui`) and `/setup-pstack`
  are optional. Use an installed equivalent, such as phi9t-verify for behavior checks,
  or do the step by hand. Missing ones never block the task.
- Repository instructions, permissions and landing policy outrank any playbook.
  For phi9t_stack work, [phi9t](../phi9t/SKILL.md) owns workspaces and landing.

## Skills

- [architect](architect/SKILL.md)
- [arena](arena/SKILL.md)
- [automate-me](automate-me/SKILL.md)
- [benchmark-checklist](benchmark-checklist/SKILL.md)
- [blast-radius](blast-radius/SKILL.md)
- [bro](bro/SKILL.md)
- [correct](correct/SKILL.md)
- [create-formal-verification-skill](create-formal-verification-skill/SKILL.md)
- [create-verification-skill](create-verification-skill/SKILL.md)
- [figure-it-out](figure-it-out/SKILL.md)
- [how](how/SKILL.md)
- [in-your-own-words](in-your-own-words/SKILL.md)
- [interrogate](interrogate/SKILL.md)
- [ketchup](ketchup/SKILL.md)
- [maintain-formal-verification-skill](maintain-formal-verification-skill/SKILL.md)
- [maintain-verification-skill](maintain-verification-skill/SKILL.md)
- [no-comments](no-comments/SKILL.md)
- [no-prose](no-prose/SKILL.md)
- [poteto-mode](poteto-mode/SKILL.md)
- [principle-attack-the-premise](principle-attack-the-premise/SKILL.md)
- [principle-boundary-discipline](principle-boundary-discipline/SKILL.md)
- [principle-build-the-lever](principle-build-the-lever/SKILL.md)
- [principle-encode-lessons-in-structure](principle-encode-lessons-in-structure/SKILL.md)
- [principle-exhaust-the-design-space](principle-exhaust-the-design-space/SKILL.md)
- [principle-experience-first](principle-experience-first/SKILL.md)
- [principle-explain-the-number](principle-explain-the-number/SKILL.md)
- [principle-fix-root-causes](principle-fix-root-causes/SKILL.md)
- [principle-foundational-thinking](principle-foundational-thinking/SKILL.md)
- [principle-guard-the-context-window](principle-guard-the-context-window/SKILL.md)
- [principle-laziness-protocol](principle-laziness-protocol/SKILL.md)
- [principle-make-operations-idempotent](principle-make-operations-idempotent/SKILL.md)
- [principle-migrate-callers-then-delete-legacy-apis](principle-migrate-callers-then-delete-legacy-apis/SKILL.md)
- [principle-minimize-reader-load](principle-minimize-reader-load/SKILL.md)
- [principle-model-the-domain](principle-model-the-domain/SKILL.md)
- [principle-never-block-on-the-human](principle-never-block-on-the-human/SKILL.md)
- [principle-outcome-oriented-execution](principle-outcome-oriented-execution/SKILL.md)
- [principle-prove-it-works](principle-prove-it-works/SKILL.md)
- [principle-redesign-from-first-principles](principle-redesign-from-first-principles/SKILL.md)
- [principle-separate-before-serializing-shared-state](principle-separate-before-serializing-shared-state/SKILL.md)
- [principle-sequence-verifiable-units](principle-sequence-verifiable-units/SKILL.md)
- [principle-subtract-before-you-add](principle-subtract-before-you-add/SKILL.md)
- [principle-test-behavior-not-implementation](principle-test-behavior-not-implementation/SKILL.md)
- [principle-type-system-discipline](principle-type-system-discipline/SKILL.md)
- [recall](recall/SKILL.md)
- [reflect](reflect/SKILL.md)
- [reframe](reframe/SKILL.md)
- [sharpen](sharpen/SKILL.md)
- [show-me-your-work](show-me-your-work/SKILL.md)
- [statechart](statechart/SKILL.md)
- [swarm](swarm/SKILL.md)
- [tdd](tdd/SKILL.md)
- [teach](teach/SKILL.md)
- [technical-writing](technical-writing/SKILL.md)
- [typescript-best-practices](typescript-best-practices/SKILL.md)
- [unslop](unslop/SKILL.md)
- [why](why/SKILL.md)
