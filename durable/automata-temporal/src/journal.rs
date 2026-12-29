//! Private local journal, exclusive ownership lock, and validated mission DAG specs.
use ring::{
    digest::{SHA256, digest},
    rand::{SecureRandom, SystemRandom},
};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    fs::{self, DirBuilder, File, OpenOptions},
    io::{Read, Write},
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
};

pub type Error = Box<dyn std::error::Error + Send + Sync>;

pub const MAX_SPEC_BYTES: usize = 256 * 1024;
pub const MAX_SUMMARY_CHARS: usize = 4096;
pub const MISSION_SCHEMA: &str = "automata.durable/v1";

pub fn sha256_hex(bytes: &[u8]) -> String {
    let d = digest(&SHA256, bytes);
    let mut out = String::with_capacity(64);
    for b in d.as_ref() {
        out.push_str(&format!("{b:02x}"));
    }
    out
}

pub fn random_token_hex() -> Result<String, Error> {
    let mut buf = [0u8; 16];
    SystemRandom::new()
        .fill(&mut buf)
        .map_err(|_| "CSPRNG failure")?;
    let mut out = String::with_capacity(32);
    for b in buf {
        out.push_str(&format!("{b:02x}"));
    }
    Ok(out)
}

pub fn bounded_text(text: &str, max_chars: usize) -> String {
    text.chars().take(max_chars).collect()
}

pub fn valid_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 96
        && value
            .bytes()
            .next()
            .is_some_and(|b| b.is_ascii_alphanumeric())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}

pub fn ensure_private_dir(path: &Path) -> Result<(), Error> {
    if path.exists() {
        let meta = fs::symlink_metadata(path)?;
        if !meta.is_dir() {
            return Err(format!("expected directory: {}", path.display()).into());
        }
        if meta.mode() & 0o077 != 0 {
            fs::set_permissions(path, fs::Permissions::from_mode(0o700))?;
        }
        return Ok(());
    }
    DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(path)?;
    Ok(())
}

pub fn read_json<T: for<'de> Deserialize<'de>>(path: &Path) -> Result<T, Error> {
    let meta = fs::symlink_metadata(path)?;
    if !meta.is_file() {
        return Err(format!("expected regular file: {}", path.display()).into());
    }
    let bytes = fs::read(path)?;
    Ok(serde_json::from_slice(&bytes)?)
}

pub fn atomic_json(path: &Path, value: &impl Serialize) -> Result<(), Error> {
    let parent = path.parent().ok_or("missing parent directory")?;
    ensure_private_dir(parent)?;
    let encoded = serde_json::to_vec_pretty(value)?;
    let tmp = parent.join(format!(".automata-{}.tmp", random_token_hex()?));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&tmp)?;
    file.write_all(&encoded)?;
    file.write_all(b"\n")?;
    file.sync_all()?;
    drop(file);
    fs::rename(&tmp, path)?;
    if let Ok(dir) = File::open(parent) {
        let _ = dir.sync_all();
    }
    Ok(())
}

pub struct OwnerLock {
    _file: File,
}

impl OwnerLock {
    pub fn acquire(path: &Path) -> Result<Self, Error> {
        let parent = path.parent().ok_or("missing lock parent")?;
        ensure_private_dir(parent)?;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .mode(0o600)
            .open(path)?;
        file.try_lock()
            .map_err(|e| format!("state store is already locked by another owner: {e}"))?;
        Ok(Self { _file: file })
    }
}

