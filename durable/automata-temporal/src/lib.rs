//! Embedded Temporal durable runner for hermetic Automata agents (via tokeira-sqlite).
pub mod journal;
pub mod workflow;

use futures::future::join_all;
use journal::{
    Error, MissionSpec, OwnerLock, StepJournal, StepState, atomic_json, ensure_private_dir,
    load_mission, load_step, persist_mission_if_absent, random_token_hex, read_json, save_step,
    verify_journals, verify_private_owner,
};
use rcgen::{BasicConstraints, CertificateParams, DnType, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair, KeyUsagePurpose};
use serde::{Deserialize, Serialize};
use std::{fs::{self, File}, io::Write, net::{IpAddr, SocketAddr}, path::{Path, PathBuf}, sync::Arc, time::Duration};
use temporalio_client::{
    Client, ClientOptions, ClientTlsOptions, ConnectionOptions, TlsOptions, Url,
    WorkflowExecutionStatus, WorkflowGetResultOptions, WorkflowIdConflictPolicy,
    WorkflowIdReusePolicy, WorkflowStartOptions, errors::WorkflowStartError,
};
use temporalio_common::MemoValues;
use temporalio_sdk::{Runtime, Worker, WorkerOptions};
use tokeira_sqlite::WorkflowStore;
use tonic::transport::{Certificate, Identity, ServerTlsConfig};
use workflow::{AutomataActivities, AutomataMissionInput, AutomataMissionWorkflow, MissionReceipt, WorkflowStepRef, replay_history};

pub const PROFILE_FILE: &str = "controller.json";
pub const DATABASE_FILE: &str = "workflow.sqlite";
pub const LOCK_FILE: &str = "owner.lock";
pub const DEFAULT_ADDRESS: &str = "https://127.0.0.1:17333";

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Profile {
    pub version: u32, pub ready: bool, pub instance_id: String, pub task_queue: String,
    pub address: String, pub namespace: String, pub ca: String,
    pub server_certificate: String, pub server_key: String, pub client_certificate: String, pub client_key: String,
}

pub fn parse_loopback_https(address: &str) -> Result<SocketAddr, Error> {
    let url: Url = address.parse()?;
    let ip: IpAddr = url.host_str().ok_or("missing IP")?.trim_matches(['[', ']']).parse()?;
    let port = url.port_or_known_default().ok_or("missing port")?;
    if !ip.is_loopback() || url.scheme() != "https" || port == 0 || !url.username().is_empty()
        || url.password().is_some() || url.path() != "/" || url.query().is_some() || url.fragment().is_some()
    {
        return Err("expected an https endpoint on a numeric loopback IP and nonzero port".into());
    }
    Ok(SocketAddr::new(ip, port))
}

impl Profile {
    pub fn new(address: &str) -> Result<Self, Error> {
        let ip = parse_loopback_https(address)?.ip().to_string();
        let id = random_token_hex()?;
        let mut ca = CertificateParams::new(Vec::new())?;
        ca.is_ca = IsCa::Ca(BasicConstraints::Constrained(0));
        ca.distinguished_name.push(DnType::CommonName, format!("Automata Temporal {id}"));
        ca.key_usages.push(KeyUsagePurpose::KeyCertSign);
        let ca_key = KeyPair::generate()?;
        let ca_pem = ca.self_signed(&ca_key)?.pem();
        let issuer = Issuer::new(ca, ca_key);
        let leaf = |names, usage, name| -> Result<(String, String), Error> {
            let mut p = CertificateParams::new(names)?;
            p.distinguished_name.push(DnType::CommonName, name);
            p.key_usages.push(KeyUsagePurpose::DigitalSignature);
            p.extended_key_usages.push(usage);
            let k = KeyPair::generate()?;
            Ok((p.signed_by(&k, &issuer)?.pem(), k.serialize_pem()))
        };
        let (server_certificate, server_key) = leaf(vec![ip], ExtendedKeyUsagePurpose::ServerAuth, "Automata Temporal controller")?;
        let (client_certificate, client_key) = leaf(vec![], ExtendedKeyUsagePurpose::ClientAuth, "Automata Temporal client")?;
        Ok(Self {
            version: 1, ready: false, task_queue: format!("automata-{id}"), instance_id: id,
            address: address.into(), namespace: "default".into(), ca: ca_pem,
            server_certificate, server_key, client_certificate, client_key,
        })
    }

