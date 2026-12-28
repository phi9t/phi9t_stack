# RFC 001: Evidence-driven agent engineering with Automata

**Status:** Proposed · **Date:** 2026-12-28

Use Automata as it exists today. Ship real features, hold them to a high
standard, and improve the engineering tools only when actual work exposes
a bottleneck.

## Track features, not agent steps

Keep `TASK.org` in each owning repository focused on a small list of
substantial features. For each feature, record why it matters, what users
should be able to do, and measurable criteria for calling it done. Scouts,
design decisions, fixes, reviews, and deployments are small units of work
that advance those features, not separate roadmap entries. Keep work
tracking separate from run logs: `TASK.org` tracks what is being built,
while `~/automata/runs/` holds automatic execution receipts. Do not create
per-feature `.scratch/<feature>/plan.org` files.

## Choose the lightest tool

Pick the smallest next unit that advances the feature.

- **Direct work:** Default for routine investigations, small edits, and
  reviews when you have the required access. Use the repository's tests.
- **`automata delegate`:** Assign bounded work to an authorized worker
  when expertise, access, or parallelism warrants it. The caller sets the
  objective and checks the result; `automata` (`scripts/automata.py`) is
  the supervisor that enforces worker/model policy before launch and
  records receipts.
- **`automata task`:** Use for consequential or multi-step work that
  benefits from durable dependency tracking and hard acceptance checks.
  Follow the existing [task contract](../automata-tasks.md); do not impose
  its plan, artifact, and checker machinery on routine work.

Use Pelagos for durable execution when needed and qualified, Ciel for
compute, and Vignette for contracts that benefit from formal verification.
None is a mandatory layer of everyday engineering.

## Verify and land

Verify the actual behavior independently before calling it done. Match
the depth of verification to the risk; a passing build or worker assertion
alone does not establish a feature. Reconcile uncertain attempts before
retrying.

Land verified changes in canonical `repos/`. Before retiring anything
in `work/`, check for unique evidence, unlanded changes, and active
consumers. Follow the workspace's `AGENTS.md` and
[repository instructions](../../AGENTS.md) for existing policy.

## Improve through real work

Ship the next two or three real features cleanly through this workflow.
When a concrete bottleneck repeats, fix it in the owning tool and verify
that the next feature benefits. No new scheduler, state model, or workflow
qualification programme is a prerequisite.
