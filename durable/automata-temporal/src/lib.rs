//! Embedded Temporal durable runner for hermetic Automata agents (via tokeira-sqlite).
pub mod journal;
pub mod workflow;

use journal::{
    Error, MissionSpec, OwnerLock, StepJournal, StepState, atomic_json, ensure_private_dir,
    load_mission, load_step, persist_mission_if_absent, random_token_hex, read_json, save_step,
    verify_journals, verify_private_owner,
};
use rcgen::{
    BasicConstraints, CertificateParams, DnType, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, File},
    io::Write,
    net::{IpAddr, SocketAddr},
    path::Path,
    time::Duration,
};
use temporalio_client::{
    Client, ClientOptions, ClientTlsOptions, ConnectionOptions, TlsOptions, Url,
    WorkflowExecutionStatus, WorkflowGetResultOptions, WorkflowIdConflictPolicy,
    WorkflowIdReusePolicy, WorkflowStartOptions, errors::WorkflowStartError,
};
use temporalio_common::MemoValues;
use temporalio_sdk::{Runtime, Worker, WorkerOptions};
use tokeira_sqlite::WorkflowStore;
use tonic::transport::{Certificate, Identity, ServerTlsConfig};
use workflow::{
    AutomataActivities, AutomataMissionInput, AutomataMissionWorkflow, MissionReceipt,
    WorkflowStepRef, replay_history,
};

pub const PROFILE_FILE: &str = "controller.json";
pub const DATABASE_FILE: &str = "workflow.sqlite";
pub const LOCK_FILE: &str = "owner.lock";
pub const DEFAULT_ADDRESS: &str = "https://127.0.0.1:17333";

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Profile {
    pub version: u32,
    pub ready: bool,
    pub instance_id: String,
    pub task_queue: String,
    pub address: String,
    pub namespace: String,
    pub ca: String,
    pub server_certificate: String,
    pub server_key: String,
    pub client_certificate: String,
    pub client_key: String,
}

pub fn parse_loopback_https(address: &str) -> Result<SocketAddr, Error> {
    let url: Url = address.parse()?;
    let ip: IpAddr = url
        .host_str()
        .ok_or("missing IP")?
        .trim_matches(['[', ']'])
        .parse()?;
    let port = url.port_or_known_default().ok_or("missing port")?;
    if !ip.is_loopback()
        || url.scheme() != "https"
        || port == 0
        || !url.username().is_empty()
        || url.password().is_some()
        || url.path() != "/"
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err(
            "expected an https endpoint on a numeric loopback IP and nonzero port".into(),
        );
    }
    Ok(SocketAddr::new(ip, port))
}

impl Profile {
    pub fn new(address: &str) -> Result<Self, Error> {
        let ip = parse_loopback_https(address)?.ip().to_string();
        let id = random_token_hex()?;
        let mut ca = CertificateParams::new(Vec::new())?;
        ca.is_ca = IsCa::Ca(BasicConstraints::Constrained(0));
        ca.distinguished_name
            .push(DnType::CommonName, format!("Automata Temporal {id}"));
        ca.key_usages.push(KeyUsagePurpose::KeyCertSign);
        let ca_key = KeyPair::generate()?;
        let ca_pem = ca.self_signed(&ca_key)?.pem();
        let issuer = Issuer::new(ca, ca_key);
        let leaf = |names, usage, name| -> Result<(String, String), Error> {
            let mut params = CertificateParams::new(names)?;
            params.distinguished_name.push(DnType::CommonName, name);
            params.key_usages.push(KeyUsagePurpose::DigitalSignature);
            params.extended_key_usages.push(usage);
            let key = KeyPair::generate()?;
            Ok((params.signed_by(&key, &issuer)?.pem(), key.serialize_pem()))
        };
        let (server_certificate, server_key) = leaf(
            vec![ip],
            ExtendedKeyUsagePurpose::ServerAuth,
            "Automata Temporal controller",
        )?;
        let (client_certificate, client_key) = leaf(
            vec![],
            ExtendedKeyUsagePurpose::ClientAuth,
            "Automata Temporal client",
        )?;
        Ok(Self {
            version: 1,
            ready: false,
            task_queue: format!("automata-{id}"),
            instance_id: id,
            address: address.to_string(),
            namespace: "default".to_string(),
            ca: ca_pem,
            server_certificate,
            server_key,
            client_certificate,
            client_key,
        })
    }