    pub fn load(state: &Path) -> Result<Self, Error> {
        let p = state.join(PROFILE_FILE);
        verify_private_owner(state, &p)?;
        let prof: Self = read_json(&p)?;
        if prof.version != 1 || prof.namespace != "default" || prof.instance_id.len() != 32 || prof.task_queue != format!("automata-{}", prof.instance_id) {
            return Err("invalid or unsupported controller profile".into());
        }
        parse_loopback_https(&prof.address)?;
        Ok(prof)
    }

    pub fn workflow_id(&self, mission_id: &str) -> Result<String, Error> {
        if !journal::valid_id(mission_id) { return Err("invalid mission_id".into()); }
        Ok(format!("automata/{}/{}", self.instance_id, mission_id))
    }

    pub fn store(&self, state: &Path) -> WorkflowStore { WorkflowStore::new(state.join(DATABASE_FILE), &self.instance_id) }

    pub fn server_tls(&self) -> ServerTlsConfig {
        ServerTlsConfig::new().identity(Identity::from_pem(&self.server_certificate, &self.server_key)).client_ca_root(Certificate::from_pem(&self.ca))
    }

    pub async fn client(&self) -> Result<Client, Error> {
        let tls = TlsOptions::builder().server_root_ca_cert(self.ca.as_bytes().to_vec())
            .client_tls_options(ClientTlsOptions::builder().client_cert(self.client_certificate.as_bytes().to_vec()).client_private_key(self.client_key.as_bytes().to_vec()).build()).build();
        Ok(Client::connect(ConnectionOptions::new(self.address.parse::<Url>()?).connect_timeout(Duration::from_secs(5)).tls_options(tls).identity(format!("automata-{}", self.instance_id)).build(), ClientOptions::new(self.namespace.clone()).build()).await?)
    }
}

pub fn initialize(state: &Path, address: &str) -> Result<Profile, Error> {
    parse_loopback_https(address)?;
    ensure_private_dir(state)?;
    let state = fs::canonicalize(state)?;
    let _lock = File::open(&state)?.lock()?;
    let path = state.join(PROFILE_FILE);
    let mut prof = if path.try_exists()? { Profile::load(&state)? } else { let p = Profile::new(address)?; atomic_json(&path, &p)?; p };
    if prof.address != address { return Err("instance is already bound to another address".into()); }
    if prof.ready {
        if !state.join(DATABASE_FILE).try_exists()? { return Err("workflow.sqlite is missing; refusing to recreate".into()); }
        return Ok(prof);
    }
    prof.store(&state).initialize()?;
    prof.ready = true;
    atomic_json(&path, &prof)?;
    Ok(prof)
}

fn open_or_init(state: &Path) -> Result<(PathBuf, Profile), Error> {
    ensure_private_dir(state)?;
    let state = fs::canonicalize(state)?;
    let prof = if state.join(PROFILE_FILE).try_exists()? { Profile::load(&state)? } else { initialize(&state, DEFAULT_ADDRESS)? };
    Ok((state, prof))
}

pub fn build_workflow_input(profile: &Profile, spec: &MissionSpec, sha256: &str) -> Result<AutomataMissionInput, Error> {
    let steps = spec.ordered_steps()?.into_iter().map(|s| WorkflowStepRef { id: s.id, agent: s.agent, timeout_seconds: s.timeout_seconds, depends: s.depends }).collect();
    Ok(AutomataMissionInput { instance_id: profile.instance_id.clone(), mission_id: spec.mission_id.clone(), mission_sha256: sha256.into(), wait_on_block: spec.wait_on_block, steps })
}

