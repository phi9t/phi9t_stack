//! Private local journal, exclusive ownership lock, and validated mission DAG specs.
use ring::{digest::{SHA256, digest}, rand::{SecureRandom, SystemRandom}};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, DirBuilder, File, OpenOptions},
    io::{Read, Write},
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
};

pub type Error = Box<dyn std::error::Error + Send + Sync>;
pub const MAX_SPEC_BYTES: usize = 256 * 1024;
pub const MAX_SUMMARY_CHARS: usize = 4096;
pub const MISSION_SCHEMA: &str = "automata.durable/v1";

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}
pub fn sha256_hex(bytes: &[u8]) -> String {
    hex(digest(&SHA256, bytes).as_ref())
}
pub fn random_token_hex() -> Result<String, Error> {
    let mut buf = [0u8; 16];
    SystemRandom::new().fill(&mut buf).map_err(|_| "CSPRNG failure")?;
    Ok(hex(&buf))
}
pub fn bounded_text(text: &str, max: usize) -> String {
    text.chars().take(max).collect()
}
pub fn bounded_head_tail(text: &str, max: usize) -> String {
    let total = text.chars().count();
    if total <= max {
        return text.to_string();
    }
    const MARKER: &str = "\n... [truncated] ...\n";
    let marker_len = MARKER.chars().count();
    if max <= marker_len {
        return bounded_text(text, max);
    }
    let avail = max - marker_len;
    let head_len = 1024.min(max / 4).min(avail / 2);
    let tail_len = avail - head_len;
    let head_end = text
        .char_indices()
        .nth(head_len)
        .map(|(idx, _)| idx)
        .unwrap_or(text.len());
    let tail_start = text
        .char_indices()
        .nth(total - tail_len)
        .map(|(idx, _)| idx)
        .unwrap_or(text.len());
    format!("{}{MARKER}{}", &text[..head_end], &text[tail_start..])
}
pub fn valid_id(v: &str) -> bool {
    !v.is_empty() && v.len() <= 96
        && v.bytes().next().is_some_and(|b| b.is_ascii_alphanumeric())
        && v.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}
fn is_commit_sha(v: &str) -> bool {
    v.len() == 40 && v.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub fn ensure_private_dir(path: &Path) -> Result<(), Error> {
    if path.exists() {
        let meta = fs::symlink_metadata(path)?;
        if !meta.is_dir() { return Err(format!("expected directory: {}", path.display()).into()); }
        if meta.mode() & 0o077 != 0 { fs::set_permissions(path, fs::Permissions::from_mode(0o700))?; }
        return Ok(());
    }
    DirBuilder::new().recursive(true).mode(0o700).create(path)?;
    Ok(())
}

pub fn read_json<T: for<'de> Deserialize<'de>>(path: &Path) -> Result<T, Error> {
    if !fs::symlink_metadata(path)?.is_file() {
        return Err(format!("expected regular file: {}", path.display()).into());
    }
    Ok(serde_json::from_slice(&fs::read(path)?)?)
}

pub fn atomic_json(path: &Path, value: &impl Serialize) -> Result<(), Error> {
    let parent = path.parent().ok_or("missing parent directory")?;
    ensure_private_dir(parent)?;
    let tmp = parent.join(format!(".automata-{}.tmp", random_token_hex()?));
    let mut f = OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)?;
    f.write_all(&serde_json::to_vec_pretty(value)?)?;
    f.write_all(b"\n")?;
    f.sync_all()?;
    drop(f);
    fs::rename(&tmp, path)?;
    if let Ok(dir) = File::open(parent) { let _ = dir.sync_all(); }
    Ok(())
}

pub struct OwnerLock { _file: File }
impl OwnerLock {
    pub fn acquire(path: &Path) -> Result<Self, Error> {
        ensure_private_dir(path.parent().ok_or("missing lock parent")?)?;
        let f = OpenOptions::new().read(true).write(true).create(true).mode(0o600).open(path)?;
        f.try_lock().map_err(|e| format!("state store is already locked by another owner: {e}"))?;
        Ok(Self { _file: f })
    }
}

pub fn verify_private_owner(dir: &Path, file: &Path) -> Result<(), Error> {
    let (dm, fm) = (fs::symlink_metadata(dir)?, fs::symlink_metadata(file)?);
    if !dm.is_dir() || !fm.is_file() || (dm.mode() | fm.mode()) & 0o077 != 0 || dm.uid() != fm.uid() {
        return Err("state directory and files must be private (0700/0600) with same owner".into());
    }
    Ok(())
}

fn default_timeout_seconds() -> u64 { 600 }

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepSpec {
    pub id: String,
    pub agent: String,
    #[serde(default)] pub depends: Vec<String>,
    #[serde(default)] pub workdir: Option<String>,
    #[serde(default)] pub sandbox: Option<String>,
    #[serde(default)] pub model: Option<String>,
    #[serde(default)] pub effort: Option<String>,
    #[serde(default)] pub grants: Vec<String>,
    #[serde(default = "default_timeout_seconds")] pub timeout_seconds: u64,
    pub prompt: String,
    #[serde(default)] pub verify_argv: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionSpec {
    pub schema: String,
    pub mission_id: String,
    pub automata_bin: String,
    #[serde(default, skip_serializing_if = "Option::is_none")] pub repo: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")] pub base_commit: Option<String>,
    #[serde(default)] pub wait_on_block: bool,
    pub steps: Vec<StepSpec>,
}

