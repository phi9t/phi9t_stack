//! Replayable Temporal workflow and idempotent hermetic Automata step activities.
use crate::journal::{
    Error, MAX_SUMMARY_CHARS, StepJournal, StepSpec, StepState, bounded_head_tail, bounded_text,
    load_mission, load_step, random_token_hex, save_step,
};
use futures::future::join_all;
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    path::{Path, PathBuf},
    process::Stdio,
    sync::Arc,
    time::Duration,
};
use temporalio_common::RetryPolicy;
use temporalio_macros::{activities, workflow, workflow_methods};
use temporalio_sdk::{
    ActivityCancellationType, ActivityOptions, ApplicationFailure, SyncWorkflowContext,
    WorkflowContext, WorkflowContextView, WorkflowResult,
    activities::{ActivityContext, ActivityError},
    workflow_replayer::{WorkflowReplayer, WorkflowReplayerOptions},
};
use tokio::process::Command;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct WorkflowStepRef {
    pub id: String,
    pub agent: String,
    pub timeout_seconds: u64,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub depends: Vec<String>,
}

/// Bounded workflow input; prompts and full receipts stay in local journal files.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct AutomataMissionInput {
    pub instance_id: String,
    pub mission_id: String,
    pub mission_sha256: String,
    pub wait_on_block: bool,
    pub steps: Vec<WorkflowStepRef>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepInput { pub instance_id: String, pub mission_id: String, pub step_id: String }

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepReceipt {
    pub step_id: String, pub agent: String, pub state: StepState, pub attempt: u32,
    pub automata_run_id: Option<String>, pub backend: Option<String>, pub agent_digest: Option<String>,
    pub verify_passed: Option<bool>,
    #[serde(default)] pub verified_commit_id: Option<String>,
    #[serde(default)] pub verified_conflicts: Option<bool>,
    pub error: Option<String>,
}