fn build_worker(state: &Path, profile: &Profile, client: Client) -> Result<Worker, Error> {
    let runtime = Runtime::from_current_tokio(Default::default())?;
    let opts = WorkerOptions::new(&profile.task_queue)
        .register_workflow::<AutomataMissionWorkflow>()?
        .register_activities(AutomataActivities::new(state, profile.instance_id.clone()))
        .build();
    Ok(Worker::new(&runtime, client, opts)?)
}

async fn start_or_attach(client: &Client, profile: &Profile, spec: &MissionSpec, sha256: &str) -> Result<(String, String, bool), Error> {
    let wf_id = profile.workflow_id(&spec.mission_id)?;
    let mut memo = MemoValues::new();
    memo.insert("automata_mission_sha256", sha256.to_string());
    memo.insert("automata_instance_id", profile.instance_id.clone());
    let opts = WorkflowStartOptions::new(profile.task_queue.clone(), wf_id.clone())
        .id_reuse_policy(WorkflowIdReusePolicy::RejectDuplicate)
        .id_conflict_policy(WorkflowIdConflictPolicy::Fail)
        .memo(memo).build();
    match client.start_workflow(AutomataMissionWorkflow::run, build_workflow_input(profile, spec, sha256)?, opts).await {
        Ok(h) => Ok((wf_id, h.run_id().unwrap_or_default().into(), false)),
        Err(WorkflowStartError::AlreadyStarted { .. }) => {
            let ex = client.get_workflow_handle::<AutomataMissionWorkflow>(wf_id.clone()).describe(Default::default()).await?;
            if ex.memo().get::<String>("automata_mission_sha256")?.as_deref() != Some(sha256)
                || ex.memo().get::<String>("automata_instance_id")?.as_deref() != Some(&profile.instance_id)
            {
                return Err("mission_id already belongs to a different immutable spec".into());
            }
            Ok((wf_id, ex.run_id().into(), true))
        }
        Err(e) => Err(e.into()),
    }
}

pub fn exit_code_for_receipt(r: &MissionReceipt) -> i32 {
    match r.status.as_str() { "accepted" => 0, "blocked" => 3, _ => 1 }
}
pub fn emit(value: &impl Serialize) -> Result<(), Error> { println!("{}", serde_json::to_string_pretty(value)?); Ok(()) }

