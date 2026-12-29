//! Single-owner durability for Tokeira's canonical repository critical section.
//! This module is compiled into the pinned tokeira-storage crate by prepare.sh.
use super::{InMemoryStore, StoreState};
use anyhow::{Context, Result, ensure};
use rusqlite::{Connection, OpenFlags, params};
use sha2::{Digest, Sha256};
use std::{
    fs::File,
    ops::{Deref, DerefMut},
    path::Path,
    sync::Arc,
};
use tokio::sync::{MappedMutexGuard, Mutex, MutexGuard, TryLockError};

const APPLICATION_ID: i64 = 0x504c4753; // PLGS
const SCHEMA: i64 = 1;
const CODEC: &str = "tokeira-storage-0.8.0/snapshot-v8";
const _: () = assert!(super::SNAPSHOT_FORMAT_VERSION == 8);
const PAGE_SIZE: usize = 64 * 1024;
type Hash = [u8; 32];

// Retire the entire state on graceful close. A retained service handle must
// never be able to fall back to an in-memory repository after losing its DB.
pub(super) struct AuthorityMutex(Mutex<Option<AuthorityState>>);

struct AuthorityState {
    store: StoreState,
    // Named synchronization makes read-only references to the repository Send.
    // All access to the connection is already serialized by the outer mutex.
    database: Option<std::sync::Mutex<Database>>,
}

impl AuthorityMutex {
    pub(super) fn new(store: StoreState) -> Self {
        Self(Mutex::new(Some(AuthorityState {
            store,
            database: None,
        })))
    }

    pub(super) async fn lock(&self) -> AuthorityGuard<'_> {
        AuthorityGuard::new(self.0.lock().await)
    }

    pub(super) fn try_lock(&self) -> Result<AuthorityGuard<'_>, TryLockError> {
        Ok(AuthorityGuard::new(self.0.try_lock()?))
    }
}

pub(super) struct AuthorityGuard<'a> {
    inner: MappedMutexGuard<'a, AuthorityState>,
    dirty: bool,
}

impl<'a> AuthorityGuard<'a> {
    fn new(guard: MutexGuard<'a, Option<AuthorityState>>) -> Self {
        Self {
            inner: MutexGuard::map(guard, |state| {
                state.as_mut().expect("repository used after shutdown")
            }),
            dirty: false,
        }
    }
}

impl Deref for AuthorityGuard<'_> {
    type Target = StoreState;
    fn deref(&self) -> &StoreState {
        &self.inner.store
    }
}

impl DerefMut for AuthorityGuard<'_> {
    fn deref_mut(&mut self) -> &mut StoreState {
        self.dirty = true;
        &mut self.inner.store
    }
}

/// Losing stderr (for example to the same full filesystem) must never turn a
/// failed commit into a recoverable task panic that would release the lock.
fn fail_stop(message: std::fmt::Arguments<'_>) -> ! {
    use std::io::Write;
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let _ = writeln!(std::io::stderr().lock(), "Tokeira SQLite: {message}");
    }));
    std::process::abort()
}

impl Drop for AuthorityGuard<'_> {
    fn drop(&mut self) {
        if !self.dirty {
            return;
        }
        let AuthorityState { store, database } = &mut *self.inner;
        let Some(database) = database else {
            return;
        };
        let database = database
            .get_mut()
            .expect("connection only used via exclusive access");
        // The memory repository has already mutated its state. Releasing this
        // guard after a failed/maybe-committed write could admit contradictory
        // activity deliveries or success replies. Discard all volatile state.
        // The next owner validates and recovers the last SQLite transaction.
        if std::thread::panicking() {
            fail_stop(format_args!(
                "panic while mutating the workflow repository; stopping"
            ));
        }
        // With abort-on-failure enabled even a serializer panic cannot unwind
        // out of Drop, unlock the repository, and leave the runtime alive.
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let (doc, extension) = InMemoryStore::capture_snapshot(store)?;
            database.commit(&InMemoryStore::encode_snapshot(doc, extension)?)
        }));
        match result {
            Ok(Ok(())) => {}
            Ok(Err(error)) => {
                fail_stop(format_args!("workflow commit failed; stopping: {error:#}"))
            }
            Err(_) => std::process::abort(),
        }
    }
}

