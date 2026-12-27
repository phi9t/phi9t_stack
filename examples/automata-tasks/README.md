# Which worker runs need inspection?

`recover` (phi9t_stack) pairs synthetic starts and finishes. A finish for
another call leaves a start unresolved. An invalid Estate still fails on
exit zero. `attribute` (traj) uses the accepted result to isolate one
thread and call. Its higher priority cannot override that dependency.

Run from the stack checkout with a managed Python. Set `STACK_BASE` and
`TRAJ_BASE` to the two full commit IDs, `AUTOMATA` to the absolute path of
the authorized supervisor and `D` to a fresh absolute directory for durable
state. Keep this checkout and Python in place while the plan is active.
These commands run offline.

```sh
umask 077
mkdir "$D"
uv run --locked --offline python examples/automata-tasks/check.py
uv run --locked --offline python examples/automata-tasks/ledger.py plan \
    "$STACK_BASE" "$TRAJ_BASE" > "$D/plan.json"
"$AUTOMATA" task --db "$D/tasks.db" init "$D/plan.json"
"$AUTOMATA" task --db "$D/tasks.db" board
```

Each `run` below launches a real supervised worker. Check the board after
the first run and continue only when `recover` is accepted.

```sh
"$AUTOMATA" task --db "$D/tasks.db" run recover
"$AUTOMATA" task --db "$D/tasks.db" board
"$AUTOMATA" task --db "$D/tasks.db" run attribute
"$AUTOMATA" task --db "$D/tasks.db" show attribute
```

Expect four matched runs and just `b` to inspect. The hard check rejects
missing inputs, extra runs and invalid count types. The evaluator awards
one third per correct count. A plausible result with one wrong count
passes the shape and membership checks but misses the required 1.0.
If interrupted, use `show ID` and `resume ID` with the same database.
Reconcile an unknown attempt and its effects before considering a retry.

## Audit two real OSS checkouts

Use this separate example with Python 3.11 or newer, jj and absolute paths
to operator-approved phi9t_stack and traj integration checkouts. No source
edits are required. The generator pins both local main bookmarks. The
checkers read the committed files with jj, ignoring working-copy changes.
Use a new private directory for this mission.

```sh
umask 077
mkdir "$MISSION"
uv run --locked --offline python examples/automata-tasks/audit.py plan \
    "$STACK_CHECKOUT" "$TRAJ_CHECKOUT" > "$MISSION/plan.json"
DB="$MISSION/tasks.db"
"$AUTOMATA" task --db "$DB" init "$MISSION/plan.json"
"$AUTOMATA" task --db "$DB" board
```

Review the scope and checker commands. The next two commands dispatch real
workers. Stop on any failure and follow the [recovery guide](../../docs/automata-tasks.md#recover-without-guessing).

```sh
"$AUTOMATA" task --db "$DB" run catalog &&
    "$AUTOMATA" task --db "$DB" run package
```

The first task proves how the OSS catalog routes traj. The second binds
the accepted entry to Cargo.toml and verifies the declared binary, publish
flag and exact source digests. It scores dependency names by intersection
over union. Adding a dev-only dependency must reduce the score below 1.
The checkers deliberately ignore live private sessions and provider data.
