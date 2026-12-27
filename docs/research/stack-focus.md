# How much guidance should an engineering agent load?

27 December 2026 · [Operator trials](self-check/decisions.md) · [Results](../evidence/2026-12-27-stack-focus.md) · [Behavior map](../verification.md)

A person asking whether to retry a timed-out upload needs to know which run
the service saw. A person asking why the uploader is slow needs to know which
work the timer covered. Both prompts mention the same program. They need
different evidence. Choose the method by the unresolved fact.

## Start from the cost of being wrong

An engineering action changes a state someone relies on. Before changing it,
identify the observer, the permitted effect and an observation that would
contradict success. The operator might be a caller checking a response, a
consumer reading an accepted artifact or an owner reviewing a proposed change.
A timeout gives the operator less information. It gives the agent no extra
authority.

Four decisions follow.

1. **Which fact is missing?** A caller who wants an explanation may already
   have all the facts. Answer and stop. An unfamiliar failure needs a reproducer
   before a design proposal. An absent decision can justify a plan. A known
   change needs a short path to its test.
2. **Which information could change the next action?** Load that part of the
   method. Keeping the rest addressable matters. Removing recovery instructions
   to save context would make a rare and expensive mistake more likely.
3. **Who can establish the result?** Workers can propose an answer. A trusted
   check must be able to disagree. A score is useful when alternatives have
   different degrees of merit. A missing row, unauthorized write or wrong run
   invalidates the corresponding claim regardless of that score.
4. **What must survive interruption?** Store the stable task, changing attempt,
   actual effects, input and result identities, checks and next owner. A later
   reader can reconstruct an action from this evidence. Conversation summaries
   provide useful orientation and can also go stale.

These are design judgments. The source evidence below explains where they
came from, and the trials limit what we can claim locally.

## Where the two engineering toolkits help

