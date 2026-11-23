# Eliminate recurring agent failure modes with tools and guards

Status: ready-for-agent

## Problem

A mining pass over 1,733 local agent transcripts from 2026-10-25 to
2026-11-22 found 131 recurring failure modes. TRAE CLI, Codex, Cursor and
Claude Code all show them. Raw mining is private and stays in
`~/workspace/traj/target/private/failure-mining-20261122/`. Counts below are
tool calls, not incidents.

| Cluster | Calls | Sessions | This spec |
| --- | ---: | ---: | --- |
| A Polling background work | 1,887 | 103 | `job` |
| B Shell probes where expected absence is a failure, compound bundles | 1,612 | 387 | `probe` |
| D Long commands, timeouts, interrupts | 396 | 215 | `job` |
| J Raw SSH routes and unmanaged auth | 106 | 64 | guard R2 |
| K Landing and git state, including two pushes of unreviewed commits | 94 | 55 | guard R1 |

Prose guidance did not prevent these failures. The clearest case: an agent
shell silently disabled `set -e`, so a failed `git merge --ff-only` was
followed by `git push origin main`, which published another session's commit.
This happened twice. Each fix below is a tool that makes the right path one
call, or a guard that makes the wrong path impossible.

## Non-goals

- Harness internals: event-driven waits inside TRAE and Codex, output spill
  files, skill injection by content hash, patches bound to file digests,
  exec-JavaScript checking. Report these upstream.
- Repository entry points and private caches (clusters E and F). DevX owns
  them; see Dependencies.
- New prose rules in AGENTS.md or skills. Each unit deletes the guidance it
  replaces.

## Unit 1: `phi9t-guard`, a pre-execution command guard

One program decides allow or deny for a proposed shell command. Hooks in each
harness call it, so every runtime shares one rule set and one test table.

### Interface

`guard.py check` reads one JSON object on stdin:
`{"tool": "Bash", "command": "<string>", "cwd": "<path>"}`. It exits 0 to
allow. It exits 2 to deny and prints one line to stderr: the rule ID, the
reason, and the replacement command. It never runs the command. It uses only
the standard library and needs no network.

The Claude Code PreToolUse hook (matcher `Bash`) and the TRAE CLI
`pre_tool_use` hook adapt their native payloads to this input. Codex gets
equivalent `prefix_rule(..., decision="forbidden")` entries, with `match` and
`not_match` examples, as a best-effort layer. Codex sees only argv prefixes,
so its coverage is reported separately.

### Parsing

Split the command with `shlex` into simple commands on `;`, `&&`, `||`, `|`,
`&` and newlines. Recurse into `bash -c`, `sh -c` and `zsh -c`/`-lc` script
arguments, and into `env VAR=... cmd`, `command`, `exec` and `nohup`. If the
command cannot be parsed, deny with rule `G0`; otherwise an unparsable string
would be a way around every rule.

### Rules

**R1 push by reviewed SHA.** A `git push` that updates a remote's default
branch must name a full 40-hex commit as the source, for example
`git push origin 3e725b42…:refs/heads/main`. Deny:

- branch names, `HEAD` or `@` as the source for `main` or `master`;
- `--force`, `-f` and `+` refspecs;
- `--mirror` and `--all`.

Pushes of other branches are allowed. Git still rejects a non-fast-forward
push, and an explicit SHA cannot carry a commit that arrived on local `main`
after review.

**R2 managed SSH only.** For `ssh`, `scp`, `sftp` and `rsync -e ssh`, deny:

- a destination that is an IP literal, or `user@` followed by an IP;
- `-J`;
- `-o ProxyJump=…` and `-o ProxyCommand=…`.

Allow every other destination, including managed aliases and DNS names,
and allow `armada ssh …` and `git` transports. The replacement text points to
`armada ssh <alias>` and `armada list`.

**R3 no sleep polling.** Deny any `sleep` of 5 seconds or more, standalone
or compound (repeated standalone sleeps were a mined polling pattern), and
any `while` or `until` loop containing `sleep`. The replacement is
`job wait <id>`. A `sleep` under 5 seconds outside a loop is allowed.

### Acceptance

- A table test with at least 40 cases, each `match` (deny) or `not_match`
  (allow). It includes the two incident commands verbatim, minus paths, and
  allowed lookalikes:
  - a push of a feature branch;
  - `git push origin <sha>:refs/heads/main`;
  - `ssh devx_b200_tiger`;
  - `armada ssh`;
  - `sleep 1`.
- Hook trials in a real Claude Code session and a real TRAE CLI session show
  a denied command never runs, with its stderr shown to the agent, and an
  allowed command running unchanged.
- The Codex `prefix_rule` file loads, and its `match`/`not_match` examples
  pass when TRAE or Codex loads the policy.
- Installation is a separate step that needs human approval, because it
  changes runtime permissions. `scripts/stack.py` prints the exact hook and
  rule diff (`--dry-run`) and applies it only with `--apply-guards`. It backs
  up each file it edits. Uninstall restores the backups byte for byte.
- AGENTS.md drops the prose landing and SSH warnings that the guard enforces.

## Unit 2: `job`, durable background work

### Interface

```
job run <id> [--deadline 30m] [--cwd DIR] -- <argv...>
job wait <id>... [--timeout 10m] [--tail 40]
job status [<id>...]
job log <id> [--since <cursor>] [--max-bytes N]
job cancel <id> [--grace 5s]
```