pub async fn cmd_run(state: &Path, spec_path: &Path) -> Result<i32, Error> {
    let (state, profile) = open_or_init(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let (spec, sha) = MissionSpec::load_file(spec_path)?;
    persist_mission_if_absent(&state, &spec, &sha)?;
    let engine = profile.store(&state).open().await?;
    let client = engine.client().await?;
    let (wf_id, _, _) = start_or_attach(&client, &profile, &spec, &sha).await?;
    let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(wf_id);
    let mut worker = build_worker(&state, &profile, client.clone())?;
    let stop = worker.shutdown_handle();
    let (wr, res) = tokio::join!(worker.run(), async { let r = handle.get_result(WorkflowGetResultOptions::default()).await; stop(); r });
    engine.shutdown().await?;
    wr?;
    let receipt = res?;
    emit(&receipt)?;
    Ok(exit_code_for_receipt(&receipt))
}

/// Run multiple mission specs concurrently on ONE embedded tokeira-sqlite engine + ONE worker,
/// with in-process Temporal history replay verification.
pub async fn cmd_batch(state: &Path, concurrency: usize, spec_paths: &[PathBuf]) -> Result<i32, Error> {
    let (state, profile) = open_or_init(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let mut loaded = Vec::with_capacity(spec_paths.len());
    for sp in spec_paths {
        let (spec, sha) = MissionSpec::load_file(sp)?;
        persist_mission_if_absent(&state, &spec, &sha)?;
        loaded.push((spec, sha));
    }
    let engine = profile.store(&state).open().await?;
    let client = engine.client().await?;
    let mut worker = build_worker(&state, &profile, client.clone())?;
    let stop = worker.shutdown_handle();
    let sem = Arc::new(tokio::sync::Semaphore::new(concurrency.max(1)));
    let runner = async {
        let futs = loaded.iter().map(|(spec, sha)| {
            let (client, prof, sem) = (client.clone(), profile.clone(), sem.clone());
            async move {
                let _permit = sem.acquire_owned().await.map_err(|e| -> Error { e.to_string().into() })?;
                let (wf_id, _, _) = start_or_attach(&client, &prof, spec, sha).await?;
                let handle = client.get_workflow_handle::<AutomataMissionWorkflow>(wf_id);
                let receipt = handle.get_result(WorkflowGetResultOptions::default()).await?;
                let hist = handle.fetch_history(Default::default()).to_json().await?;
                replay_history(&hist).await?;
                let vc = receipt.steps.iter().find(|s| s.verify_passed == Some(true) && s.verified_commit_id.is_some()).and_then(|s| s.verified_commit_id.clone());
                Ok::<_, Error>(serde_json::json!({"mission_id": spec.mission_id, "status": receipt.status, "replay": "passed", "verified_commit_id": vc, "receipt": receipt}))
            }
        });
        let out = join_all(futs).await;
        stop();
        out
    };
    let (wr, outs) = tokio::join!(worker.run(), runner);
    engine.shutdown().await?;
    wr?;
    profile.store(&state).verify()?;
    let mut missions = Vec::with_capacity(outs.len());
    let mut all_ok = true;
    for r in outs {
        let doc = r?;
        if doc["status"] != "accepted" { all_ok = false; }
        missions.push(doc);
    }
    emit(&serde_json::json!({"schema": "automata.batch/v1", "verified": true, "all_accepted": all_ok, "missions": missions}))?;
    Ok(if all_ok { 0 } else { 1 })
}

pub async fn cmd_serve(state: &Path, no_worker: bool) -> Result<i32, Error> {
    use tokio::signal::unix::{SignalKind, signal};
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let engine = profile.store(&state).open().await?;
    let mut worker = if no_worker { None } else { Some(build_worker(&state, &profile, engine.client().await?)?) };
    let listener = engine.listen_tls(parse_loopback_https(&profile.address)?, profile.server_tls()).await?;
    println!("{}", serde_json::json!({"event": "serving", "profile": "tokeira-sqlite", "address": profile.address, "task_queue": profile.task_queue, "state": state, "pid": std::process::id()}));
    std::io::stdout().flush()?;
    let (mut term, mut int) = (signal(SignalKind::terminate())?, signal(SignalKind::interrupt())?);
    let stop = worker.as_ref().map(|w| w.shutdown_handle());
    let wait = async { tokio::select! { _ = term.recv() => (), _ = int.recv() => () } if let Some(h) = stop { h(); } };
    let wr = if let Some(ref mut w) = worker { let (r, ()) = tokio::join!(w.run(), wait); r } else { wait.await; Ok(()) };
    listener.shutdown().await?;
    engine.shutdown().await?;
    wr?;
    Ok(0)
}

pub async fn cmd_submit(state: &Path, spec_path: &Path) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let (spec, sha) = MissionSpec::load_file(spec_path)?;
    persist_mission_if_absent(&state, &spec, &sha)?;
    let (wf_id, run_id, attached) = start_or_attach(&profile.client().await?, &profile, &spec, &sha).await?;
    emit(&serde_json::json!({"workflow_id": wf_id, "run_id": run_id, "attached": attached, "mission_id": spec.mission_id, "mission_sha256": sha, "task_queue": profile.task_queue}))?;
    Ok(0)
}

pub async fn cmd_status(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let wf_id = profile.workflow_id(mission_id)?;
    let h = profile.client().await?.get_workflow_handle::<AutomataMissionWorkflow>(wf_id.clone());
    let desc = h.describe(Default::default()).await?;
    let (receipt, progress) = if desc.status() == WorkflowExecutionStatus::Completed {
        (Some(h.get_result(Default::default()).await?), None)
    } else {
        (None, tokio::time::timeout(Duration::from_secs(5), h.query(AutomataMissionWorkflow::progress, (), Default::default())).await.ok().and_then(|r| r.ok()))
    };
    emit(&serde_json::json!({"workflow_id": wf_id, "run_id": desc.run_id(), "temporal_status": format!("{:?}", desc.status()), "progress": progress, "receipt": receipt, "steps": inspect_steps(&state, mission_id).unwrap_or_default()}))?;
    Ok(0)
}

pub async fn cmd_wait(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let r = profile.client().await?.get_workflow_handle::<AutomataMissionWorkflow>(profile.workflow_id(mission_id)?).get_result(WorkflowGetResultOptions::default()).await?;
    emit(&r)?;
    Ok(exit_code_for_receipt(&r))
}

pub async fn cmd_resume(state: &Path, mission_id: &str, retry_step: Option<&str>) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    if let Some(sid) = retry_step {
        let mission = load_mission(&state, mission_id)?;
        let prev = load_step(&state, mission_id, sid)?;
        if !matches!(prev.state, StepState::Blocked | StepState::Failed) {
            return Err(format!("step '{sid}' is {:?}; --retry-step requires blocked/failed", prev.state).into());
        }
        let spec = mission.spec.steps.iter().find(|s| s.id == sid).ok_or("unknown retry step")?;
        let mut next = StepJournal::initial(mission_id, spec);
        next.attempt = prev.attempt.checked_add(1).ok_or("attempt counter exhausted")?;
        save_step(&state, &next)?;
    }
    let wf_id = profile.workflow_id(mission_id)?;
    profile.client().await?.get_workflow_handle::<AutomataMissionWorkflow>(wf_id.clone()).signal(AutomataMissionWorkflow::resume, (), Default::default()).await?;
    emit(&serde_json::json!({"workflow_id": wf_id, "resumed": true, "retry_step": retry_step}))?;
    Ok(0)
}