    pub fn load(state: &Path) -> Result<Self, Error> {
        let p = state.join(PROFILE_FILE);
        verify_private_owner(state, &p)?;
        let profile: Self = read_json(&p)?;
        if profile.version != 1
            || profile.namespace != "default"
            || profile.instance_id.len() != 32
            || profile.task_queue != format!("automata-{}", profile.instance_id)
        {
            return Err("invalid or unsupported controller profile".into());
        }
        parse_loopback_https(&profile.address)?;
        Ok(profile)
    }

    pub fn workflow_id(&self, mission_id: &str) -> Result<String, Error> {
        if !journal::valid_id(mission_id) {
            return Err("invalid mission_id".into());
        }
        Ok(format!("automata/{}/{}", self.instance_id, mission_id))
    }

    pub fn store(&self, state: &Path) -> WorkflowStore {
        WorkflowStore::new(state.join(DATABASE_FILE), &self.instance_id)
    }

    pub fn server_tls(&self) -> ServerTlsConfig {
        ServerTlsConfig::new()
            .identity(Identity::from_pem(
                &self.server_certificate,
                &self.server_key,
            ))
            .client_ca_root(Certificate::from_pem(&self.ca))
    }

    pub async fn client(&self) -> Result<Client, Error> {
        let tls = TlsOptions::builder()
            .server_root_ca_cert(self.ca.as_bytes().to_vec())
            .client_tls_options(
                ClientTlsOptions::builder()
                    .client_cert(self.client_certificate.as_bytes().to_vec())
                    .client_private_key(self.client_key.as_bytes().to_vec())
                    .build(),
            )
            .build();
        Ok(Client::connect(
            ConnectionOptions::new(self.address.parse::<Url>()?)
                .connect_timeout(Duration::from_secs(5))
                .tls_options(tls)
                .identity(format!("automata-{}", self.instance_id))
                .build(),
            ClientOptions::new(self.namespace.clone()).build(),
        )
        .await?)
    }
}

pub fn initialize(state: &Path, address: &str) -> Result<Profile, Error> {
    parse_loopback_https(address)?;
    ensure_private_dir(state)?;
    let state = fs::canonicalize(state)?;
    let state = state.as_path();
    let lock = File::open(state)?;
    lock.lock()?;
    let path = state.join(PROFILE_FILE);
    let mut profile = if path.try_exists()? {
        Profile::load(state)?
    } else {
        let profile = Profile::new(address)?;
        atomic_json(&path, &profile)?;
        profile
    };
    if profile.address != address {
        return Err("instance is already bound to another address".into());
    }
    if profile.ready {
        if !state.join(DATABASE_FILE).try_exists()? {
            return Err("workflow.sqlite is missing; refusing to recreate".into());
        }
        return Ok(profile);
    }
    profile.store(state).initialize()?;
    profile.ready = true;
    atomic_json(&path, &profile)?;
    Ok(profile)
}

pub fn build_workflow_input(
    profile: &Profile,
    spec: &MissionSpec,
    sha256: &str,
) -> Result<AutomataMissionInput, Error> {
    let steps = spec
        .ordered_steps()?
        .into_iter()
        .map(|s| WorkflowStepRef {
            id: s.id,
            agent: s.agent,
            timeout_seconds: s.timeout_seconds,
        })
        .collect();
    Ok(AutomataMissionInput {
        instance_id: profile.instance_id.clone(),
        mission_id: spec.mission_id.clone(),
        mission_sha256: sha256.to_string(),
        wait_on_block: spec.wait_on_block,
        steps,
    })
}

fn build_worker(state: &Path, profile: &Profile, client: Client) -> Result<Worker, Error> {
    let runtime = Runtime::from_current_tokio(Default::default())?;
    let options = WorkerOptions::new(&profile.task_queue)
        .register_workflow::<AutomataMissionWorkflow>()?
        .register_activities(AutomataActivities::new(state, profile.instance_id.clone()))
        .build();
    Ok(Worker::new(&runtime, client, options)?)
}