We inspected this stack at `e22473b7b8a6df0c332b1e20be6c642efe1de327`.
It already includes [Lauren Tan's pstack at dc596cc](https://github.com/cursor/plugins/tree/dc596cc050ee187d0a3d67360e764e4c8238f543/pstack)
and a [selection from Matt Pocock at 3e16bfa](https://github.com/mattpocock/skills/tree/3e16bfae7f8810fc16e49adce5e7fe0773c79762).
The linked upstream methods below are comparisons with public main read on
27 December. A link to main can move. Neither package pin changed.

| Question | Evidence from the methods | Decision here |
|---|---|---|
| What should interrupt a repair loop? | [Poteto mode](https://github.com/cursor/plugins/blob/main/pstack/skills/poteto-mode/SKILL.md) calls out consecutive failures sharing one premise. [Diagnosing bugs](https://github.com/mattpocock/skills/blob/main/skills/engineering/diagnosing-bugs/SKILL.md) starts from a discriminating failure and returns to the original case. | After two failed patches, write down their shared assumption. Probe it before spending a third attempt. Keep the earlier counterexamples. |
| What belongs in a plan? | [Wayfinder](https://github.com/mattpocock/skills/blob/main/skills/engineering/wayfinder/SKILL.md) organizes decisions. [To Tickets](https://github.com/mattpocock/skills/blob/main/skills/engineering/to-tickets/SKILL.md) identifies deliverables and blocking edges. [TDD](https://github.com/mattpocock/skills/blob/main/skills/engineering/tdd/SKILL.md) exercises one behavior at a time. | A ticket describes a usable slice. Name the accepted input another ticket consumes. Keep unresolved design decisions separate from work ready to run. |
| What does a reviewer need? | [Pocock's review](https://github.com/mattpocock/skills/blob/main/skills/engineering/code-review/SKILL.md) separates compliance with the request from local conventions. [Interrogate](https://github.com/cursor/plugins/blob/main/pstack/skills/interrogate/SKILL.md) asks for a concrete reproduction. | First look for a contract violation. Show the actual bad response, trigger and consequence. Give preferences less weight. A reviewer may find a bug without permission to edit it. |
| What should an agent read? | [Writing for agents](https://github.com/mattpocock/skills/blob/main/skills/productivity/writing-for-agents/SKILL.md) distinguishes universally needed steps from conditional references. [pstack](https://github.com/cursor/plugins/blob/main/pstack/README.md) supplies a large set of practices and a strong operating style. | Let the caller request a specific practice. Load the complete style only when requested. A host's permissions, available tools and model choices still govern. |
| What qualifies an improvement? | [pstack's benchmark checklist](https://github.com/cursor/plugins/blob/main/pstack/skills/benchmark-checklist/SKILL.md) asks whether useful work finished. Its [evaluation playbook](https://github.com/cursor/plugins/blob/main/pstack/skills/poteto-mode/playbooks/eval.md) uses paired tasks, negative controls and ablations. | Hold inputs fixed and compare outputs first. Count missing answers. Separate a cheaper route from a better answer. Test whether an unrelated request gets dragged into the machinery. |

Two more differences matter when work lasts overnight.
[Pocock's handoff](https://github.com/mattpocock/skills/blob/main/skills/productivity/handoff/SKILL.md)
is a dated, temporary summary pointing to existing artifacts.
[Tan's idempotence principle](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-make-operations-idempotent/SKILL.md)
asks what a second execution would see after each possible interruption.
A temporary summary is useful for orientation. A supervisor receipt and an
immutable result answer what actually happened. When an upload may already
have committed, the safe continuation can be an observation, with no second
write at all.

[Pocock's retrospective](https://github.com/mattpocock/skills/blob/main/skills/engineering/retro/SKILL.md)
asks whether an existing check was left disconnected.
[Tan's correction workflow](https://github.com/cursor/plugins/blob/main/pstack/skills/correct/SKILL.md)
favors structural fixes and replaying a known failure. This distinction
changed two fixes here. The task scheduler already knew how to resume after
a checker failure. We connected that operation to the installed router.
The installer lacked a way to notice an unmanaged entry at a relocated
path. We added the missing check and reproduced the failure on disk.

The main disagreement concerns how much to prescribe. A comprehensive
workflow helps a team share conventions. Loading that workflow on every
request introduces extra choices and can import assumptions about other
hosts. The adapters retain the methods and translate the entrypoints.
An upstream suggestion to publish tickets, contact a person or pick a model
does not grant that authority here.

## What the labs' evidence changes

### Discovery and reading are two different problems

[OpenAI's Codex skills documentation](https://developers.openai.com/codex/skills/)
describes a change in CLI 0.176.0. Names and locations appear by default,
descriptions can be absent and the available list is bounded.
[Anthropic's account of Agent Skills](https://www.anthropic.com/research/equipping-agents-for-the-real-world-with-agent-skills)
describes a metadata-first system that reads a skill body on demand. The
runtime determines which signal is visible. Writing a better description
alone cannot solve a problem in a names-only list.

[OpenAI's skills guidance](https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra)
favors a small root for multiple workflows. Its
[OSS maintenance example](https://developers.openai.com/blog/skills-agents-sdk)
gives workflows narrow outputs and puts repeatable work into scripts.
[Anthropic's context engineering article](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)
explains why just-in-time retrieval needs good cues and reliable tools.
The focused profile changes file discovery. The short router changes what a
reader opens next. We can check these independently.

There is a cost. In a focused install, a person who types a nested command
directly may no longer find it. The original profile stays the default.
[OpenAI's shell and skills article](https://developers.openai.com/blog/skills-shell-tips)
reports a triggering regression at Glean that improved with boundary
examples. That partner result motivates tests for missed triggers. It cannot
predict what will happen in a different runtime.

### Control the effects. Leave room to reason.

[OpenAI's harness engineering report](https://openai.com/index/harness-engineering/)
describes a short repository map, versioned plans and mechanical checks.
[Anthropic's effective agents article](https://www.anthropic.com/research/building-effective-agents)
distinguishes predetermined workflows from decisions a model makes at runtime.
The hybrid here gives the database exclusive control over task claims and
saved results. The reader decides which uncertainty to investigate. A second
prompt telling an agent to be careful cannot serialize two writers.

[Anthropic's earlier long-running harness](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)
used progress records, focused changes and end-user tests to counter premature
completion. Its [later application experiments](https://www.anthropic.com/research/harness-design-long-running-apps)
removed sprint structure on a more capable model and used a later evaluation
pass. The experiments changed scope and cost. They do not establish one best
review frequency. Retain an independent check where work becomes eligible for
consumption. Measure the value of additional reviews against actual incidents.

[When to fold subagents into the main loop](https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop)
argues that stages drawing on the same working context can benefit from staying
together. [Unhobbling agent harnesses](https://claude.dev/blog/unhobbling-agent-harnesses/)
demonstrates the cost of redundant checks and mandatory specialists on a toy
support task. Independent review here caught an unmanaged nested entry that
the installer initially accepted. Keep that kind of independent challenge.
Use a separate worker when it has an independent question, bounded context,
necessary permissions or disjoint work.

### A grader can also be wrong

[OpenAI's skill evaluation guide](https://developers.openai.com/blog/eval-skills)
separates prompts, traces, artifacts and checks. [Anthropic's evaluation
guide](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)
separates the final state from an agent's account of it. A reader naming the
right command tests guidance. A real interrupted verifier resuming the saved
result without another launch tests the scheduler. Record both.

In [OpenAI's audit of coding evaluations](https://openai.com/index/separating-signal-from-noise-coding-evaluations/),
human reviewers flagged 249 of 731 tasks while the automated process flagged
200. That difference cautions against treating an automatic verdict as truth.
[Anthropic's evaluation design account](https://claude.dev/blog/automating-eval-design-and-hillclimbing/)
recommends testing the grader, holding cases back and changing one variable
at a time. Include valid alternatives to catch an overly rigid oracle and
plausible wrong answers to catch a permissive one.

[Anthropic's skill-creator article](https://claude.com/resources/articles/improving-skill-creator-test-measure-and-refine-agent-skills)
distinguishes teaching a capability from maintaining a preference. Periodically
run the former without the skill. Retire unnecessary instructions when the
unaided reader reliably succeeds. For the latter, test the preference itself,
such as whether an operator preserves a project's existing ledger.

[OpenAI's oversight study](https://openai.com/index/human-oversight-of-ai-research/)
found researchers often missed consequential agent decisions in retrospective
questions. This motivates a short handoff that makes the choice and remaining
uncertainty easy to find. The study did not measure this handoff format.

## Limits and next comparison

An install with fewer registered files can still consume more context if
the reader wanders. A shorter guide can still cause worse decisions. A fair
comparison needs fresh sessions, the same model and tool budget, independent
task outcomes, actual prompt usage, latency and error rates. Test the old
install, the revised full install, the focused install and the unaided host.
Keep a separate unseen set drawn from new incidents. Report regressions by
case, including missing answers and any forbidden effects, before computing
an aggregate. A correct abstention counts as success where authority ends.