pub async fn cmd_history(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let wf_id = profile.workflow_id(mission_id)?;
    if let Ok(client) = profile.client().await {
        let b = client.get_workflow_handle::<AutomataMissionWorkflow>(wf_id).fetch_history(Default::default()).to_json().await?;
        println!("{}", String::from_utf8(b)?);
        return Ok(0);
    }
    let state = fs::canonicalize(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    let engine = profile.store(&state).open().await?;
    let b = engine.client().await?.get_workflow_handle::<AutomataMissionWorkflow>(wf_id).fetch_history(Default::default()).to_json().await?;
    engine.shutdown().await?;
    println!("{}", String::from_utf8(b)?);
    Ok(0)
}

pub fn inspect_steps(state: &Path, mission_id: &str) -> Result<Vec<StepJournal>, Error> {
    let m = load_mission(state, mission_id)?;
    m.spec.ordered_steps()?.into_iter().map(|s| load_step(state, mission_id, &s.id)).collect()
}

pub fn cmd_inspect(state: &Path, mission_id: &str) -> Result<i32, Error> {
    let state = fs::canonicalize(state)?;
    let m = load_mission(&state, mission_id)?;
    let spec_steps: Vec<_> = m.spec.ordered_steps()?.into_iter().map(|s| serde_json::json!({"id": s.id, "agent": s.agent, "sandbox": s.sandbox, "workdir": s.workdir, "has_verifier": !s.verify_argv.is_empty()})).collect();
    emit(&serde_json::json!({"mission_id": m.mission_id, "sha256": m.sha256, "repo": m.spec.repo, "base_commit": m.spec.base_commit, "spec_steps": spec_steps, "steps": inspect_steps(&state, mission_id)?}))?;
    Ok(0)
}

pub fn cmd_verify(state: &Path) -> Result<i32, Error> {
    let profile = Profile::load(state)?;
    let state = fs::canonicalize(state)?;
    let _owner = OwnerLock::acquire(&state.join(LOCK_FILE))?;
    profile.store(&state).verify()?;
    emit(&serde_json::json!({"verified": true, "instance_id": profile.instance_id, "workflow_store": "sqlite", "missions": verify_journals(&state)?}))?;
    Ok(0)
}

pub async fn cmd_replay(history_path: &Path) -> Result<i32, Error> {
    replay_history(&fs::read(history_path)?).await?;
    emit(&serde_json::json!({"replay": "passed"}))?;
    Ok(0)
}