async fn start_or_attach(
    client: &Client,
    profile: &Profile,
    spec: &MissionSpec,
    sha256: &str,
) -> Result<(String, String, bool), Error> {
    let workflow_id = profile.workflow_id(&spec.mission_id)?;
    let input = build_workflow_input(profile, spec, sha256)?;
    let mut memo = MemoValues::new();
    memo.insert("automata_mission_sha256", sha256.to_string());
    memo.insert("automata_instance_id", profile.instance_id.clone());
    let opts = WorkflowStartOptions::new(profile.task_queue.clone(), workflow_id.clone())
        .id_reuse_policy(WorkflowIdReusePolicy::RejectDuplicate)
        .id_conflict_policy(WorkflowIdConflictPolicy::Fail)
        .memo(memo)
        .build();
    match client
        .start_workflow(AutomataMissionWorkflow::run, input, opts)
        .await
    {
        Ok(handle) => Ok((workflow_id, handle.run_id().unwrap_or_default().to_string(), false)),
        Err(WorkflowStartError::AlreadyStarted { .. }) => {
            let handle =
                client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id.clone());
            let existing = handle.describe(Default::default()).await?;
            if existing
                .memo()
                .get::<String>("automata_mission_sha256")?
                .as_deref()
                != Some(sha256)
                || existing
                    .memo()
                    .get::<String>("automata_instance_id")?
                    .as_deref()
                    != Some(&profile.instance_id)
            {
                return Err(
                    "mission_id already belongs to a different immutable spec".into(),
                );
            }
            Ok((workflow_id, existing.run_id().to_string(), true))
        }
        Err(e) => Err(e.into()),
    }
}

pub fn exit_code_for_receipt(receipt: &MissionReceipt) -> i32 {
    match receipt.status.as_str() {
        "accepted" => 0,
        "blocked" => 3,
        _ => 1,
    }
}

pub fn emit(value: &impl Serialize) -> Result<(), Error> {
    println!("{}", serde_json::to_string_pretty(value)?);
    Ok(())
}

pub async fn cmd_run(state: &Path, spec_path: &Path) -> Result<i32, Error> {
    ensure_private_dir(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let state = fs::canonicalize(state)?;
    let profile = if state.join(PROFILE_FILE).try_exists()? {
        Profile::load(&state)?
    } else {
        initialize(&state, DEFAULT_ADDRESS)?
    };
    let (spec, sha256) = MissionSpec::load_file(spec_path)?;
    persist_mission_if_absent(&state, &spec, &sha256)?;

    let engine = profile.store(&state).open().await?;
    let client = engine.client().await?;
    let (workflow_id, _run_id, _attached) =
        start_or_attach(&client, &profile, &spec, &sha256).await?;
    let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id.clone());

    let mut worker = build_worker(&state, &profile, client.clone())?;
    let stop = worker.shutdown_handle();
    let runner = async {
        let res = handle
            .get_result(WorkflowGetResultOptions::default())
            .await;
        stop();
        res
    };
    let (worker_res, result) = tokio::join!(worker.run(), runner);
    let shutdown_res = engine.shutdown().await;
    worker_res?;
    let receipt = result?;
    shutdown_res?;
    emit(&receipt)?;
    Ok(exit_code_for_receipt(&receipt))
}

pub async fn cmd_serve(state: &Path, no_worker: bool) -> Result<i32, Error> {
    use tokio::signal::unix::{SignalKind, signal};
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let addr = parse_loopback_https(&profile.address)?;

    let engine = profile.store(&state).open().await?;
    let mut worker = if no_worker {
        None
    } else {
        let client = engine.client().await?;
        Some(build_worker(&state, &profile, client)?)
    };
    let listener = engine.listen_tls(addr, profile.server_tls()).await?;
    println!(
        "{}",
        serde_json::json!({
            "event": "serving",
            "profile": "tokeira-sqlite",
            "address": profile.address,
            "task_queue": profile.task_queue,
            "state": state,
            "pid": std::process::id(),
        })
    );
    std::io::stdout().flush()?;

    let mut term = signal(SignalKind::terminate())?;
    let mut interrupt = signal(SignalKind::interrupt())?;
    let stop_handle = worker.as_ref().map(|w| w.shutdown_handle());
    let wait_signal = async {
        tokio::select! {
            _ = term.recv() => (),
            _ = interrupt.recv() => (),
        }
        if let Some(h) = stop_handle {
            h();
        }
    };
    let worker_res = if let Some(ref mut w) = worker {
        let (wr, ()) = tokio::join!(w.run(), wait_signal);
        wr
    } else {
        wait_signal.await;
        Ok(())
    };
    let net_res = listener.shutdown().await;
    let store_res = engine.shutdown().await;
    worker_res?;
    net_res?;
    store_res?;
    Ok(0)
}

pub async fn cmd_submit(state: &Path, spec_path: &Path) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let (spec, sha256) = MissionSpec::load_file(spec_path)?;
    persist_mission_if_absent(&state, &spec, &sha256)?;
    let client = profile.client().await?;
    let (workflow_id, run_id, attached) =
        start_or_attach(&client, &profile, &spec, &sha256).await?;
    emit(&serde_json::json!({
        "workflow_id": workflow_id,
        "run_id": run_id,
        "attached": attached,
        "mission_id": spec.mission_id,
        "mission_sha256": sha256,
        "task_queue": profile.task_queue,
    }))?;
    Ok(0)
}

