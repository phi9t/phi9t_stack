# Embedded SQLite workflows for Rust

`tokeira-sqlite` runs a Temporal-compatible service inside a Rust application.
Each application supplies its own private directory, stable instance ID and
workflow definitions. A local service needs no port, daemon or cluster. Two
applications can run the same workflow ID on separate databases in one process.

## Build from source

Use Rust 1.99 or newer, a native C/C++ toolchain, Bash, `patch`, `uv` and a
locally installed Python 3.12 or newer. Run these commands from this directory
before resolving dependencies in the consuming application.

```sh
./prepare.sh
cargo test --locked
```

Preparation reads five Tokeira 0.8.0 archives from the Cargo cache, falling
back to `curl` from crates.io. It checks their SHA-256 digests, applies the
patches here and connects the crates with relative paths inside `.upstream`.
Use `./prepare.sh --offline` and `cargo test --offline --locked` with a
populated cache. If the patch inputs change, stop builds and move the old
generated directory aside before preparing again.

This is an unpublished path dependency. Copy this source directory without
`.upstream` or `target` to a sibling of your application, prepare it there,
then add this dependency to your application's manifest. Commit your own lockfile.
No workspace overrides or Pelagos dependencies are required.

```toml
[dependencies]
tokeira-sqlite = { path = "../engine" }
```

## First start and recovery

Create the parent directory privately on local storage. Persist the instance ID
alongside the application's own journal. Call `initialize` only during explicit
provisioning. An existing database must match the recorded identity and format.
Ordinary starts call `open` directly so losing the database stops recovery.

```rust
use std::path::Path;
use tokeira_sqlite::{Error, WorkflowStore};

fn provision(state: &Path, id: &str) -> Result<(), Error> {
    WorkflowStore::new(state.join("workflow.sqlite"), id).initialize()
}

async fn open_and_close(state: &Path, id: &str) -> Result<(), Error> {
    let store = WorkflowStore::new(state.join("workflow.sqlite"), id);
    let engine = store.open().await?;
    let client = engine.client().await?;
    // Run the application's SDK worker here, then drain it before shutdown.
    drop(client);
    engine.shutdown().await?;
    store.verify()
}
```

Run the service on a multi-thread Tokio runtime. The official Temporal Rust SDK
1.3.0 client uses a callback in the default namespace. See
`tests/durable_timer.rs` for a complete worker, process kill, recovery of an
overdue timer and deterministic replay. The tests also check exclusive access,
independent run identities and rejection of a stale client on owner handoff.

For other local processes, `listen_tls` requires a loopback IP. The caller
chooses a rustls provider, supplies the server identity and configures client
authentication. Treat access to the endpoint as execution authority. Stop
workers and listeners before awaiting `shutdown`. A successful shutdown
releases the SQLite lock even if an old SDK client remains. Dropping the engine
alone only signals cancellation. The opt-in `test-loopback` feature also
exposes an unauthenticated IPv4 listener for isolated local fixtures.

## Durability boundary

* The engine owns workflow histories, pending tasks, timers and activity leases.
  It commits changed 64 KiB chunks and a checked manifest in one SQLite WAL
  transaction with FULL synchronization. A failed commit aborts the hosting
  process to prevent an acknowledgment of uncommitted state. Engines in the
  same process share this failure boundary.
* The application owns task selection, execution intent, external effects,
  evidence and acceptance. Persist intent before a side effect. After a lost
  reply, reconcile the original attempt before allowing another launch.
  Workflow completion alone cannot establish that evidence passed review.
* Each file has one live owner. Keep its path stable on storage with reliable
  local locking and sync. Stop writers before verifying or backing up the
  entire instance, including any WAL and application journals. Fence the
  source before restoring a copy. A checksum detects damage but cannot
  identify an older valid snapshot.
* SQLite stores the versioned Tokeira snapshot format. Each mutation encodes
  the working set under one lock. Bound retained history and measure with the
  application's workload. Verify replay and recovery before changing versions.
  This integration provides no distributed failover or automatic migration.
