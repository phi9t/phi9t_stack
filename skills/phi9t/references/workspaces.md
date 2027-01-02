# Workspace hygiene

Colocated Jujutsu (`jj`) is the primary workflow on managed Automata hosts; see
[Automata and Jujutsu](#automata-and-jujutsu) first. The Git worktree and merge
sections below apply only to Git-only projects.

Use trunk/mainline-based development. Resolve the repository's actual mainline
from its instructions and VCS configuration; do not assume its name is `main`.
Keep work small, coherent and short-lived. Land verified increments promptly
rather than accumulating a long-running branch or waiting for unrelated work.
Mainline landing is a mandatory coding-delivery step. Use
[land](../../phi9t-land/SKILL.md) for direct integration, a durable landing queue,
and salvage of interrupted or overlapping work. Unlanded work remains assigned
and delivery-incomplete; record an explicit blocker when integration cannot finish.

Perform workspace operations, source edits and candidate checks in the task's
[Insula](architecture.md#2-insula-execution). Use the existing authoritative
landing controller only for promotion/publication of the verified candidate.

## Automata and Jujutsu

Use Jujutsu for all repository operations on a managed host. The configured
repository under `repos/` owns the local default bookmark. Its working copy
should have an empty `@` with `@-` at that bookmark. Keep source edits in
task-owned workspaces under `work/`. Treat every staging clone as temporary.

1. Read host and repo guidance, check ownership, clean canonical state and
   default bookmark. On managed Automata installations use the existing
   `automata workflow prepare` or other explicitly authorized workspace
   procedure, pinned to the local canonical base even if upstream lags.
2. In that workspace, finish the change and record its full commit ID.
   Verify it against the exact canonical base. For an advancing landing,
   initialize a reviewed task whose `repo`, `base` and `candidate` match
   the repository and both full revisions. Its accepted result must carry
   that same `candidate`. Keep the ledger and checker files in durable
   operator-controlled storage. If the base changes, rebase only your
   change and obtain fresh acceptance for the new pair.
3. Promote via the owning Automata durable workflow and its commit-bound
   acceptance (or the explicitly authorized task-ledger landing path).
   Confirm with `automata land REPO COMMIT` and check `automata audit REPO`.
   `local_ok` covers the canonical checkout and staging checks.
   `bookmark_state` compares the checkout to the cached upstream bookmark.
   A clean local advance can pass with `ahead`. Audit still fails on
   behind, diverged, unknown or untracked state and a mismatched origin.
   Only a separately authorized publication changes upstream.
4. Before retirement, preserve unique work, ignored outputs and durable
   evidence. Check for active users and dependent workspaces. Forget only
   the integrated task workspace with `jj workspace forget <task>` before
   removing its directory.

## Work in a worktree (Git-only projects)

Do actual changes in a task-owned Git worktree on a short-lived branch, including
recipe scripts, docs and skill edits. Read-only inspection needs no new worktree.
Inspect status, branch, base and worktree ownership first. Reuse a suitable
task-owned worktree when one exists; otherwise create one from current mainline.
Use the runtime's managed worktree tools when available. Follow the repository's
branch naming convention. Give concurrent writers separate worktrees/branches.

Keep the mainline checkout available for integration. Preserve user changes and
other agents' work; do not stash, reset or move them to manufacture a clean tree.
A worktree does not isolate ignored outputs or external resources automatically;
give builds, databases and temporary state explicit ownership as well.

## Integrate frequently and land linearly (Git-only projects)

Refresh mainline, then rebase the task branch onto its current tip. Resolve
conflicts in the task worktree and rerun affected checks on the rebased result.
Use cheap checks for early feedback and the real end-to-end path for final
acceptance of executable behavior. Rebase changes source identity; an earlier
verification receipt does not automatically qualify the rebased candidate.

Land through fast-forward integration only. Keep mainline history linear, with
no merge commits. Use the repository's required review, CI and publication path
while preserving that result. A local integration uses `git merge --ff-only`
against the verified task tip in a clean, appropriately owned mainline checkout.
If mainline moves, refresh, rebase and verify the affected result again. Never
force mainline backward or bypass a failed fast-forward to land stale work.

Rebase only task history that is safe to rewrite. Preserve other contributors'
commits and published history. A policy to land promptly does not authorize
force-pushing shared branches, bypassing required review or publishing outside
the task's authority. Report implementation, verification and landing separately.

After confirmed integration, retire the task worktree and branch when no longer
needed. Preserve uncommitted work and useful ignored artifacts before cleanup;
use recoverable managed archival when available. An open task or an unlanded
branch is not abandoned work merely because it is old.