pub fn verify_private_owner(dir: &Path, file: &Path) -> Result<(), Error> {
    let dm = fs::symlink_metadata(dir)?;
    let fm = fs::symlink_metadata(file)?;
    if !dm.is_dir()
        || !fm.is_file()
        || (dm.mode() | fm.mode()) & 0o077 != 0
        || dm.uid() != fm.uid()
    {
        return Err("state directory and files must be private (0700/0600) with same owner".into());
    }
    Ok(())
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepSpec {
    pub id: String,
    pub agent: String,
    #[serde(default)]
    pub depends: Vec<String>,
    #[serde(default)]
    pub workdir: Option<String>,
    #[serde(default)]
    pub sandbox: Option<String>,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub effort: Option<String>,
    #[serde(default)]
    pub grants: Vec<String>,
    #[serde(default = "default_timeout_seconds")]
    pub timeout_seconds: u64,
    pub prompt: String,
    #[serde(default)]
    pub verify_argv: Vec<String>,
}

fn default_timeout_seconds() -> u64 {
    600
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionSpec {
    pub schema: String,
    pub mission_id: String,
    pub automata_bin: String,
    #[serde(default)]
    pub wait_on_block: bool,
    pub steps: Vec<StepSpec>,
}

impl MissionSpec {
    pub fn load_file(path: &Path) -> Result<(Self, String), Error> {
        let mut bytes = Vec::new();
        File::open(path)?
            .take(MAX_SPEC_BYTES as u64 + 1)
            .read_to_end(&mut bytes)?;
        if bytes.len() > MAX_SPEC_BYTES {
            return Err("mission spec exceeds 256 KiB".into());
        }
        let spec: Self = serde_json::from_slice(&bytes)?;
        spec.validate()?;
        let canonical = serde_json::to_vec(&spec)?;
        Ok((spec, sha256_hex(&canonical)))
    }

    pub fn validate(&self) -> Result<(), Error> {
        if self.schema != MISSION_SCHEMA {
            return Err(format!("expected schema {MISSION_SCHEMA}").into());
        }
        if !valid_id(&self.mission_id) {
            return Err("invalid mission_id".into());
        }
        if !Path::new(&self.automata_bin).is_absolute() {
            return Err("automata_bin must be an absolute path".into());
        }
        if self.steps.is_empty() {
            return Err("mission must contain at least one step".into());
        }
        let mut ids = BTreeSet::new();
        for step in &self.steps {
            if !valid_id(&step.id) {
                return Err(format!("invalid step id: {}", step.id).into());
            }
            if !ids.insert(step.id.clone()) {
                return Err(format!("duplicate step id: {}", step.id).into());
            }
            if !valid_id(&step.agent) {
                return Err(format!("invalid agent name in step {}", step.id).into());
            }
            if step.prompt.trim().is_empty() || step.prompt.contains('\0') {
                return Err(format!("step {} requires a nonempty prompt", step.id).into());
            }
            if step.timeout_seconds == 0 || step.timeout_seconds > 3600 {
                return Err(format!("step {} timeout_seconds must be in 1..=3600", step.id).into());
            }
            if let Some(wd) = &step.workdir
                && !Path::new(wd).is_absolute()
            {
                return Err(format!("step {} workdir must be absolute", step.id).into());
            }
            if let Some(sb) = &step.sandbox
                && !matches!(sb.as_str(), "read-only" | "workspace-write")
            {
                return Err(format!("step {} sandbox must be read-only or workspace-write", step.id).into());
            }
            for g in &step.grants {
                if !matches!(g.as_str(), "ssh" | "kerberos" | "proxy") {
                    return Err(format!("step {} has invalid grant '{g}'", step.id).into());
                }
            }
            if let Some(prog) = step.verify_argv.first() {
                if !Path::new(prog).is_absolute() {
                    return Err(
                        format!("step {} verify_argv[0] must be an absolute path", step.id).into(),
                    );
                }
                if step.verify_argv.iter().any(|a| a.contains('\0')) {
                    return Err(format!("step {} verify_argv contains NUL", step.id).into());
                }
            }
        }
        let _ = self.ordered_steps()?;
        Ok(())
    }

    /// Return steps in deterministic topological order (Kahn's algorithm, lexical tie-break).
    pub fn ordered_steps(&self) -> Result<Vec<StepSpec>, Error> {
        let by_id: BTreeMap<&str, &StepSpec> =
            self.steps.iter().map(|s| (s.id.as_str(), s)).collect();
        let mut indegree: BTreeMap<&str, usize> = BTreeMap::new();
        let mut outgoing: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
        for step in &self.steps {
            indegree.entry(step.id.as_str()).or_insert(0);
            let mut seen_dep = BTreeSet::new();
            for dep in &step.depends {
                if !by_id.contains_key(dep.as_str()) {
                    return Err(
                        format!("step {} depends on unknown step {}", step.id, dep).into(),
                    );
                }
                if dep == &step.id {
                    return Err(format!("step {} cannot depend on itself", step.id).into());
                }
                if seen_dep.insert(dep.as_str()) {
                    *indegree.entry(step.id.as_str()).or_insert(0) += 1;
                    outgoing.entry(dep.as_str()).or_default().push(step.id.as_str());
                }
            }
        }
        let mut ready: VecDeque<&str> = indegree
            .iter()
            .filter_map(|(id, deg)| (*deg == 0).then_some(*id))
            .collect();
        let mut order = Vec::with_capacity(self.steps.len());
        while let Some(id) = ready.pop_front() {
            order.push(by_id[id].clone());
            if let Some(children) = outgoing.get(id) {
                for child in children {
                    let deg = indegree.get_mut(child).ok_or("missing indegree")?;
                    *deg -= 1;
                    if *deg == 0 {
                        ready.push_back(child);
                    }
                }
            }
        }
        if order.len() != self.steps.len() {
            return Err("mission step dependencies contain a cycle".into());
        }
        Ok(order)
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum StepState {
    Pending,
    Dispatched,
    AgentCompleted,
    Verifying,
    Accepted,
    Failed,
    Blocked,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepJournal {
    pub mission_id: String,
    pub step_id: String,
    pub agent: String,
    pub state: StepState,
    pub attempt: u32,
    pub scope: Option<String>,
    pub automata_run_id: Option<String>,
    pub backend: Option<String>,
    pub agent_digest: Option<String>,
    pub delegate_exit_code: Option<i32>,
    pub delegate_verdict: Option<String>,
    pub delegate_summary: Option<String>,
    pub verify_exit_code: Option<i32>,
    pub verify_passed: Option<bool>,
    pub verify_output: Option<String>,
    pub error: Option<String>,
}

impl StepJournal {
    pub fn initial(mission_id: &str, step: &StepSpec) -> Self {
        Self {
            mission_id: mission_id.to_string(),
            step_id: step.id.clone(),
            agent: step.agent.clone(),
            state: StepState::Pending,
            attempt: 1,
            scope: None,
            automata_run_id: None,
            backend: None,
            agent_digest: None,
            delegate_exit_code: None,
            delegate_verdict: None,
            delegate_summary: None,
            verify_exit_code: None,
            verify_passed: None,
            verify_output: None,
            error: None,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionJournal {
    pub mission_id: String,
    pub sha256: String,
    pub spec: MissionSpec,
}

pub fn missions_dir(state: &Path) -> PathBuf {
    state.join("journal").join("missions")
}

pub fn steps_dir(state: &Path, mission_id: &str) -> PathBuf {
    state.join("journal").join("steps").join(mission_id)
}

pub fn mission_journal_path(state: &Path, mission_id: &str) -> PathBuf {
    missions_dir(state).join(format!("{mission_id}.json"))
}

pub fn step_journal_path(state: &Path, mission_id: &str, step_id: &str) -> PathBuf {
    steps_dir(state, mission_id).join(format!("{step_id}.json"))
}

pub fn persist_mission_if_absent(
    state: &Path,
    spec: &MissionSpec,
    sha256: &str,
) -> Result<MissionJournal, Error> {
    let path = mission_journal_path(state, &spec.mission_id);
    if path.try_exists()? {
        let existing: MissionJournal = read_json(&path)?;
        if existing.sha256 != sha256 {
            return Err(format!(
                "mission '{}' already exists with a different immutable spec digest",
                spec.mission_id
            )
            .into());
        }
        return Ok(existing);
    }
    let record = MissionJournal {
        mission_id: spec.mission_id.clone(),
        sha256: sha256.to_string(),
        spec: spec.clone(),
    };
    atomic_json(&path, &record)?;
    for step in spec.ordered_steps()? {
        let sp = step_journal_path(state, &spec.mission_id, &step.id);
        if !sp.try_exists()? {
            atomic_json(&sp, &StepJournal::initial(&spec.mission_id, &step))?;
        }
    }
    Ok(record)
}

pub fn load_mission(state: &Path, mission_id: &str) -> Result<MissionJournal, Error> {
    if !valid_id(mission_id) {
        return Err("invalid mission_id".into());
    }
    let record: MissionJournal = read_json(&mission_journal_path(state, mission_id))?;
    record.spec.validate()?;
    let expected = sha256_hex(&serde_json::to_vec(&record.spec)?);
    if record.mission_id != mission_id || record.sha256 != expected {
        return Err("mission journal integrity check failed".into());
    }
    Ok(record)
}

pub fn load_step(state: &Path, mission_id: &str, step_id: &str) -> Result<StepJournal, Error> {
    let record: StepJournal = read_json(&step_journal_path(state, mission_id, step_id))?;
    if record.mission_id != mission_id || record.step_id != step_id {
        return Err("step journal identity mismatch".into());
    }
    Ok(record)
}

pub fn save_step(state: &Path, step: &StepJournal) -> Result<(), Error> {
    atomic_json(
        &step_journal_path(state, &step.mission_id, &step.step_id),
        step,
    )
}

pub fn verify_journals(state: &Path) -> Result<usize, Error> {
    let root = missions_dir(state);
    if !root.try_exists()? {
        return Ok(0);
    }
    let mut count = 0usize;
    for entry in fs::read_dir(root)? {
        let entry = entry?;
        let path = entry.path();
        if path.extension().and_then(|e| e.to_str()) != Some("json") {
            continue;
        }
        let stem = path
            .file_stem()
            .and_then(|s| s.to_str())
            .ok_or("invalid mission filename")?;
        let mission = load_mission(state, stem)?;
        for step in &mission.spec.steps {
            let _ = load_step(state, &mission.mission_id, &step.id)?;
        }
        count += 1;
    }
    Ok(count)
}
