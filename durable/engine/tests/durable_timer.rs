//! The SDK observes TimerStarted, then the test kills the entire engine and
//! worker, waits past the deadline, and reattaches using a fresh process.
use std::{
    fs,
    os::unix::process::ExitStatusExt,
    path::Path,
    process::{Child, Command},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use temporalio_client::{RetryOptions, WorkflowStartOptions, errors::WorkflowInteractionError};
use temporalio_macros::{workflow, workflow_methods};
use temporalio_sdk::{
    Runtime, Worker, WorkerOptions, WorkflowContext, WorkflowResult,
    workflow_replayer::{WorkflowReplayer, WorkflowReplayerOptions},
};
use tokeira_sqlite::{Error, WorkflowStore};

const ID: &str = "timer-qualification";
const DELAY: Duration = Duration::from_secs(5);
const CHILD_DIR: &str = "TOKEIRA_SQLITE_TEST_DIRECTORY";
const CHILD_ROLE: &str = "TOKEIRA_SQLITE_TEST_ROLE";

#[workflow]
#[derive(Default)]
struct TimerWorkflow;

#[workflow_methods]
impl TimerWorkflow {
    #[run]
    pub async fn run(ctx: &mut WorkflowContext<Self>, input: String) -> WorkflowResult<String> {
        ctx.timer(DELAY).await;
        Ok(input)
    }
}

async fn exercise(state: &Path, create: bool) -> Result<(), Error> {
    let path = state.join("workflow.sqlite");
    let engine = WorkflowStore::new(path, ID).open().await?;
    let client = engine.client().await?;
    let runtime = Runtime::from_current_tokio(Default::default())?;
    let options = WorkerOptions::new(ID)
        .register_workflow::<TimerWorkflow>()?
        .build();
    let mut worker = Worker::new(&runtime, client.clone(), options)?;
    let stop = worker.shutdown_handle();
    let assertions = async {
        if create {
            client
                .start_workflow(
                    TimerWorkflow::run,
                    "payload".to_string(),
                    WorkflowStartOptions::new(ID, ID).build(),
                )
                .await?;
        }
        let handle = client.get_workflow_handle::<TimerWorkflow>(ID);
        let run_id = handle
            .describe(Default::default())
            .await?
            .run_id()
            .to_string();
        if create {
            loop {
                let events = handle
                    .fetch_history(Default::default())
                    .into_events()
                    .await?;
                assert!(
                    !events
                        .iter()
                        .any(|e| e.event_type().as_str_name() == "EVENT_TYPE_TIMER_FIRED")
                );
                if let Some(event) = events
                    .iter()
                    .find(|e| e.event_type().as_str_name() == "EVENT_TYPE_TIMER_STARTED")
                {
                    let time = event
                        .event_time
                        .as_ref()
                        .ok_or("missing timer start timestamp")?;
                    let deadline =
                        Duration::new(time.seconds.try_into()?, time.nanos.try_into()?) + DELAY;
                    fs::write(
                        state.join("ready.tmp"),
                        format!("{run_id}\n{}\n", deadline.as_millis()),
                    )?;
                    fs::rename(state.join("ready.tmp"), state.join("ready"))?;
                    std::future::pending::<()>().await;
                }
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        }
        assert_eq!(
            fs::read_to_string(state.join("ready"))?.lines().next(),
            Some(run_id.as_str())
        );
        assert_eq!(handle.get_result(Default::default()).await?, "payload");
        let history = handle
            .fetch_history(Default::default())
            .into_events()
            .await?;
        for kind in [
            "EVENT_TYPE_TIMER_STARTED",
            "EVENT_TYPE_TIMER_FIRED",
            "EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED",
        ] {
            assert_eq!(
                history
                    .iter()
                    .filter(|e| e.event_type().as_str_name() == kind)
                    .count(),
                1,
                "{kind}"
            );
        }
        let replay = WorkflowReplayer::new(
            WorkflowReplayerOptions::new()
                .register_workflow::<TimerWorkflow>()?
                .build(),
        )?;
        replay
            .replay_workflow(handle.fetch_history(Default::default()))
            .await?;
        println!(
            "run {run_id}: one TimerStarted, one TimerFired, same workflow result, full SDK replay"
        );
        Ok::<_, Error>(())
    };
    let observer = async {
        let result = tokio::time::timeout(Duration::from_secs(45), assertions).await;
        stop();
        result?
    };
    let (worker_result, result) = tokio::join!(worker.run(), observer);
    worker_result?;
    result?;
    engine.shutdown().await?;
    Ok(())
}

#[test]
#[ignore = "helper launched by overdue_timer_after_sigkill"]
fn timer_engine_process() -> Result<(), Error> {
    let state = std::env::var(CHILD_DIR)?;
    let create = std::env::var(CHILD_ROLE)? == "create";
    tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()?
        .block_on(exercise(Path::new(&state), create))
}

struct EngineChild(Child);
impl EngineChild {
    fn spawn(state: &Path, role: &str) -> Result<Self, Error> {
        Ok(Self(
            Command::new(std::env::current_exe()?)
                .args([
                    "--exact",
                    "timer_engine_process",
                    "--ignored",
                    "--nocapture",
                ])
                .env(CHILD_DIR, state)
                .env(CHILD_ROLE, role)
                .spawn()?,
        ))
    }
}
impl Drop for EngineChild {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[test]
fn overdue_timer_after_sigkill() -> Result<(), Error> {
    let state = tempfile::tempdir_in(env!("CARGO_TARGET_TMPDIR"))?;
    WorkflowStore::new(state.path().join("workflow.sqlite"), ID).initialize()?;
    let mut owner = EngineChild::spawn(state.path(), "create")?;
    let start = Instant::now();
    let ready = state.path().join("ready");
    while !ready.try_exists()? {
        assert!(
            owner.0.try_wait()?.is_none(),
            "owner exited before TimerStarted"
        );
        assert!(
            start.elapsed() < Duration::from_secs(50),
            "TimerStarted timeout"
        );
        std::thread::sleep(Duration::from_millis(15));
    }
    owner.0.kill()?;
    assert_eq!(owner.0.wait()?.signal(), Some(9));
    let text = fs::read_to_string(ready)?;
    let deadline = text
        .lines()
        .nth(1)
        .ok_or("no timer deadline")?
        .parse::<u64>()?;
    let until_deadline = (UNIX_EPOCH + Duration::from_millis(deadline))
        .duration_since(SystemTime::now())
        .map_err(|_| "engine was killed too late")?;
    std::thread::sleep(until_deadline + Duration::from_millis(150));
    let mut resumed = EngineChild::spawn(state.path(), "reopen")?;
    let start = Instant::now();
    loop {
        if let Some(status) = resumed.0.try_wait()? {
            assert!(status.success(), "fresh owner failed: {status}");
            break;
        }
        assert!(
            start.elapsed() < Duration::from_secs(55),
            "fresh owner timed out"
        );
        std::thread::sleep(Duration::from_millis(30));
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn independent_stores_preserve_distinct_runs_with_the_same_workflow_id() -> Result<(), Error>
{
    let dir = tempfile::tempdir_in(env!("CARGO_TARGET_TMPDIR"))?;
    let a = WorkflowStore::new(dir.path().join("a.sqlite"), "a");
    let b = WorkflowStore::new(dir.path().join("b.sqlite"), "b");
    a.initialize()?;
    b.initialize()?;
    let first = a.open().await?;
    let second = b.open().await?;
    assert!(a.open().await.is_err());
    assert!(a.verify().is_err());

    // Leave both workflows queued, with no worker to mask a lost dispatch.
    let mut runs = Vec::new();
    for engine in [&first, &second] {
        let client = engine.client().await?;
        let run = client
            .start_workflow(
                TimerWorkflow::run,
                "queued".to_string(),
                WorkflowStartOptions::new(ID, ID).build(),
            )
            .await?;
        runs.push(run.run_id().ok_or("missing run ID")?.to_owned());
    }
    assert_ne!(runs[0], runs[1]);
    let mut stale_client = first.client().await?;
    *stale_client.connection_mut().retry_options_mut() = RetryOptions::no_retries();
    first.shutdown().await?;
    second.shutdown().await?;
    // Keeping an old SDK client must neither prolong ownership nor allow
    // stale reads after a replacement has opened the file.
    let replacement = a.open().await?;
    let stale_read = stale_client
        .get_workflow_handle::<TimerWorkflow>(ID)
        .describe(Default::default())
        .await;
    assert!(matches!(
        stale_read,
        Err(WorkflowInteractionError::Rpc(status)) if status.code() == tonic::Code::Unavailable
    ));
    replacement.shutdown().await?;

    for (store, run) in [a, b].iter().zip(runs) {
        store.initialize()?;
        store.verify()?;
        let engine = store.open().await?;
        let actual = engine
            .client()
            .await?
            .get_workflow_handle::<TimerWorkflow>(ID)
            .describe(Default::default())
            .await?;
        assert_eq!(actual.run_id(), run);
        engine.shutdown().await?;
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn recovery_never_creates_or_rebinds_a_database() -> Result<(), Error> {
    let dir = tempfile::tempdir_in(env!("CARGO_TARGET_TMPDIR"))?;
    let path = dir.path().join("workflow.sqlite");
    let store = WorkflowStore::new(&path, "original");
    assert!(store.open().await.is_err());
    assert!(store.verify().is_err());
    assert!(!path.exists());
    store.initialize()?;
    let wrong = WorkflowStore::new(&path, "another");
    assert!(wrong.initialize().is_err());
    assert!(wrong.open().await.is_err());
    assert!(wrong.verify().is_err());
    store.verify()?;
    let engine = store.open().await?;
    assert!(
        engine
            .listen_tls("0.0.0.0:0".parse()?, tokeira_sqlite::ServerTlsConfig::new())
            .await
            .is_err()
    );
    engine.shutdown().await?;
    Ok(())
}
