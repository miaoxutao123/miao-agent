use super::*;

fn python() -> Command {
    let mut cmd = Command::new(if cfg!(windows) { "python" } else { "python3" });
    cmd.args(["-I", "-S"]);
    cmd
}

fn wait_for(jobs: &Jobs, id: &str, until: impl Fn(&Value) -> bool) -> Value {
    let deadline = Instant::now() + Duration::from_secs(6);
    loop {
        let snapshot = jobs
            .run("query", "bg_status", json!({"job_id":id}), python())
            .unwrap();
        if until(&snapshot) {
            return snapshot;
        }
        assert!(Instant::now() < deadline, "job still pending: {snapshot}");
        thread::sleep(Duration::from_millis(20));
    }
}

fn config(logs: &Path, program: &str, timeout: u64) -> Value {
    json!({"jobs_dir":logs,"profiles":{"sample":{
        "command":"{python}", "args":["-I","-u","-c",program], "timeout_ms":timeout
    }}})
}

#[test]
fn polling_during_exit_preserves_the_terminal_receipt() {
    let dir = tempfile::tempdir().unwrap();
    let jobs = Jobs::default();
    let root = tempfile::tempdir().unwrap();
    jobs.initialize(config(dir.path(), "print('ok')", 5000), root.path())
        .unwrap();
    for n in 0..5 {
        let id = format!("busy{n}");
        jobs.run(&id, "bg_start", json!({"profile":"sample"}), python())
            .unwrap();
        let deadline = Instant::now() + Duration::from_secs(6);
        loop {
            let receipt = jobs
                .run("poll", "bg_status", json!({"job_id":id}), python())
                .unwrap();
            if receipt["state"] != "running" {
                assert_eq!(receipt["state"], "succeeded");
                assert_eq!(receipt["exit_code"], 0);
                break;
            }
            assert!(Instant::now() < deadline);
            thread::yield_now();
        }
    }
}

#[test]
fn retains_only_the_output_tail() {
    let file = tempfile::NamedTempFile::new().unwrap();
    let mut input = vec![b'x'; TAIL_BYTES as usize * 3];
    input.extend_from_slice(b"done");
    fs::write(file.path(), &input).unwrap();
    let (text, len) = tail(file.path()).unwrap();
    assert_eq!(len as usize, input.len());
    assert_eq!(text.as_bytes(), &input[input.len() - TAIL_BYTES as usize..]);
}

#[test]
fn approved_profile_is_bound_to_one_job() {
    let jobs = Jobs::default();
    let start = |args| jobs.run("job1", "bg_start", args, python());
    assert_eq!(
        start(json!({"profile":"custom"})).unwrap_err(),
        "profile_denied"
    );
    assert_eq!(
        start(json!({"profile":"demo_long","args":["-c"]})).unwrap_err(),
        "bad_arguments"
    );
    let args = json!({"profile":"demo_long"});
    let first = start(args.clone()).unwrap();
    assert_eq!(first["state"], "running");
    assert_eq!(first["job_id"], "job1");
    assert_eq!(start(args).unwrap()["pid"], first["pid"]);
    assert_eq!(
        start(json!({"profile":"demo_count"})).unwrap_err(),
        "job_conflict"
    );
    let query = |name| jobs.run("op2", name, json!({"job_id":"job1"}), python());
    assert_eq!(query("bg_status").unwrap()["pid"], first["pid"]);
    let stopped = query("bg_kill").unwrap();
    assert_eq!(stopped["state"], "cancelled");
    assert_eq!(query("bg_kill").unwrap(), stopped);
    assert_eq!(query("bg_status").unwrap(), stopped);
}