struct Database {
    db: Connection,
    generation: i64,
    // Ordinal page hashes allow unchanged pages and no-op mutations to skip I/O.
    hashes: Vec<Hash>,
}

fn connection(path: &Path) -> Result<Connection> {
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_NO_MUTEX
            | OpenFlags::SQLITE_OPEN_NOFOLLOW,
    )?;
    db.busy_timeout(std::time::Duration::ZERO)?;
    db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA synchronous=FULL;")?;
    Ok(db)
}

fn format_check(db: &Connection, id: &str) -> Result<()> {
    let application_id: i64 = db.query_row("PRAGMA application_id", [], |r| r.get(0))?;
    let schema: i64 = db.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    ensure!(
        application_id == APPLICATION_ID && schema == SCHEMA,
        "unsupported workflow SQLite application/schema ({application_id}/{schema})"
    );
    let (instance, codec): (String, String) = db.query_row(
        "SELECT instance, codec FROM authority WHERE singleton=1",
        [],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    ensure!(instance == id, "workflow SQLite instance identity mismatch");
    ensure!(
        codec == CODEC,
        "unsupported workflow SQLite state codec {codec}"
    );
    Ok(())
}

impl Database {
    fn initialize(path: &Path, id: &str) -> Result<()> {
        ensure!(!id.is_empty(), "empty workflow SQLite instance ID");
        let parent = path
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or(Path::new("."));
        if path.try_exists()? {
            drop(InMemoryStore::open_sqlite(path, id)?);
            File::open(parent)?.sync_all()?;
            return Ok(());
        }
        // Build the complete initial artifact off-name. A crash can leave an
        // unreferenced temporary file but never a half-initialized public DB.
        let temporary = tempfile::Builder::new()
            .prefix(".tokeira-sqlite-")
            .tempfile_in(parent)?;
        let initial = InMemoryStore::default();
        let (doc, ext) = InMemoryStore::capture_snapshot(&*initial.inner.try_lock()?)?;
        let bytes = InMemoryStore::encode_snapshot(doc, ext)?;
        {
            let mut db = connection(temporary.path())?;
            let tx = db.transaction()?;
            tx.pragma_update(None, "application_id", APPLICATION_ID)?;
            tx.pragma_update(None, "user_version", SCHEMA)?;
            tx.execute_batch("
                CREATE TABLE authority (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), instance TEXT NOT NULL,
                    codec TEXT NOT NULL, generation INTEGER NOT NULL CHECK(generation>=1),
                    byte_length INTEGER NOT NULL CHECK(byte_length>0), digest BLOB NOT NULL CHECK(length(digest)=32)
                ) STRICT;
                CREATE TABLE state_pages (
                    ordinal INTEGER PRIMARY KEY CHECK(ordinal>=0), payload BLOB NOT NULL
                ) STRICT;
            ")?;
            tx.execute(
                "INSERT INTO authority VALUES (1, ?1, ?2, 1, ?3, ?4)",
                params![id, CODEC, bytes.len() as i64, &Sha256::digest(&bytes)[..]],
            )?;
            for (n, page) in bytes.chunks(PAGE_SIZE).enumerate() {
                tx.execute(
                    "INSERT INTO state_pages VALUES (?1,?2)",
                    params![n as i64, page],
                )?;
            }
            tx.commit()?;
        }
        temporary.as_file().sync_all()?;
        // A no-replace publication also arbitrates two simultaneous initializers.
        match temporary.persist_noclobber(path) {
            Ok(_) => (),
            Err(error) if error.error.kind() == std::io::ErrorKind::AlreadyExists => {
                drop(InMemoryStore::open_sqlite(path, id)?);
            }
            Err(error) => return Err(error.error.into()),
        }
        File::open(parent)?.sync_all()?;
        Ok(())
    }

    fn open(path: &Path, id: &str) -> Result<(Self, Vec<u8>)> {
        let db = connection(path)?;
        // SQLite itself grants the process exclusive ownership of this file.
        // Validate before changing the journal mode of a preexisting database.
        db.execute_batch("PRAGMA locking_mode=EXCLUSIVE; BEGIN EXCLUSIVE;")?;
        format_check(&db, id)?;
        db.execute_batch("COMMIT;")?;
        let mode: String = db.query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))?;
        ensure!(mode == "wal", "workflow SQLite could not enable WAL");
        let sync: i64 = db.query_row("PRAGMA synchronous", [], |r| r.get(0))?;
        ensure!(sync == 2, "workflow SQLite requires FULL synchronization");
        let health: String = db.query_row("PRAGMA quick_check", [], |r| r.get(0))?;
        ensure!(
            health == "ok",
            "workflow SQLite integrity check failed: {health}"
        );
        let (generation, length, digest): (i64, i64, Vec<u8>) = db.query_row(
            "SELECT generation,byte_length,digest FROM authority WHERE singleton=1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )?;
        ensure!(
            generation > 0 && length > 0,
            "invalid workflow SQLite manifest"
        );
        let mut bytes = Vec::new();
        let mut hashes = Vec::new();
        {
            let mut stmt =
                db.prepare("SELECT ordinal,payload FROM state_pages ORDER BY ordinal")?;
            let mut rows = stmt.query([])?;
            while let Some(row) = rows.next()? {
                let ordinal: i64 = row.get(0)?;
                let page = row.get_ref(1)?.as_blob()?;
                let remaining = usize::try_from(length)?
                    .checked_sub(bytes.len())
                    .context("extra workflow SQLite page")?;
                ensure!(
                    ordinal == hashes.len() as i64
                        && !page.is_empty()
                        && page.len() == PAGE_SIZE.min(remaining),
                    "invalid workflow SQLite page {ordinal}"
                );
                hashes.push(Sha256::digest(page).into());
                bytes.extend_from_slice(page);
            }
        }
        ensure!(
            bytes.len() == usize::try_from(length)? && Sha256::digest(&bytes)[..] == digest,
            "workflow SQLite state length or checksum mismatch"
        );
        Ok((
            Self {
                db,
                generation,
                hashes,
            },
            bytes,
        ))
    }

    fn commit(&mut self, bytes: &[u8]) -> Result<()> {
        let hashes: Vec<Hash> = bytes
            .chunks(PAGE_SIZE)
            .map(|p| Sha256::digest(p).into())
            .collect();
        if hashes == self.hashes {
            return Ok(());
        }
        let generation = self
            .generation
            .checked_add(1)
            .context("workflow SQLite generation exhausted")?;
        let tx = self
            .db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        {
            let mut update = tx.prepare(
                "INSERT INTO state_pages VALUES (?1,?2)
                ON CONFLICT(ordinal) DO UPDATE SET payload=excluded.payload",
            )?;
            for (n, (page, hash)) in bytes.chunks(PAGE_SIZE).zip(&hashes).enumerate() {
                if self.hashes.get(n) != Some(hash) {
                    update.execute(params![n as i64, page])?;
                }
            }
        }
        if hashes.len() < self.hashes.len() {
            tx.execute(
                "DELETE FROM state_pages WHERE ordinal>=?1",
                [hashes.len() as i64],
            )?;
        }
        let rows = tx.execute(
            "UPDATE authority SET generation=?1, byte_length=?2, digest=?3
            WHERE singleton=1 AND generation=?4",
            params![
                generation,
                i64::try_from(bytes.len())?,
                &Sha256::digest(bytes)[..],
                self.generation
            ],
        )?;
        ensure!(
            rows == 1,
            "workflow SQLite generation changed outside owner"
        );
        tx.commit()?;
        self.generation = generation;
        self.hashes = hashes;
        Ok(())
    }
}