impl From<&StepJournal> for StepReceipt {
    fn from(j: &StepJournal) -> Self {
        Self {
            step_id: j.step_id.clone(), agent: j.agent.clone(), state: j.state.clone(), attempt: j.attempt,
            automata_run_id: j.automata_run_id.clone(), backend: j.backend.clone(), agent_digest: j.agent_digest.clone(),
            verify_passed: j.verify_passed, verified_commit_id: j.verified_commit_id.clone(),
            verified_conflicts: j.verified_conflicts, error: j.error.clone().map(|s| bounded_text(&s, MAX_SUMMARY_CHARS)),
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionProgress {
    pub mission_id: String, pub current_step: Option<String>,
    pub blocked_step: Option<String>, pub completed_steps: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionReceipt { pub mission_id: String, pub status: String, pub steps: Vec<StepReceipt> }

fn permanent(msg: impl Into<String>) -> ActivityError {
    ActivityError::application(ApplicationFailure::non_retryable(bounded_text(&msg.into(), MAX_SUMMARY_CHARS)))
}

async fn run_command_with_heartbeat(ctx: &ActivityContext, mut cmd: Command, timeout: Duration) -> Result<(Option<i32>, String, String), ActivityError> {
    use tokio::io::AsyncReadExt;
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped()).stdin(Stdio::null()).kill_on_drop(true);
    let mut child = cmd.spawn().map_err(|e| permanent(format!("spawn failed: {e}")))?;
    let mut out_p = child.stdout.take().ok_or_else(|| permanent("no stdout"))?;
    let mut err_p = child.stderr.take().ok_or_else(|| permanent("no stderr"))?;
    let read_out = tokio::spawn(async move { let mut b = Vec::new(); let _ = out_p.read_to_end(&mut b).await; String::from_utf8_lossy(&b).into_owned() });
    let read_err = tokio::spawn(async move { let mut b = Vec::new(); let _ = err_p.read_to_end(&mut b).await; String::from_utf8_lossy(&b).into_owned() });
    let deadline = tokio::time::sleep(timeout);
    tokio::pin!(deadline);
    let mut hb = tokio::time::interval(Duration::from_secs(2));
    let status = loop {
        tokio::select! {
            res = child.wait() => break res.map_err(|e| permanent(format!("wait failed: {e}")))?,
            _ = hb.tick() => {
                let _ = ctx.record_heartbeat(()).await;
                if ctx.is_cancelled() {
                    let _ = child.kill().await; let _ = child.wait().await;
                    return Err(ActivityError::cancelled());
                }
            }
            _ = &mut deadline => {
                let _ = child.kill().await; let _ = child.wait().await;
                return Ok((None, String::new(), "command timed out".into()));
            }
        }
    };
    Ok((status.code(), read_out.await.unwrap_or_default(), read_err.await.unwrap_or_default()))
}

fn locate_jj_bin() -> String {
    std::env::var("HOME").ok()
        .map(|h| PathBuf::from(h).join(".local/bin/jj"))
        .filter(|p| p.is_file())
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_else(|| "jj".into())
}

/// Single batched jj call capturing `@` commit_id and any conflict across `::@`.
async fn capture_jj_verified_commit(workdir: &Path) -> Result<(Option<String>, Option<bool>), String> {
    if !workdir.join(".jj").is_dir() { return Ok((None, None)); }
    let tpl = "separate(\" \", commit_id, conflict, if(self.contained_in(\"@\"), \"W\", \"-\")) ++ \"\\n\"";
    let out = Command::new(locate_jj_bin())
        .args(["--no-pager", "-R"]).arg(workdir)
        .args(["log", "-r", "@ | (::@ & conflicts())", "--no-graph", "-T", tpl])
        .stdin(Stdio::null()).output().await
        .map_err(|e| format!("jj log failed: {e}"))?;
    if !out.status.success() {
        return Err(format!("jj log failed: {}", bounded_text(&String::from_utf8_lossy(&out.stderr), 256)));
    }
    let (mut head, mut has_conflicts) = (None, false);
    for line in String::from_utf8_lossy(&out.stdout).lines() {
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.len() != 3 { continue; }
        if parts[1] == "true" { has_conflicts = true; }
        if parts[2] == "W" { head = Some(parts[0].to_string()); }
    }
    let cid = head.ok_or("missing @ commit_id from jj")?;
    if cid.len() != 40 || !cid.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
        return Err(format!("unexpected jj commit_id: {cid}"));
    }
    Ok((Some(cid), Some(has_conflicts)))
}

async fn run_json_cmd(mut cmd: Command, timeout: Duration) -> Result<serde_json::Value, String> {
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped()).stdin(Stdio::null()).kill_on_drop(true);
    let out = tokio::time::timeout(timeout, cmd.output()).await
        .map_err(|_| "reconciliation command timed out".to_string())?
        .map_err(|e| format!("reconciliation spawn failed: {e}"))?;
    if !out.status.success() {
        return Err(format!("reconciliation exited {:?}: {}", out.status.code(), bounded_text(&String::from_utf8_lossy(&out.stderr), 512)));
    }
    serde_json::from_slice(&out.stdout).map_err(|e| format!("invalid JSON: {e}"))
}

fn same_attempt(j: &StepJournal, v: &serde_json::Value) -> bool {
    let (Some(id), Some(scope)) = (&j.automata_run_id, &j.scope) else { return false; };
    let r = v.get("receipt").unwrap_or(v);
    r["schema"] == "automata.delegation/v1" && r["run_id"] == id.as_str() && r["scope"] == scope.as_str() && r["worker"] == j.agent.as_str()
}
fn matches_attempt(j: &StepJournal, v: &serde_json::Value) -> bool {
    let r = v.get("receipt").unwrap_or(v);
    same_attempt(j, v) && r["verdict"] == "ok" && r["ok"] == true && r["exit_code"] == 0 && r["timed_out"] == false
}

async fn reconcile_dispatched_step(automata_bin: &str, j: &StepJournal) -> Result<Option<serde_json::Value>, String> {
    let Some(rid) = &j.automata_run_id else { return Ok(None); };
    let mut cmd = Command::new(automata_bin);
    cmd.args(["inspect", rid, "--json"]);
    let inspected = run_json_cmd(cmd, Duration::from_secs(30)).await?;
    Ok(matches_attempt(j, &inspected).then_some(inspected))
}

fn apply_delegate_json(j: &mut StepJournal, v: &serde_json::Value) {
    let r = v.get("receipt").unwrap_or(v);
    if let Some(b) = r.get("backend").and_then(|x| x.as_str()) { j.backend = Some(b.into()); }
    if let Some(d) = r.get("agent_digest").and_then(|x| x.as_str()) { j.agent_digest = Some(d.into()); }
    if let Some(vd) = r.get("verdict").and_then(|x| x.as_str()) { j.delegate_verdict = Some(vd.into()); }
    if let Some(s) = r.get("sanitized_summary").or_else(|| r.get("last_message")).or_else(|| r.get("summary")).and_then(|x| x.as_str()) {
        j.delegate_summary = Some(bounded_text(s, MAX_SUMMARY_CHARS));
    }
}

fn build_delegate_command(bin: &str, step: &StepSpec, scope: &str, run_id: &str) -> Command {
    let mut cmd = Command::new(bin);
    cmd.args(["delegate", "--agent", &step.agent, "--scope", scope, "--run-id", run_id]);
    if let Some(wd) = &step.workdir { cmd.args(["--workdir", wd]); }
    if let Some(sb) = &step.sandbox { cmd.args(["--sandbox", sb]); }
    if let Some(m) = &step.model { cmd.args(["--model", m]); }
    if let Some(e) = &step.effort { cmd.args(["--effort", e]); }
    for g in &step.grants { cmd.args(["--grant", g]); }
    cmd.args(["--timeout", &step.timeout_seconds.to_string(), "--json", "--", &step.prompt]);
    cmd
}

pub struct AutomataActivities {
    state: PathBuf,
    instance_id: String,
    step_locks: Arc<tokio::sync::Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>>,
}

impl AutomataActivities {
    pub fn new(state: &Path, instance_id: String) -> Self {
        Self { state: state.to_path_buf(), instance_id, step_locks: Arc::new(tokio::sync::Mutex::new(HashMap::new())) }
    }