pub async fn cmd_status(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let client = profile.client().await?;
    let workflow_id = profile.workflow_id(mission_id)?;
    let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id.clone());
    let desc = handle.describe(Default::default()).await?;
    let (receipt, progress) = if desc.status() == WorkflowExecutionStatus::Completed {
        (Some(handle.get_result(Default::default()).await?), None)
    } else {
        let p = tokio::time::timeout(
            Duration::from_secs(5),
            handle.query(AutomataMissionWorkflow::progress, (), Default::default()),
        )
        .await
        .ok()
        .and_then(|r| r.ok());
        (None, p)
    };
    let steps = inspect_steps(&state, mission_id).unwrap_or_default();
    emit(&serde_json::json!({
        "workflow_id": workflow_id,
        "run_id": desc.run_id(),
        "temporal_status": format!("{:?}", desc.status()),
        "progress": progress,
        "receipt": receipt,
        "steps": steps,
    }))?;
    Ok(0)
}

pub async fn cmd_wait(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let client = profile.client().await?;
    let workflow_id = profile.workflow_id(mission_id)?;
    let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id);
    let receipt = handle
        .get_result(WorkflowGetResultOptions::default())
        .await?;
    emit(&receipt)?;
    Ok(exit_code_for_receipt(&receipt))
}

pub async fn cmd_resume(
    state: &Path,
    mission_id: &str,
    retry_step: Option<&str>,
) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    if let Some(step_id) = retry_step {
        let mission = load_mission(&state, mission_id)?;
        let mut step = load_step(&state, mission_id, step_id)?;
        if !matches!(step.state, StepState::Blocked | StepState::Failed) {
            return Err(format!(
                "step '{step_id}' is in state {:?}; --retry-step only applies to blocked or failed steps",
                step.state
            )
            .into());
        }
        let spec = mission.spec.steps.iter().find(|s| s.id == step_id)
            .ok_or("unknown retry step")?;
        let next = step.attempt.checked_add(1).ok_or("attempt counter exhausted")?;
        step = crate::journal::StepJournal::initial(mission_id, spec);
        step.attempt = next;
        save_step(&state, &step)?;
    }
    let client = profile.client().await?;
    let workflow_id = profile.workflow_id(mission_id)?;
    let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id.clone());
    handle
        .signal(AutomataMissionWorkflow::resume, (), Default::default())
        .await?;
    emit(&serde_json::json!({
        "workflow_id": workflow_id,
        "resumed": true,
        "retry_step": retry_step,
    }))?;
    Ok(0)
}

pub async fn cmd_history(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let workflow_id = profile.workflow_id(mission_id)?;
    if profile.client().await.is_ok() {
        let client = profile.client().await?;
        let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id.clone());
        let bytes = handle.fetch_history(Default::default()).to_json().await?;
        println!("{}", String::from_utf8(bytes)?);
        return Ok(0);
    }
    // Offline fallback: open the stopped SQLite engine exclusively to read history.
    let state = fs::canonicalize(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let engine = profile.store(&state).open().await?;
    let client = engine.client().await?;
    let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(workflow_id);
    let bytes = handle.fetch_history(Default::default()).to_json().await?;
    let shutdown_res = engine.shutdown().await;
    shutdown_res?;
    println!("{}", String::from_utf8(bytes)?);
    Ok(0)
}

pub fn inspect_steps(state: &Path, mission_id: &str) -> Result<Vec<StepJournal>, Error> {
    let mission = load_mission(state, mission_id)?;
    let mut out = Vec::new();
    for step in mission.spec.ordered_steps()? {
        out.push(load_step(state, mission_id, &step.id)?);
    }
    Ok(out)
}

pub fn cmd_inspect(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let state = fs::canonicalize(state)?;
    let mission = load_mission(&state, mission_id)?;
    let steps = inspect_steps(&state, mission_id)?;
    emit(&serde_json::json!({
        "mission_id": mission.mission_id,
        "sha256": mission.sha256,
        "steps": steps,
    }))?;
    Ok(0)
}

pub fn cmd_verify(state: &Path) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    profile.store(&state).verify()?;
    let missions = verify_journals(&state)?;
    emit(&serde_json::json!({
        "verified": true,
        "instance_id": profile.instance_id,
        "workflow_store": "sqlite",
        "missions": missions,
    }))?;
    Ok(0)
}

pub async fn cmd_replay(history_path: &Path) -> Result<i32, Error> {
    let bytes = fs::read(history_path)?;
    replay_history(&bytes).await?;
    emit(&serde_json::json!({"replay": "passed"}))?;
    Ok(0)
}