impl InMemoryStore {
    /// Idempotently create a complete DB without overwriting existing state.
    pub fn initialize_sqlite(path: &Path, instance_id: &str) -> Result<()> {
        Database::initialize(path, instance_id)
    }

    /// Open only an existing and validated DB. No service task exists yet.
    pub fn open_sqlite(path: &Path, instance_id: &str) -> Result<Self> {
        let (database, bytes) = Database::open(path, instance_id)?;
        let mut store =
            Self::from_snapshot(&bytes).context("decode committed workflow SQLite state")?;
        Arc::get_mut(&mut store.inner)
            .expect("fresh repository")
            .0
            .get_mut()
            .as_mut()
            .expect("fresh repository")
            .database = Some(std::sync::Mutex::new(database));
        Ok(store)
    }

    /// Release the exclusive file lock after service admission, runtime tasks
    /// and recovery have drained. Cloned shutdown endpoints may still exist.
    pub fn close_sqlite(&self) -> Result<()> {
        let mut state = self.inner.0.try_lock().context("repository still active")?;
        let database = state
            .take()
            .and_then(|repository| repository.database)
            .context("expected open SQLite repository")?
            .into_inner()
            .expect("connection only used via exclusive access");
        database.db.close().map_err(|(_, error)| error)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn page_update_and_manifest_are_atomic() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("workflow.sqlite");
        Database::initialize(&path, "instance-a")?;
        let (mut database, _) = Database::open(&path, "instance-a")?;
        let original = vec![7u8; PAGE_SIZE * 3 + 3];
        database.commit(&original)?;
        let generation = database.generation;
        database.commit(&original)?;
        assert_eq!(database.generation, generation);
        let mut changed = original.clone();
        changed[PAGE_SIZE + 1] = 8;
        changed.truncate(PAGE_SIZE * 2);
        // The page upsert and tail deletion execute before this failed statement.
        database.db.execute_batch(
            "CREATE TEMP TRIGGER reject_manifest BEFORE UPDATE ON main.authority
            BEGIN SELECT RAISE(ABORT, 'injected manifest failure'); END;",
        )?;
        assert!(database.commit(&changed).is_err());
        assert_eq!(database.generation, generation);
        drop(database);
        let (mut reopened, bytes) = Database::open(&path, "instance-a")?;
        assert_eq!(bytes, original);
        reopened.commit(&changed)?;
        assert_eq!(reopened.generation, generation + 1);
        drop(reopened);
        assert_eq!(Database::open(&path, "instance-a")?.1, changed);
        Ok(())
    }