impl MissionSpec {
    pub fn load_file(path: &Path) -> Result<(Self, String), Error> {
        let mut bytes = Vec::new();
        File::open(path)?.take(MAX_SPEC_BYTES as u64 + 1).read_to_end(&mut bytes)?;
        if bytes.len() > MAX_SPEC_BYTES { return Err("mission spec exceeds 256 KiB".into()); }
        let spec: Self = serde_json::from_slice(&bytes)?;
        spec.validate()?;
        Ok((spec.clone(), sha256_hex(&serde_json::to_vec(&spec)?)))
    }

    pub fn validate(&self) -> Result<(), Error> {
        if self.schema != MISSION_SCHEMA { return Err(format!("expected schema {MISSION_SCHEMA}").into()); }
        if !valid_id(&self.mission_id) { return Err("invalid mission_id".into()); }
        if !Path::new(&self.automata_bin).is_absolute() { return Err("automata_bin must be absolute".into()); }
        if self.repo.as_deref().is_some_and(|r| !valid_id(r)) { return Err("invalid repo name".into()); }
        if self.base_commit.as_deref().is_some_and(|b| !is_commit_sha(b)) { return Err("base_commit must be 40-char lowercase hex".into()); }
        if self.steps.is_empty() { return Err("mission must contain at least one step".into()); }
        let mut ids = BTreeSet::new();
        for s in &self.steps {
            if !valid_id(&s.id) || !ids.insert(s.id.clone()) || !valid_id(&s.agent) {
                return Err(format!("invalid or duplicate step/agent id: {}", s.id).into());
            }
            if s.prompt.trim().is_empty() || s.prompt.contains('\0') { return Err(format!("step {} needs nonempty prompt", s.id).into()); }
            if !(1..=3600).contains(&s.timeout_seconds) { return Err(format!("step {} timeout out of range", s.id).into()); }
            if s.workdir.as_deref().is_some_and(|w| !Path::new(w).is_absolute()) { return Err(format!("step {} workdir must be absolute", s.id).into()); }
            if s.sandbox.as_deref().is_some_and(|b| !matches!(b, "read-only" | "workspace-write")) {
                return Err(format!("step {} invalid sandbox", s.id).into());
            }
            if s.grants.iter().any(|g| !matches!(g.as_str(), "ssh" | "kerberos" | "proxy")) {
                return Err(format!("step {} invalid grant", s.id).into());
            }
            if let Some(p) = s.verify_argv.first()
                && (!Path::new(p).is_absolute() || s.verify_argv.iter().any(|a| a.contains('\0')))
            {
                return Err(format!("step {} invalid verify_argv", s.id).into());
            }
        }
        let _ = self.wave_steps()?;
        Ok(())
    }

    /// Group steps into deterministic topological DAG waves (lexical order within each wave).
    pub fn wave_steps(&self) -> Result<Vec<Vec<StepSpec>>, Error> {
        let by_id: BTreeMap<&str, &StepSpec> = self.steps.iter().map(|s| (s.id.as_str(), s)).collect();
        let mut indeg: BTreeMap<&str, usize> = by_id.keys().map(|&k| (k, 0)).collect();
        let mut out: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
        for s in &self.steps {
            let mut seen = BTreeSet::new();
            for d in &s.depends {
                if !by_id.contains_key(d.as_str()) { return Err(format!("step {} depends on unknown step {d}", s.id).into()); }
                if d == &s.id { return Err(format!("step {} cannot depend on itself", s.id).into()); }
                if seen.insert(d.as_str()) {
                    *indeg.entry(s.id.as_str()).or_insert(0) += 1;
                    out.entry(d.as_str()).or_default().push(s.id.as_str());
                }
            }
        }
        let (mut waves, mut count) = (Vec::new(), 0usize);
        loop {
            let ready: Vec<&str> = indeg.iter().filter_map(|(&id, &deg)| (deg == 0).then_some(id)).collect();
            if ready.is_empty() { break; }
            let mut wave = Vec::with_capacity(ready.len());
            for id in &ready {
                indeg.remove(id);
                wave.push(by_id[id].clone());
                for child in out.get(id).into_iter().flatten() {
                    if let Some(deg) = indeg.get_mut(child) { *deg -= 1; }
                }
            }
            count += wave.len();
            waves.push(wave);
        }
        if count != self.steps.len() { return Err("mission step dependencies contain a cycle".into()); }
        Ok(waves)
    }