#[test]
fn deadline_applies_without_status_calls() {
    let dir = tempfile::tempdir().unwrap();
    let root = tempfile::tempdir().unwrap();
    let jobs = Jobs::default();
    jobs.initialize(
        config(dir.path(), "import time; time.sleep(30)", 200),
        root.path(),
    )
    .unwrap();
    jobs.run("short", "bg_start", json!({"profile":"sample"}), python())
        .unwrap();
    let status_path = dir.path().join("short/status.json");
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        let receipt: Value = serde_json::from_slice(&fs::read(&status_path).unwrap()).unwrap();
        if receipt["state"] == "timed_out" {
            assert!(receipt["elapsed_ms"].as_u64().unwrap() >= 200);
            return;
        }
        assert!(
            Instant::now() < deadline,
            "missing terminal receipt: {receipt}"
        );
        thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn losing_the_runner_pipe_stops_a_job_even_without_cancel() {
    let mut child = python()
        .args(["-c", SCRIPT, "demo_long"])
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .spawn()
        .unwrap();
    drop(child.stdin.take());
    let until = Instant::now() + Duration::from_secs(4);
    loop {
        if let Some(status) = child.try_wait().unwrap() {
            assert_eq!(status.code(), Some(125));
            return;
        }
        if Instant::now() > until {
            child.kill().unwrap();
            child.wait().unwrap();
            panic!("worker survived loss of runner pipe");
        }
        thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn natural_exit_preserves_output_and_code() {
    let jobs = Jobs::default();
    jobs.run(
        "count",
        "bg_start",
        json!({"profile":"demo_count"}),
        python(),
    )
    .unwrap();
    let status = wait_for(&jobs, "count", |s| s["state"] != "running");
    assert_eq!(status["state"], "succeeded");
    assert_eq!(status["exit_code"], 0);
    assert!(status["stdout_tail"]
        .as_str()
        .unwrap()
        .trim()
        .ends_with("done"));
    assert_eq!(
        jobs.run("stop", "bg_kill", json!({"job_id":"count"}), python())
            .unwrap(),
        status
    );
}

#[test]
fn syntax_profile_parses_without_executing_source() {
    let root = tempfile::tempdir().unwrap();
    let run = |source| {
        fs::write(root.path().join("测试.py"), source).unwrap();
        let mut cmd = python();
        cmd.current_dir(root.path());
        let jobs = Jobs::default();
        jobs.run(
            "syntax",
            "bg_start",
            json!({"profile":"python_syntax"}),
            cmd,
        )
        .unwrap();
        wait_for(&jobs, "syntax", |s| s["state"] != "running")
    };
    let ok = run("raise RuntimeError()");
    assert_eq!(ok["state"], "succeeded");
    assert!(ok["stdout_tail"].as_str().unwrap().contains("checked 1"));
    let failed = run("def bad(");
    assert_eq!(failed["state"], "failed");
    assert_eq!(failed["exit_code"], 1);
    assert!(failed["stderr_tail"]
        .as_str()
        .unwrap()
        .contains("测试.py:1: SyntaxError"));
}

#[test]
fn durable_logs_reopen_without_a_second_process() {
    let dir = tempfile::tempdir().unwrap();
    let root = tempfile::tempdir().unwrap();
    let cfg = config(
        dir.path(),
        "import sys; print('x'*9000); print('end'); print('warning',file=sys.stderr)",
        5000,
    );
    let create = || {
        let j = Jobs::default();
        j.initialize(cfg.clone(), root.path()).unwrap();
        j
    };
    let job = create();
    let start = |j: &Jobs| {
        j.run("persist", "bg_start", json!({"profile":"sample"}), python())
            .unwrap()
    };
    start(&job);
    let result = wait_for(&job, "persist", |s| s["state"] != "running");
    assert_eq!(result["state"], "succeeded");
    assert!(result["stdout_tail"]
        .as_str()
        .unwrap()
        .trim()
        .ends_with("end"));
    assert_eq!(result["stdout_tail"].as_str().unwrap().len(), 4096);
    assert_eq!(result["stderr_tail"].as_str().unwrap().trim(), "warning");
    let data = fs::read(dir.path().join("persist/stdout.log")).unwrap();
    assert!(data.len() > 9000);
    assert_eq!(data.len() as u64, result["stdout_bytes"]);
    drop(job);
    let fresh = create();
    assert_eq!(
        fresh
            .run("query", "bg_status", json!({"job_id":"persist"}), python())
            .unwrap(),
        result
    );
    assert_eq!(start(&fresh), result);
    assert!(fresh.active.borrow().is_empty());
}

#[test]
fn stale_pid_is_never_reused_for_cancellation() {
    let dir = tempfile::tempdir().unwrap();
    let root = tempfile::tempdir().unwrap();
    let cfg = config(dir.path(), "raise RuntimeError", 5000);
    let jobs = Jobs::default();
    jobs.initialize(cfg, root.path()).unwrap();
    let log = dir.path().join("old");
    fs::create_dir(&log).unwrap();
    fs::write(log.join("stdout.log"), "previous message").unwrap();
    fs::write(log.join("stderr.log"), "").unwrap();
    save(
        &log,
        &json!({"job_id":"old","pid":std::process::id(),"state":"running","profile":"sample"}),
    )
    .unwrap();
    let status = jobs
        .run("query", "bg_kill", json!({"job_id":"old"}), python())
        .unwrap();
    assert_eq!(status["state"], "interrupted");
    assert_eq!(status["stdout_tail"], "previous message");
    assert!(jobs.active.borrow().is_empty());
}

#[test]
fn owner_configuration_and_job_path_are_fixed() {
    let dir = tempfile::tempdir().unwrap();
    let root = tempfile::tempdir().unwrap();
    let jobs = Jobs::default();
    let cfg = config(dir.path(), "print('ok')", 1000);
    for name in TESTS {
        assert_eq!(
            jobs.initialize(
                json!({"profiles":{(name.to_string()):{"command":"{python}","timeout_ms":1000}}}),
                root.path()
            ),
            Err("bad_job_config")
        );
    }
    assert_eq!(
        jobs.initialize(json!({"test_profiles":{"cargo":{"binding":{"command":"relative","timeout_ms":1000},"env":{}}}}),root.path()),
        Err("bad_job_config")
    );
    for p in [
        json!({"command":"relative","timeout_ms":1}),
        json!({"command":"{python}","timeout_ms":0}),
    ] {
        assert_eq!(
            jobs.initialize(json!({"profiles":{"custom":p}}), root.path()),
            Err("bad_job_config")
        );
    }
    jobs.initialize(cfg.clone(), root.path()).unwrap();
    assert_eq!(
        jobs.initialize(cfg, root.path()),
        Err("already_initialized")
    );
    for id in ["../sibling", "a/b", "..", "C:\\escape"] {
        assert_eq!(
            jobs.run(id, "bg_start", json!({"profile":"sample"}), python()),
            Err("bad_arguments")
        );
    }
}

#[test]
fn cancellation_terminates_grandchild_and_records_exit() {
    let dir = tempfile::tempdir().unwrap();
    let root = tempfile::tempdir().unwrap();
    let cfg = config(
        dir.path(),
        r#"
import shutil, subprocess, sys
code = "import os, time; print(os.getpid(), flush=True); time.sleep(30); print('late')"
# The isolated worker has no PATH, so Python can leave sys.executable empty on Unix.
subprocess.run([sys.executable or shutil.which('python3'), '-I', '-c', code])
"#,
        60000,
    );
    let jobs = Jobs::default();
    jobs.initialize(cfg.clone(), root.path()).unwrap();
    jobs.run("tree", "bg_start", json!({"profile":"sample"}), python())
        .unwrap();
    let live = wait_for(&jobs, "tree", |s| s["stdout_bytes"] != 0);
    let pid: u32 = live["stdout_tail"]
        .as_str()
        .unwrap()
        .trim()
        .parse()
        .unwrap();
    assert_ne!(live["pid"], pid);
    #[cfg(windows)]
    let handle = {
        use std::os::windows::io::{FromRawHandle, OwnedHandle};
        use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE};
        // SAFETY: acquire a fresh synchronization-only handle to the test grandchild.
        let raw = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, pid) };
        assert!(!raw.is_null());
        unsafe { OwnedHandle::from_raw_handle(raw) }
    };
    let status = jobs
        .run("stop", "bg_kill", json!({"job_id":"tree"}), python())
        .unwrap();
    assert_eq!(status["state"], "cancelled");
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::{
            Foundation::WAIT_OBJECT_0, System::Threading::WaitForSingleObject,
        };
        // SAFETY: handle remains owned by this test until after the wait.
        assert_eq!(
            unsafe { WaitForSingleObject(handle.as_raw_handle(), 2000) },
            WAIT_OBJECT_0
        );
    }
    drop(jobs);
    let reopened = Jobs::default();
    reopened.initialize(cfg, root.path()).unwrap();
    assert_eq!(
        reopened
            .run("q", "bg_status", json!({"job_id":"tree"}), python())
            .unwrap(),
        status
    );
}