    #[test]
    fn identity_ownership_and_invalid_existing_files_fail_closed() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("workflow.sqlite");
        assert!(Database::open(&path, "a").is_err());
        assert!(!path.exists());
        Database::initialize(&path, "a")?;
        Database::initialize(&path, "a")?;
        assert!(Database::initialize(&path, "b").is_err());
        let store = InMemoryStore::open_sqlite(&path, "a")?;
        assert!(Database::open(&path, "a").is_err());
        drop(store);
        let db = connection(&path)?;
        db.execute(
            "UPDATE state_pages SET payload=zeroblob(length(payload))",
            [],
        )?;
        drop(db);
        assert!(InMemoryStore::open_sqlite(&path, "a").is_err());
        assert!(Database::initialize(&path, "a").is_err());
        let db = connection(&path)?;
        db.pragma_update(None, "user_version", 123)?;
        drop(db);
        assert!(Database::initialize(&path, "a").is_err());
        Ok(())
    }
    #[test]
    #[ignore = "subprocess for abort_on_commit_failure_with_full_stderr"]
    fn refuse_one_dirty_transition() -> Result<()> {
        let path = std::env::var_os("PELAGOS_SQLITE_ABORT_TEST_DB").context("missing test DB")?;
        let store = InMemoryStore::open_sqlite(Path::new(&path), "abort-test")?;
        store.inner.try_lock()?.shard_count += 1;
        panic!("controller remained alive after refused repository mutation");
    }

    #[test]
    fn abort_on_commit_failure_with_full_stderr() -> Result<()> {
        use std::{fs::OpenOptions, os::unix::process::ExitStatusExt, process::Command};
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("workflow.sqlite");
        Database::initialize(&path, "abort-test")?;
        let (database, original) = Database::open(&path, "abort-test")?;
        database.db.execute_batch(
            "CREATE TRIGGER refuse_manifest BEFORE UPDATE ON authority
            BEGIN SELECT RAISE(ABORT, 'injected commit failure'); END;",
        )?;
        drop(database);
        let sink = OpenOptions::new().write(true).open("/dev/full")?;
        let status = Command::new(std::env::current_exe()?)
            .args([
                "--ignored",
                "--exact",
                "memory::sqlite::tests::refuse_one_dirty_transition",
                "--nocapture",
            ])
            .current_dir(dir.path())
            .env("PELAGOS_SQLITE_ABORT_TEST_DB", &path)
            .stderr(sink)
            .status()?;
        assert_eq!(
            status.signal(),
            Some(6),
            "expected fail-stop SIGABRT: {status}"
        );
        let (database, bytes) = Database::open(&path, "abort-test")?;
        assert_eq!(original, bytes);
        assert_eq!(database.generation, 1);
        Ok(())
    }
}