    pub fn ordered_steps(&self) -> Result<Vec<StepSpec>, Error> {
        Ok(self.wave_steps()?.into_iter().flatten().collect())
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum StepState { Pending, Dispatched, AgentCompleted, Verifying, Accepted, Failed, Blocked }

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepJournal {
    pub mission_id: String, pub step_id: String, pub agent: String,
    pub state: StepState, pub attempt: u32,
    pub scope: Option<String>, pub automata_run_id: Option<String>,
    pub backend: Option<String>, pub agent_digest: Option<String>,
    pub delegate_exit_code: Option<i32>, pub delegate_verdict: Option<String>,
    pub delegate_summary: Option<String>, pub verify_exit_code: Option<i32>,
    pub verify_passed: Option<bool>, pub verify_output: Option<String>,
    #[serde(default)] pub verified_commit_id: Option<String>,
    #[serde(default)] pub verified_conflicts: Option<bool>,
    pub error: Option<String>,
}

impl StepJournal {
    pub fn initial(mission_id: &str, step: &StepSpec) -> Self {
        Self {
            mission_id: mission_id.into(), step_id: step.id.clone(), agent: step.agent.clone(),
            state: StepState::Pending, attempt: 1,
            scope: None, automata_run_id: None, backend: None, agent_digest: None,
            delegate_exit_code: None, delegate_verdict: None, delegate_summary: None,
            verify_exit_code: None, verify_passed: None, verify_output: None,
            verified_commit_id: None, verified_conflicts: None, error: None,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionJournal { pub mission_id: String, pub sha256: String, pub spec: MissionSpec }

pub fn missions_dir(state: &Path) -> PathBuf { state.join("journal").join("missions") }
pub fn mission_journal_path(state: &Path, id: &str) -> PathBuf { missions_dir(state).join(format!("{id}.json")) }
pub fn step_journal_path(state: &Path, mid: &str, sid: &str) -> PathBuf {
    state.join("journal").join("steps").join(mid).join(format!("{sid}.json"))
}

pub fn persist_mission_if_absent(state: &Path, spec: &MissionSpec, sha256: &str) -> Result<MissionJournal, Error> {
    let path = mission_journal_path(state, &spec.mission_id);
    if path.try_exists()? {
        let existing: MissionJournal = read_json(&path)?;
        if existing.sha256 != sha256 {
            return Err(format!("mission '{}' already exists with a different immutable spec digest", spec.mission_id).into());
        }
        return Ok(existing);
    }
    let rec = MissionJournal { mission_id: spec.mission_id.clone(), sha256: sha256.into(), spec: spec.clone() };
    atomic_json(&path, &rec)?;
    for s in spec.ordered_steps()? {
        let sp = step_journal_path(state, &spec.mission_id, &s.id);
        if !sp.try_exists()? { atomic_json(&sp, &StepJournal::initial(&spec.mission_id, &s))?; }
    }
    Ok(rec)
}

pub fn load_mission(state: &Path, id: &str) -> Result<MissionJournal, Error> {
    if !valid_id(id) { return Err("invalid mission_id".into()); }
    let rec: MissionJournal = read_json(&mission_journal_path(state, id))?;
    rec.spec.validate()?;
    if rec.mission_id != id || rec.sha256 != sha256_hex(&serde_json::to_vec(&rec.spec)?) {
        return Err("mission journal integrity check failed".into());
    }
    Ok(rec)
}

pub fn load_step(state: &Path, mid: &str, sid: &str) -> Result<StepJournal, Error> {
    let rec: StepJournal = read_json(&step_journal_path(state, mid, sid))?;
    if rec.mission_id != mid || rec.step_id != sid { return Err("step journal identity mismatch".into()); }
    Ok(rec)
}

pub fn save_step(state: &Path, step: &StepJournal) -> Result<(), Error> {
    atomic_json(&step_journal_path(state, &step.mission_id, &step.step_id), step)
}

pub fn verify_journals(state: &Path) -> Result<usize, Error> {
    let root = missions_dir(state);
    if !root.try_exists()? { return Ok(0); }
    let mut count = 0usize;
    for e in fs::read_dir(root)? {
        let path = e?.path();
        if path.extension().and_then(|x| x.to_str()) != Some("json") { continue; }
        let stem = path.file_stem().and_then(|s| s.to_str()).ok_or("invalid mission filename")?;
        let m = load_mission(state, stem)?;
        for s in &m.spec.steps { let _ = load_step(state, &m.mission_id, &s.id)?; }
        count += 1;
    }
    Ok(count)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bounded_head_tail_preserves_head_tail_and_utf8() {
        assert_eq!(bounded_head_tail("short", 32), "short");
        let body = "é".repeat(5200);
        let text = format!("HEAD_START:{body}:TAIL_END");
        let out = bounded_head_tail(&text, MAX_SUMMARY_CHARS);
        assert!(out.chars().count() <= MAX_SUMMARY_CHARS);
        assert!(out.starts_with("HEAD_START:"));
        assert!(out.contains("\n... [truncated] ...\n"));
        assert!(out.ends_with(":TAIL_END"));
        assert!(bounded_head_tail("abcdef", 4).chars().count() <= 4);
    }
}
