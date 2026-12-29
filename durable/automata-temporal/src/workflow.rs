//! Replayable Temporal workflow and idempotent hermetic Automata step activities.
use crate::journal::{
    Error, MAX_SUMMARY_CHARS, StepJournal, StepSpec, StepState, bounded_text, load_mission,
    load_step, save_step,
};
use serde::{Deserialize, Serialize};
use std::{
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
pub struct StepInput {
    pub instance_id: String,
    pub mission_id: String,
    pub step_id: String,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct StepReceipt {
    pub step_id: String,
    pub agent: String,
    pub state: StepState,
    pub attempt: u32,
    pub automata_run_id: Option<String>,
    pub backend: Option<String>,
    pub agent_digest: Option<String>,
    pub verify_passed: Option<bool>,
    pub error: Option<String>,
}

impl From<&StepJournal> for StepReceipt {
    fn from(j: &StepJournal) -> Self {
        Self {
            step_id: j.step_id.clone(),
            agent: j.agent.clone(),
            state: j.state.clone(),
            attempt: j.attempt,
            automata_run_id: j.automata_run_id.clone(),
            backend: j.backend.clone(),
            agent_digest: j.agent_digest.clone(),
            verify_passed: j.verify_passed,
            error: j.error.clone().map(|s| bounded_text(&s, MAX_SUMMARY_CHARS)),
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionProgress {
    pub mission_id: String,
    pub current_step: Option<String>,
    pub blocked_step: Option<String>,
    pub completed_steps: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MissionReceipt {
    pub mission_id: String,
    pub status: String,
    pub steps: Vec<StepReceipt>,
}

fn permanent(msg: impl Into<String>) -> ActivityError {
    ActivityError::application(ApplicationFailure::non_retryable(bounded_text(
        &msg.into(),
        MAX_SUMMARY_CHARS,
    )))
}

async fn run_command_with_heartbeat(
    ctx: &ActivityContext,
    mut cmd: Command,
    timeout: Duration,
) -> Result<(Option<i32>, String, String), ActivityError> {
    cmd.stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .stdin(Stdio::null())
        .kill_on_drop(true);
    let mut child = cmd
        .spawn()
        .map_err(|e| permanent(format!("failed to spawn command: {e}")))?;
    let mut stdout_pipe = child.stdout.take().ok_or_else(|| permanent("no stdout"))?;
    let mut stderr_pipe = child.stderr.take().ok_or_else(|| permanent("no stderr"))?;

    let read_out = tokio::spawn(async move {
        use tokio::io::AsyncReadExt;
        let mut buf = Vec::new();
        let _ = stdout_pipe.read_to_end(&mut buf).await;
        String::from_utf8_lossy(&buf).into_owned()
    });
    let read_err = tokio::spawn(async move {
        use tokio::io::AsyncReadExt;
        let mut buf = Vec::new();
        let _ = stderr_pipe.read_to_end(&mut buf).await;
        String::from_utf8_lossy(&buf).into_owned()
    });

    let deadline = tokio::time::sleep(timeout);
    tokio::pin!(deadline);
    let mut heartbeat = tokio::time::interval(Duration::from_secs(2));
    let status = loop {
        tokio::select! {
            res = child.wait() => {
                break res.map_err(|e| permanent(format!("wait failed: {e}")))?;
            }
            _ = heartbeat.tick() => {
                let _ = ctx.record_heartbeat(()).await;
                if ctx.is_cancelled() {
                    let _ = child.kill().await;
                    let _ = child.wait().await;
                    return Err(ActivityError::cancelled());
                }
            }
            _ = &mut deadline => {
                let _ = child.kill().await;
                let _ = child.wait().await;
                return Ok((None, String::new(), "command timed out".to_string()));
            }
        }
    };
    let stdout = read_out.await.unwrap_or_default();
    let stderr = read_err.await.unwrap_or_default();
    Ok((status.code(), stdout, stderr))
}

async fn run_json_cmd(mut cmd: Command, timeout: Duration) -> Result<serde_json::Value, String> {
    cmd.stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .stdin(Stdio::null())
        .kill_on_drop(true);
    let out = tokio::time::timeout(timeout, cmd.output())
        .await
        .map_err(|_| "reconciliation command timed out".to_string())?
        .map_err(|e| format!("failed to run reconciliation command: {e}"))?;
    if !out.status.success() {
        return Err(format!(
            "reconciliation command exited {:?}: {}",
            out.status.code(),
            bounded_text(&String::from_utf8_lossy(&out.stderr), 512)
        ));
    }
    serde_json::from_slice(&out.stdout).map_err(|e| format!("invalid JSON output: {e}"))
}

// This is activity-side only. Generate once and persist before starting the child.
fn new_run_id() -> Result<String, ActivityError> {
    crate::journal::random_token_hex()
        .map(|id| format!("dispatch-{id}"))
        .map_err(|_| permanent("cannot generate dispatch id"))
}

fn same_attempt(journal: &StepJournal, value: &serde_json::Value) -> bool {
    let (Some(id), Some(scope)) = (&journal.automata_run_id, &journal.scope) else {
        return false;
    };
    let receipt = value.get("receipt").unwrap_or(value);
    receipt["schema"] == "automata.delegation/v1"
        && receipt["run_id"] == id.as_str()
        && receipt["scope"] == scope.as_str()
        && receipt["worker"] == journal.agent.as_str()
}

fn matches_attempt(journal: &StepJournal, value: &serde_json::Value) -> bool {
    let receipt = value.get("receipt").unwrap_or(value);
    same_attempt(journal, value)
        && receipt["verdict"] == "ok"
        && receipt["ok"] == true
        && receipt["exit_code"] == 0
        && receipt["timed_out"] == false
}

async fn reconcile_dispatched_step(
    automata_bin: &str,
    journal: &StepJournal,
) -> Result<Option<serde_json::Value>, String> {
    // A legacy journal has no attempt identity. No list or scope match is sufficient.
    let Some(run_id) = &journal.automata_run_id else {
        return Ok(None);
    };
    let mut inspect_cmd = Command::new(automata_bin);
    inspect_cmd.args(["inspect", run_id, "--json"]);
    let inspected = run_json_cmd(inspect_cmd, Duration::from_secs(30)).await?;
    Ok(matches_attempt(journal, &inspected).then_some(inspected))
}

fn apply_delegate_json(journal: &mut StepJournal, value: &serde_json::Value) {
    let receipt = value.get("receipt").unwrap_or(value);
    if let Some(b) = receipt.get("backend").and_then(|v| v.as_str()) {
        journal.backend = Some(b.to_string());
    }
    if let Some(d) = receipt.get("agent_digest").and_then(|v| v.as_str()) {
        journal.agent_digest = Some(d.to_string());
    }
    if let Some(v) = receipt.get("verdict").and_then(|v| v.as_str()) {
        journal.delegate_verdict = Some(v.to_string());
    }
    if let Some(s) = receipt
        .get("sanitized_summary")
        .or_else(|| receipt.get("last_message"))
        .or_else(|| receipt.get("summary"))
        .and_then(|v| v.as_str())
    {
        journal.delegate_summary = Some(bounded_text(s, MAX_SUMMARY_CHARS));
    }
}

fn build_delegate_command(automata_bin: &str, step: &StepSpec, scope: &str, run_id: &str) -> Command {
    let mut cmd = Command::new(automata_bin);
    cmd.args(["delegate", "--agent", &step.agent, "--scope", scope, "--run-id", run_id]);
    if let Some(wd) = &step.workdir {
        cmd.args(["--workdir", wd]);
    }
    if let Some(sb) = &step.sandbox {
        cmd.args(["--sandbox", sb]);
    }
    if let Some(m) = &step.model {
        cmd.args(["--model", m]);
    }
    if let Some(e) = &step.effort {
        cmd.args(["--effort", e]);
    }
    for g in &step.grants {
        cmd.args(["--grant", g]);
    }
    cmd.args(["--timeout", &step.timeout_seconds.to_string(), "--json", "--", &step.prompt]);
    cmd
}

pub struct AutomataActivities {
    state: PathBuf,
    instance_id: String,
    step_lock: Arc<tokio::sync::Mutex<()>>,
}

impl AutomataActivities {
    pub fn new(state: &Path, instance_id: String) -> Self {
        Self {
            state: state.to_path_buf(),
            instance_id,
            step_lock: Arc::new(tokio::sync::Mutex::new(())),
        }
    }

    async fn execute_step(
        &self,
        ctx: ActivityContext,
        input: StepInput,
    ) -> Result<StepReceipt, ActivityError> {
        if input.instance_id != self.instance_id {
            return Err(permanent("workflow belongs to another state store"));
        }
        let _guard = self.step_lock.lock().await;
        let mission = load_mission(&self.state, &input.mission_id)
            .map_err(|e| permanent(format!("load mission failed: {e}")))?;
        let step_spec = mission
            .spec
            .steps
            .iter()
            .find(|s| s.id == input.step_id)
            .cloned()
            .ok_or_else(|| permanent(format!("unknown step {}", input.step_id)))?;
        let mut journal = load_step(&self.state, &input.mission_id, &input.step_id)
            .map_err(|e| permanent(format!("load step journal failed: {e}")))?;

        // 1. Already accepted: never re-run agent or verifier.
        if journal.state == StepState::Accepted {
            return Ok(StepReceipt::from(&journal));
        }

        // 2. Previously dispatched (e.g., crash / SIGKILL mid-attempt): reconcile, never duplicate.
        if journal.state == StepState::Dispatched {
            match reconcile_dispatched_step(&mission.spec.automata_bin, &journal).await {
                Ok(Some(inspected)) => {
                    apply_delegate_json(&mut journal, &inspected);
                    journal.delegate_exit_code = Some(0);
                    journal.state = StepState::AgentCompleted;
                    journal.error = None;
                    save_step(&self.state, &journal)
                        .map_err(|e| permanent(format!("save reconciled step failed: {e}")))?;
                }
                Ok(None) => {
                    journal.state = StepState::Blocked;
                    journal.error = Some(
                        "uncertain dispatch after crash; inspect run and resume with --retry-step"
                            .to_string(),
                    );
                    save_step(&self.state, &journal)
                        .map_err(|e| permanent(format!("save blocked step failed: {e}")))?;
                    return Ok(StepReceipt::from(&journal));
                }
                Err(err) => {
                    journal.state = StepState::Blocked;
                    journal.error = Some(format!(
                        "reconciliation failed; refusing duplicate dispatch: {err}"
                    ));
                    save_step(&self.state, &journal)
                        .map_err(|e| permanent(format!("save blocked step failed: {e}")))?;
                    return Ok(StepReceipt::from(&journal));
                }
            }
        }

        // 3. Previously blocked or failed without explicit retry authorization: stay stopped.
        if matches!(journal.state, StepState::Blocked | StepState::Failed) {
            return Ok(StepReceipt::from(&journal));
        }

        // 4. Crash during verification: re-verify safely without re-launching the agent.
        if journal.state == StepState::Verifying {
            journal.state = StepState::AgentCompleted;
            save_step(&self.state, &journal)
                .map_err(|e| permanent(format!("reset verifying step failed: {e}")))?;
        }

        // 5. Pending -> persist Dispatched intent before spawning side effect!
        if journal.state == StepState::Pending {
            let scope = format!(
                "durable-{}-{}-a{}",
                input.mission_id, input.step_id, journal.attempt
            );
            let run_id = new_run_id()?;
            journal.automata_run_id = Some(run_id.clone());
            journal.scope = Some(scope.clone());
            journal.state = StepState::Dispatched;
            journal.error = None;
            save_step(&self.state, &journal)
                .map_err(|e| permanent(format!("persist dispatch intent failed: {e}")))?;

            let cmd = build_delegate_command(&mission.spec.automata_bin, &step_spec, &scope, &run_id);
            let timeout = Duration::from_secs(step_spec.timeout_seconds.saturating_add(120));
            let (code, stdout, _stderr) = run_command_with_heartbeat(&ctx, cmd, timeout).await?;
            journal.delegate_exit_code = code;

            let parsed = serde_json::from_str::<serde_json::Value>(&stdout).ok();
            if let Some(value) = &parsed {
                let r = value.get("receipt").unwrap_or(value);
                if same_attempt(&journal, value) && r["ok"] == false && r["verdict"] != "ok" {
                    apply_delegate_json(&mut journal, value);
                    journal.state = StepState::Failed;
                    journal.error = Some(format!("delegate failed for {run_id}"));
                    save_step(&self.state, &journal)
                        .map_err(|e| permanent(format!("save failure outcome: {e}")))?;
                    return Ok(StepReceipt::from(&journal));
                }
            }
            let evidence = match parsed {
                Some(value) if code == Some(0) && matches_attempt(&journal, &value) => Some(value),
                _ => reconcile_dispatched_step(&mission.spec.automata_bin, &journal)
                    .await
                    .unwrap_or_default(),
            };
            if let Some(receipt) = evidence {
                apply_delegate_json(&mut journal, &receipt);
                journal.state = StepState::AgentCompleted;
                journal.error = None;
            } else {
                journal.state = StepState::Blocked;
                journal.error = Some(format!(
                    "no matching successful receipt for {run_id} (exit {code:?}). Inspect before explicit retry"
                ));
            }
            save_step(&self.state, &journal)
                .map_err(|e| permanent(format!("save delegate result failed: {e}")))?;
            if journal.state != StepState::AgentCompleted {
                return Ok(StepReceipt::from(&journal));
            }
        }

        // 6. AgentCompleted -> run independent verifier if configured.
        if journal.state == StepState::AgentCompleted {
            if step_spec.verify_argv.is_empty() {
                journal.verify_passed = None;
                journal.state = StepState::Accepted;
                journal.error = None;
                save_step(&self.state, &journal)
                    .map_err(|e| permanent(format!("save accepted step failed: {e}")))?;
            } else {
                journal.state = StepState::Verifying;
                save_step(&self.state, &journal)
                    .map_err(|e| permanent(format!("save verifying state failed: {e}")))?;
                let mut vcmd = Command::new(&step_spec.verify_argv[0]);
                vcmd.args(&step_spec.verify_argv[1..]);
                if let Some(wd) = &step_spec.workdir {
                    vcmd.current_dir(wd);
                } else {
                    vcmd.current_dir(&self.state);
                }
                let (vcode, vout, verr) =
                    run_command_with_heartbeat(&ctx, vcmd, Duration::from_secs(600)).await?;
                journal.verify_exit_code = vcode;
                let combined = if verr.trim().is_empty() {
                    vout
                } else {
                    format!("{vout}\n{verr}")
                };
                journal.verify_output = Some(bounded_text(&combined, MAX_SUMMARY_CHARS));
                if vcode == Some(0) {
                    journal.verify_passed = Some(true);
                    journal.state = StepState::Accepted;
                    journal.error = None;
                } else {
                    journal.verify_passed = Some(false);
                    journal.state = StepState::Failed;
                    journal.error = Some(format!("verifier exited with {vcode:?}"));
                }
                save_step(&self.state, &journal)
                    .map_err(|e| permanent(format!("save verify result failed: {e}")))?;
            }
        }

        Ok(StepReceipt::from(&journal))
    }
}

#[activities]
impl AutomataActivities {
    #[activity(name = "automata_run_step_v1")]
    pub async fn run_step(
        self: Arc<Self>,
        ctx: ActivityContext,
        input: StepInput,
    ) -> Result<StepReceipt, ActivityError> {
        self.execute_step(ctx, input).await
    }
}

#[workflow]
#[derive(Default)]
pub struct AutomataMissionWorkflow {
    mission_id: String,
    current_step: Option<String>,
    blocked_step: Option<String>,
    completed_steps: Vec<String>,
    resume_count: u64,
}

#[workflow_methods]
impl AutomataMissionWorkflow {
    #[run(name = "AutomataMissionV1")]
    pub async fn run(
        ctx: &mut WorkflowContext<Self>,
        input: AutomataMissionInput,
    ) -> WorkflowResult<MissionReceipt> {
        ctx.state_mut(|s| s.mission_id = input.mission_id.clone());
        let mut results = Vec::with_capacity(input.steps.len());

        for step in &input.steps {
            ctx.state_mut(|s| {
                s.current_step = Some(step.id.clone());
                s.blocked_step = None;
            });
            loop {
                let prev_resume = ctx.state(|s| s.resume_count);
                let opts = ActivityOptions::with_start_to_close_timeout(Duration::from_secs(
                    step.timeout_seconds.saturating_add(780),
                ))
                .heartbeat_timeout(Duration::from_secs(30))
                .cancellation_type(ActivityCancellationType::TryCancel)
                .retry_policy(
                    RetryPolicy::builder()
                        .initial_interval(Duration::from_secs(1))
                        .maximum_interval(Duration::from_secs(10))
                        .maximum_attempts(2)
                        .build(),
                )
                .build();

                let receipt = ctx
                    .execute_activity(
                        AutomataActivities::run_step,
                        StepInput {
                            instance_id: input.instance_id.clone(),
                            mission_id: input.mission_id.clone(),
                            step_id: step.id.clone(),
                        },
                        opts,
                    )
                    .await
                    .map_err(|e| ApplicationFailure::new(bounded_text(&e.to_string(), MAX_SUMMARY_CHARS)))?;

                if receipt.state == StepState::Accepted {
                    ctx.state_mut(|s| {
                        s.completed_steps.push(step.id.clone());
                        s.blocked_step = None;
                    });
                    results.push(receipt);
                    break;
                }

                if input.wait_on_block {
                    ctx.state_mut(|s| s.blocked_step = Some(step.id.clone()));
                    let _ = ctx.wait_condition(|s| s.resume_count != prev_resume).await;
                    continue;
                }

                let status = match receipt.state {
                    StepState::Blocked => "blocked",
                    _ => "failed",
                };
                results.push(receipt);
                ctx.state_mut(|s| s.current_step = None);
                return Ok(MissionReceipt {
                    mission_id: input.mission_id,
                    status: status.to_string(),
                    steps: results,
                });
            }
        }

        ctx.state_mut(|s| {
            s.current_step = None;
            s.blocked_step = None;
        });
        Ok(MissionReceipt {
            mission_id: input.mission_id,
            status: "accepted".to_string(),
            steps: results,
        })
    }

    #[signal]
    pub fn resume(&mut self, _ctx: &mut SyncWorkflowContext<Self>) {
        self.resume_count += 1;
    }

    #[query]
    pub fn progress(&self, _ctx: &WorkflowContextView) -> MissionProgress {
        MissionProgress {
            mission_id: self.mission_id.clone(),
            current_step: self.current_step.clone(),
            blocked_step: self.blocked_step.clone(),
            completed_steps: self.completed_steps.clone(),
        }
    }
}

pub async fn replay_history(bytes: &[u8]) -> Result<(), Error> {
    let replayer = WorkflowReplayer::new(
        WorkflowReplayerOptions::new()
            .register_workflow::<AutomataMissionWorkflow>()?
            .build(),
    )?;
    let history = temporalio_client::WorkflowHistory::from_json(bytes)?;
    replayer.replay_workflow(history).await?;
    Ok(())
}
