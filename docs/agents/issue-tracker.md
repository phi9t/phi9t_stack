# Issue tracker

Use the repository's `TASK.org` for substantial features and durable plans.
Do not create per-feature `.scratch/<feature>/plan.org` files. Follow the [Org plan lifecycle](../../skills/phi9t/references/org-plans.md).
Read and update existing Markdown records in place for work they already own.

## Wayfinding operations

Use the plan heading as the map. Record decision tickets under Decisions
and implementation tasks under Tasks. Give each item a distinct heading.
Name blockers by heading. Claim an item by recording its owner and marking
it `ACTIVE`. A ready item is `TODO` and has no unfinished blocker or active
owner.

When a skill says to publish or update a local ticket, update its heading
in the Org file and commit the change. When it says to fetch a ticket,
read the heading and its history. Record discussion or decisions under
the relevant heading. Use the [triage vocabulary](triage-labels.md) as
the value of the `TRIAGE` property when triage applies.