    async fn step_mutex(&self, key: String) -> Arc<tokio::sync::Mutex<()>> {
        let mut map = self.step_locks.lock().await;
        map.entry(key).or_insert_with(|| Arc::new(tokio::sync::Mutex::new(()))).clone()
    }

    async fn execute_step(&self, ctx: ActivityContext, input: StepInput) -> Result<StepReceipt, ActivityError> {
        if input.instance_id != self.instance_id { return Err(permanent("workflow belongs to another state store")); }
        let mtx = self.step_mutex(format!("{}/{}", input.mission_id, input.step_id)).await;
        let _guard = mtx.lock().await;
        let mission = load_mission(&self.state, &input.mission_id).map_err(|e| permanent(format!("load mission: {e}")))?;
        let spec = mission.spec.steps.iter().find(|s| s.id == input.step_id).cloned().ok_or_else(|| permanent("unknown step"))?;
        let mut j = load_step(&self.state, &input.mission_id, &input.step_id).map_err(|e| permanent(format!("load step: {e}")))?;

        if j.state == StepState::Accepted { return Ok(StepReceipt::from(&j)); }
        if j.state == StepState::Dispatched {
            match reconcile_dispatched_step(&mission.spec.automata_bin, &j).await {
                Ok(Some(insp)) => {
                    apply_delegate_json(&mut j, &insp);
                    j.delegate_exit_code = Some(0); j.state = StepState::AgentCompleted; j.error = None;
                }
                Ok(None) => {
                    j.state = StepState::Blocked;
                    j.error = Some("uncertain dispatch after crash; inspect run and resume with --retry-step".into());
                    save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
                    return Ok(StepReceipt::from(&j));
                }
                Err(err) => {
                    j.state = StepState::Blocked;
                    j.error = Some(format!("reconciliation failed; refusing duplicate dispatch: {err}"));
                    save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
                    return Ok(StepReceipt::from(&j));
                }
            }
            save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
        }
        if matches!(j.state, StepState::Blocked | StepState::Failed) { return Ok(StepReceipt::from(&j)); }
        if j.state == StepState::Verifying {
            j.state = StepState::AgentCompleted;
            save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
        }
        if j.state == StepState::Pending {
            let scope = format!("durable-{}-{}-a{}", input.mission_id, input.step_id, j.attempt);
            let run_id = random_token_hex().map(|id| format!("dispatch-{id}")).map_err(|_| permanent("CSPRNG failure"))?;
            j.automata_run_id = Some(run_id.clone()); j.scope = Some(scope.clone()); j.state = StepState::Dispatched; j.error = None;
            save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
            let cmd = build_delegate_command(&mission.spec.automata_bin, &spec, &scope, &run_id);
            let (code, stdout, _) = run_command_with_heartbeat(&ctx, cmd, Duration::from_secs(spec.timeout_seconds.saturating_add(120))).await?;
            j.delegate_exit_code = code;
            let parsed = serde_json::from_str::<serde_json::Value>(&stdout).ok();
            if let Some(v) = &parsed {
                let r = v.get("receipt").unwrap_or(v);
                if same_attempt(&j, v) && r["ok"] == false && r["verdict"] != "ok" {
                    apply_delegate_json(&mut j, v); j.state = StepState::Failed; j.error = Some(format!("delegate failed for {run_id}"));
                    save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
                    return Ok(StepReceipt::from(&j));
                }
            }
            let evidence = match parsed {
                Some(v) if code == Some(0) && matches_attempt(&j, &v) => Some(v),
                _ => reconcile_dispatched_step(&mission.spec.automata_bin, &j).await.unwrap_or_default(),
            };
            if let Some(rec) = evidence {
                apply_delegate_json(&mut j, &rec); j.state = StepState::AgentCompleted; j.error = None;
            } else {
                j.state = StepState::Blocked;
                j.error = Some(format!("no matching successful receipt for {run_id} (exit {code:?}). Inspect before explicit retry"));
            }
            save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
            if j.state != StepState::AgentCompleted { return Ok(StepReceipt::from(&j)); }
        }
        if j.state == StepState::AgentCompleted {
            if spec.verify_argv.is_empty() {
                j.verify_passed = None; j.state = StepState::Accepted; j.error = None;
            } else {
                j.state = StepState::Verifying;
                save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
                let mut vcmd = Command::new(&spec.verify_argv[0]);
                vcmd.args(&spec.verify_argv[1..])
                    .current_dir(spec.workdir.as_deref().map(Path::new).unwrap_or(&self.state));
                for (k, _) in std::env::vars_os() {
                    if k.to_string_lossy().starts_with("AUTOMATA_") {
                        vcmd.env_remove(&k);
                    }
                }
                let verify_timeout = Duration::from_secs(spec.timeout_seconds.max(900));
                let (vcode, vout, verr) = run_command_with_heartbeat(&ctx, vcmd, verify_timeout).await?;
                j.verify_exit_code = vcode;
                j.verify_output = Some(bounded_head_tail(&if verr.trim().is_empty() { vout } else { format!("{vout}\n{verr}") }, MAX_SUMMARY_CHARS));
                if vcode == Some(0) {
                    if let Some(wd) = &spec.workdir {
                        match capture_jj_verified_commit(Path::new(wd)).await {
                            Ok((cid, Some(true))) => {
                                j.verify_passed = Some(false); j.verified_commit_id = cid; j.verified_conflicts = Some(true);
                                j.state = StepState::Failed; j.error = Some("verified worktree contains unresolved jj conflicts".into());
                            }
                            Ok((cid, hc)) => {
                                j.verify_passed = Some(true); j.verified_commit_id = cid; j.verified_conflicts = hc;
                                j.state = StepState::Accepted; j.error = None;
                            }
                            Err(e) => {
                                j.verify_passed = Some(false); j.state = StepState::Failed;
                                j.error = Some(bounded_text(&format!("bind verified jj commit: {e}"), MAX_SUMMARY_CHARS));
                            }
                        }
                    } else {
                        j.verify_passed = Some(true); j.state = StepState::Accepted; j.error = None;
                    }
                } else {
                    j.verify_passed = Some(false); j.state = StepState::Failed; j.error = Some(format!("verifier exited with {vcode:?}"));
                }
            }
            save_step(&self.state, &j).map_err(|e| permanent(e.to_string()))?;
        }
        Ok(StepReceipt::from(&j))
    }
}

#[activities]
impl AutomataActivities {
    #[activity(name = "automata_run_step_v1")]
    pub async fn run_step(self: Arc<Self>, ctx: ActivityContext, input: StepInput) -> Result<StepReceipt, ActivityError> {
        self.execute_step(ctx, input).await
    }
}

fn build_waves(steps: &[WorkflowStepRef]) -> Vec<Vec<WorkflowStepRef>> {
    // Backwards compatibility: specs without `depends` preserve exact sequential replay.
    if steps.iter().all(|s| s.depends.is_empty()) {
        return steps.iter().cloned().map(|s| vec![s]).collect();
    }
    let by_id: BTreeMap<&str, &WorkflowStepRef> = steps.iter().map(|s| (s.id.as_str(), s)).collect();
    let mut done = BTreeSet::new();
    let mut remaining: Vec<&WorkflowStepRef> = steps.iter().collect();
    let mut waves = Vec::new();
    while !remaining.is_empty() {
        let (ready, later): (Vec<_>, Vec<_>) = remaining
            .into_iter()
            .partition(|s| s.depends.iter().all(|d| !by_id.contains_key(d.as_str()) || done.contains(d.as_str())));
        if ready.is_empty() {
            waves.push(later.into_iter().cloned().collect());
            break;
        }
        for s in &ready { done.insert(s.id.as_str()); }
        waves.push(ready.into_iter().cloned().collect());
        remaining = later;
    }
    waves
}

fn activity_timeout_secs(timeout_secs: u64) -> u64 {
    let verify_budget = timeout_secs.max(900);
    timeout_secs
        .saturating_add(120)
        .saturating_add(verify_budget)
        .saturating_add(60)
}

fn activity_opts(timeout_secs: u64) -> ActivityOptions {
    ActivityOptions::with_start_to_close_timeout(Duration::from_secs(activity_timeout_secs(timeout_secs)))
        .heartbeat_timeout(Duration::from_secs(30))
        .cancellation_type(ActivityCancellationType::TryCancel)
        .retry_policy(RetryPolicy::builder().initial_interval(Duration::from_secs(1)).maximum_interval(Duration::from_secs(10)).maximum_attempts(2).build())
        .build()
}

#[workflow]
#[derive(Default)]
pub struct AutomataMissionWorkflow {
    mission_id: String, current_step: Option<String>,
    blocked_step: Option<String>, completed_steps: Vec<String>, resume_count: u64,
}

#[workflow_methods]
impl AutomataMissionWorkflow {
    #[run(name = "AutomataMissionV1")]
    pub async fn run(ctx: &mut WorkflowContext<Self>, input: AutomataMissionInput) -> WorkflowResult<MissionReceipt> {
        ctx.state_mut(|s| s.mission_id = input.mission_id.clone());
        let mut results = Vec::with_capacity(input.steps.len());

        for wave in build_waves(&input.steps) {
            let mut pending = wave;
            loop {
                let prev_resume = ctx.state(|s| s.resume_count);
                ctx.state_mut(|s| { s.current_step = pending.first().map(|x| x.id.clone()); s.blocked_step = None; });
                let receipts: Vec<StepReceipt> = if pending.len() == 1 {
                    let st = &pending[0];
                    let r = ctx.execute_activity(AutomataActivities::run_step, StepInput { instance_id: input.instance_id.clone(), mission_id: input.mission_id.clone(), step_id: st.id.clone() }, activity_opts(st.timeout_seconds))
                        .await.map_err(|e| ApplicationFailure::new(bounded_text(&e.to_string(), MAX_SUMMARY_CHARS)))?;
                    vec![r]
                } else {
                    let futs = pending.iter().map(|st| ctx.execute_activity(AutomataActivities::run_step, StepInput { instance_id: input.instance_id.clone(), mission_id: input.mission_id.clone(), step_id: st.id.clone() }, activity_opts(st.timeout_seconds)));
                    let outs = join_all(futs).await;
                    let mut rs = Vec::with_capacity(outs.len());
                    for o in outs { rs.push(o.map_err(|e| ApplicationFailure::new(bounded_text(&e.to_string(), MAX_SUMMARY_CHARS)))?); }
                    rs
                };
                let mut next_pending = Vec::new();
                let mut failed_status: Option<&str> = None;
                for (st, r) in pending.into_iter().zip(receipts) {
                    if r.state == StepState::Accepted {
                        ctx.state_mut(|s| { s.completed_steps.push(st.id.clone()); s.blocked_step = None; });
                        results.push(r);
                    } else if input.wait_on_block {
                        ctx.state_mut(|s| s.blocked_step = Some(st.id.clone()));
                        next_pending.push(st);
                    } else {
                        failed_status.get_or_insert(if r.state == StepState::Blocked { "blocked" } else { "failed" });
                        results.push(r);
                    }
                }
                if let Some(status) = failed_status {
                    ctx.state_mut(|s| s.current_step = None);
                    return Ok(MissionReceipt { mission_id: input.mission_id, status: status.into(), steps: results });
                }
                if next_pending.is_empty() { break; }
                let _ = ctx.wait_condition(|s| s.resume_count != prev_resume).await;
                pending = next_pending;
            }
        }
        ctx.state_mut(|s| { s.current_step = None; s.blocked_step = None; });
        Ok(MissionReceipt { mission_id: input.mission_id, status: "accepted".into(), steps: results })
    }

    #[signal]
    pub fn resume(&mut self, _ctx: &mut SyncWorkflowContext<Self>) { self.resume_count += 1; }

    #[query]
    pub fn progress(&self, _ctx: &WorkflowContextView) -> MissionProgress {
        MissionProgress { mission_id: self.mission_id.clone(), current_step: self.current_step.clone(), blocked_step: self.blocked_step.clone(), completed_steps: self.completed_steps.clone() }
    }
}

pub async fn replay_history(bytes: &[u8]) -> Result<(), Error> {
    let replayer = WorkflowReplayer::new(WorkflowReplayerOptions::new().register_workflow::<AutomataMissionWorkflow>()?.build())?;
    replayer.replay_workflow(temporalio_client::WorkflowHistory::from_json(bytes)?).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn activity_opts_exceeds_delegate_plus_verify_timeout() {
        for t in [1u64, 30, 300, 900, 3600] {
            let total = activity_timeout_secs(t);
            let min_needed = t.saturating_add(120).saturating_add(t.max(900));
            assert!(total > min_needed, "timeout_secs={t} too small: {total}");
            let _ = activity_opts(t);
        }
    }
}