- **`run`** starts `argv` in a new session (`setsid`) under a detached
  supervisor and returns at once with the receipt.
  - An `id` that is still running attaches: it prints the receipt, notes
    `attached`, and starts nothing.
  - A finished `id` is refused unless `--replace` is given.
  - The id is a path-safe token.
- **`wait`** blocks until every named job reaches a terminal state or
  `--timeout` passes. It prints each receipt and the last `--tail` log lines.
  - Exit 0 when all jobs exited 0.
  - Exit 1 when any job failed, was killed or timed out.
  - Exit 124 when the wait itself times out.
  - A wait timeout never touches the job.
- **`log`** returns bytes after `--since` plus a new cursor, for incremental
  reading.
- **`cancel`** sends TERM to the process group, waits `--grace`, then sends
  KILL. It reaps within a bound, and reports `still running` instead of
  blocking when a sandbox denies the signal.

### Receipt

`<JOB_HOME>/<id>/receipt.json` is replaced atomically:

```json
{"id": "", "argv": [], "cwd": "", "pid": 0, "pgid": 0,
 "supervisor_pid": 0, "started_at": "", "deadline_at": null,
 "state": "running|exited|failed|killed|timeout|lost",
 "exit_code": null, "signal": null, "finished_at": null,
 "log": "<JOB_HOME>/<id>/log", "log_bytes": 0}
```

The supervisor writes the terminal receipt and enforces the deadline. `lost`
means the supervisor is gone without a terminal receipt; `status` and `wait`
detect this with `kill(pid, 0)` on the supervisor, not by listing processes.

### Placement and constraints

- `JOB_HOME` defaults to `$PHI9T_JOB_HOME`, else `$TMPDIR/phi9t-jobs-<uid>`.
  - Workspace-write sandboxes can write the temporary directory.
  - Codex makes `.git` read-only.
  - A home-level state directory is refused in several sandboxes (cluster F).
- No `ps`, `pgrep`, setuid helpers or process-table scans. Agent sandboxes
  deny them; Armada `tests/audit_failures.rs` documents this.
- Python 3.9+ standard library, POSIX, like `land.py`. It lives at
  `skills/phi9t/scripts/job.py`. The `phi9t` router names it for long
  commands, waits and background work, and the installer packages it.

### Acceptance

Integration tests in isolated temporary roots:

- run then wait for success and for failure;
- attach on a duplicate id, starting nothing;
- a wait timeout returns 124 and the job keeps running;
- the deadline produces `timeout` and kills the group;
- cancel reaps a child that ignores TERM;
- a supervisor killed with SIGKILL produces `lost`;
- the log cursor returns only new bytes;
- under `sandbox-exec (deny signal)`, cancel returns within its grace and
  reports `still running`.

Guard R3's replacement text names `job wait`.

## Unit 3: `probe`, typed filesystem and search queries

### Interface

```
probe exists <path>...
probe search <pattern> [<path>...] [--glob G] [--fixed] [--max N]
probe read <path> [--lines A:B] [--max-bytes N]
```

- Output is JSON Lines, one object per path or match.
- States are `file`, `dir`, `absent`, `found`, `none` and `error`.
- Expected absence and no matches exit 0. Only `error` exits 2, so a probe
  batch cannot be read as a tool failure.
- `search` uses `rg --json` when present and falls back to Python. It caps
  matches at `--max`, cuts each match line to 200 characters, and sets
  `truncated` when it hit a limit.
- `read` returns content plus `next_line` when cut, never silently truncated
  text.

Location: `skills/phi9t/scripts/probe.py`, standard library only.

### Acceptance

- Table tests for absent paths, permission errors, binary files, globs, more
  matches than the cap, and a missing `rg`.
- A replay of 20 negative-probe exemplars from the mining set, with each
  shell form replaced by one `probe` call that exits 0.

The guard does not reject compound discovery shell yet. After two weeks of
`probe` use, re-mine cluster B and decide whether to add an advisory rule
(R4).

## Dependencies owned elsewhere

- **DevX (clusters E and F).** Every first-party repository exposes
  `mise run check|fmt|test|verify`, plus a `verify` that fails fast (format,
  lint, focused tests, full gate). Tasks set workspace-private
  `UV_CACHE_DIR` and temporary directories, and check pinned binaries before
  running. Armada (`.mise.toml` already exists) and traj go first.
- **traj (cluster C, and measurement).**
  - Add a metric for bytes injected per skill and per instruction file per
    session, so the largest skills get cut on evidence.
  - Re-run the mining pass two weeks after Units 1–3 install. The baseline is
    the table above.
- **Armada (cluster J).** A credential preflight that reports Kerberos ticket
  state without exposing it, used by `armada ssh` before connecting.

## Order and evidence

1. Unit 1: R1, then R2, then R3. R1 needs no new tool and covers the worst
   incident.
2. Unit 2. R3 depends on it for its replacement.
3. Unit 3.
4. Re-mine and compare per-cluster calls per 100 sessions against the
   baseline. Units that do not lower their cluster are revisited, not
   expanded.

Each unit lands through `phi9t-land`, with `./scripts/verify.sh` green and
dogfood evidence in `docs/evidence/`.
