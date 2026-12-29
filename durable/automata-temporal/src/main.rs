//! CLI entry point for automata-temporal (Pelagos embedded tokeira-sqlite durable runner).
use automata_temporal::{
    DEFAULT_ADDRESS, cmd_history, cmd_inspect, cmd_replay, cmd_resume, cmd_run, cmd_serve,
    cmd_status, cmd_submit, cmd_verify, cmd_wait, emit, initialize,
};
use std::path::Path;

const HELP: &str = "\
automata-temporal --state DIR init [--address https://127.0.0.1:17333]
automata-temporal --state DIR serve [--no-worker]
automata-temporal --state DIR run MISSION.json
automata-temporal --state DIR submit MISSION.json
automata-temporal --state DIR status|wait|history|inspect MISSION_ID
automata-temporal --state DIR resume MISSION_ID [--retry-step STEP_ID]
automata-temporal --state DIR verify
automata-temporal replay HISTORY.json";

async fn dispatch() -> Result<i32, automata_temporal::journal::Error> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() || args == ["--help"] || args == ["help"] {
        println!("{HELP}");
        return Ok(0);
    }
    if args[0] == "replay" {
        if args.len() != 2 {
            return Err(HELP.into());
        }
        return cmd_replay(Path::new(&args[1])).await;
    }
    if args.len() < 3 || args[0] != "--state" {
        return Err(HELP.into());
    }
    let state = Path::new(&args[1]);
    let cmd = args[2].as_str();
    let rest = &args[3..];
    match cmd {
        "init" => {
            let addr = match rest {
                [] => DEFAULT_ADDRESS,
                [flag, val] if flag == "--address" => val.as_str(),
                _ => return Err(HELP.into()),
            };
            let profile = initialize(state, addr)?;
            emit(&serde_json::json!({
                "initialized": true,
                "instance_id": profile.instance_id,
                "task_queue": profile.task_queue,
                "address": profile.address,
            }))?;
            Ok(0)
        }
        "serve" => {
            let no_worker = rest == ["--no-worker"];
            if !rest.is_empty() && !no_worker {
                return Err(HELP.into());
            }
            cmd_serve(state, no_worker).await
        }
        "run" => {
            if rest.len() != 1 {
                return Err(HELP.into());
            }
            cmd_run(state, Path::new(&rest[0])).await
        }
        "submit" => {
            if rest.len() != 1 {
                return Err(HELP.into());
            }
            cmd_submit(state, Path::new(&rest[0])).await
        }
        "status" => {
            if rest.len() != 1 {
                return Err(HELP.into());
            }
            cmd_status(state, &rest[0]).await
        }
        "wait" => {
            if rest.len() != 1 {
                return Err(HELP.into());
            }
            cmd_wait(state, &rest[0]).await
        }
        "history" => {
            if rest.len() != 1 {
                return Err(HELP.into());
            }
            cmd_history(state, &rest[0]).await
        }
        "inspect" => {
            if rest.len() != 1 {
                return Err(HELP.into());
            }
            cmd_inspect(state, &rest[0])
        }
        "resume" => match rest {
            [mission_id] => cmd_resume(state, mission_id, None).await,
            [mission_id, flag, step_id] if flag == "--retry-step" => {
                cmd_resume(state, mission_id, Some(step_id.as_str())).await
            }
            _ => Err(HELP.into()),
        },
        "verify" => {
            if !rest.is_empty() {
                return Err(HELP.into());
            }
            cmd_verify(state)
        }
        _ => Err(HELP.into()),
    }
}

#[tokio::main(worker_threads = 2)]
async fn main() {
    let _ = rustls::crypto::ring::default_provider().install_default();
    let code = match dispatch().await {
        Ok(code) => code,
        Err(error) => {
            eprintln!("{}", serde_json::json!({"error": error.to_string()}));
            2
        }
    };
    std::process::exit(code);
}
