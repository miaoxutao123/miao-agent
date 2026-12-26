use super::*;
use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
};

fn workspace(root: &Path, settings: Value) -> Workspace {
    let ws = Workspace::new(root.to_owned(), std::env::current_exe().unwrap()).unwrap();
    ws.initialize(settings).unwrap();
    ws
}

fn hash(ws: &Workspace, path: &str) -> Value {
    ws.execute("read_file", json!({"path":path})).unwrap()["sha256"].clone()
}

#[test]
fn batch_preflight_and_guarded_rollback_across_restart() {
    let root = tempfile::tempdir().unwrap();
    let state = tempfile::tempdir().unwrap();
    let config = json!({"changes_dir":state.path()});
    let ws = workspace(root.path(), config.clone());
    let a = root.path().join("a.py");
    let b = root.path().join("b.py");
    let original = "A = 1\r\n# local edit\r\n";
    fs::write(&a, original).unwrap();
    let digest = hash(&ws, "a.py");
    let make = json!({"path":"b.py","expected_sha256":"new","old":"","new":"print(42)\n"});
    let update = json!({"path":"a.py","expected_sha256":digest,"old":"A = 1","new":"A = 2"});
    let batch = json!({"edits":[make,update]});
    let mut invalid = batch.clone();
    invalid["edits"][1]["expected_sha256"] = json!("stale");
    assert_eq!(ws.run("bad", "edit_files", invalid), Err("conflict"));
    assert!(!b.exists());
    assert_eq!(
        ws.run("duplicate", "edit_files", json!({"edits":[make,make]})),
        Err("duplicate_path")
    );
    assert_eq!(
        ws.run("empty", "edit_files", json!({"edits":[]})),
        Err("bad_arguments")
    );
    assert_eq!(
        ws.run("too-many", "edit_files", json!({"edits":vec![make;17]})),
        Err("bad_arguments")
    );
    assert!(!b.exists());
    let result = ws.run("batch", "edit_files", batch).unwrap();
    assert_eq!(result["change_id"], "batch");
    assert_eq!(result["files"][1]["before_sha256"], digest);
    assert_eq!(result["files"][1]["sha256"], hash(&ws, "a.py"));
    assert!(result["files"][0]["before_sha256"].is_null());
    assert!(state.path().join("batch/manifest.json").is_file());
    drop(ws);
    let ws = workspace(root.path(), config);
    let undo = || ws.execute("rollback_changes", json!({"change_id":"batch"}));
    fs::write(&a, "new user content").unwrap();
    assert_eq!(undo(), Err("conflict"));
    assert_eq!(fs::read_to_string(&a).unwrap(), "new user content");
    assert_eq!(fs::read_to_string(&b).unwrap(), "print(42)\n");
    fs::write(&a, original.replace("A = 1", "A = 2")).unwrap();
    let receipt = undo().unwrap();
    assert_eq!(receipt["rolled_back"], true);
    assert!(receipt["files"][0]["sha256"].is_null());
    assert_eq!(receipt["files"][1]["sha256"], digest);
    assert_eq!(fs::read_to_string(&a).unwrap(), original);
    assert!(!b.exists());
    assert_eq!(undo(), Err("already_rolled_back"));
}

#[test]
fn single_file_edits_have_separate_undo_records() {
    let (root, ws) = fixture();
    let written = ws
        .run(
            "first",
            "write_file",
            json!({"path":"file.txt","content":"one"}),
        )
        .unwrap();
    assert_eq!(written["change_id"], "first");
    let edited = ws
        .run(
            "second",
            "apply_patch",
            json!({"path":"file.txt","expected_sha256":written["sha256"],"old":"one","new":"two"}),
        )
        .unwrap();
    assert_eq!(edited["change_id"], "second");
    let undo = |id| ws.execute("rollback_changes", json!({"change_id":id}));
    assert_eq!(undo("../first"), Err("bad_change_id"));
    assert_eq!(undo("first"), Err("conflict"));
    undo("second").unwrap();
    assert_eq!(hash(&ws, "file.txt"), written["sha256"]);
    undo("first").unwrap();
    assert!(!root.path().join("file.txt").exists());
}

#[test]
fn changing_workspace_or_manifest_cannot_restore_a_snapshot() {
    let (left, _) = fixture();
    let (right, _) = fixture();
    let state = tempfile::tempdir().unwrap();
    let config = json!({"changes_dir":state.path()});
    let ws = workspace(left.path(), config.clone());
    let other = workspace(right.path(), config);
    ws.run("old", "write_file", json!({"path":"f","content":"a"}))
        .unwrap();
    let undo = json!({"change_id":"old"});
    assert_eq!(
        other.execute("rollback_changes", undo.clone()),
        Err("wrong_workspace")
    );
    let file = state.path().join("old/manifest.json");
    let mut record: Value = serde_json::from_slice(&fs::read(&file).unwrap()).unwrap();
    record["files"][0]["before"] = json!("tampered");
    fs::write(&file, record.to_string()).unwrap();
    assert_eq!(ws.execute("rollback_changes", undo), Err("invalid_change"));
    assert_eq!(fs::read_to_string(left.path().join("f")).unwrap(), "a");
}

fn executable(name: &str) -> PathBuf {
    std::env::split_paths(&std::env::var_os("PATH").unwrap())
        .map(|dir| dir.join(format!("{name}{}", std::env::consts::EXE_SUFFIX)))
        .find(|exe| exe.is_file())
        .unwrap_or_else(|| panic!("{name} is required for the integration tests"))
}

fn git(root: &Path, args: &[&str]) {
    let output = Command::new(executable("git"))
        .current_dir(root)
        .env_clear()
        .env(
            "SystemRoot",
            std::env::var_os("SystemRoot").unwrap_or_default(),
        )
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env(
            "GIT_CONFIG_GLOBAL",
            if cfg!(windows) { "NUL" } else { "/dev/null" },
        )
        .args([
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "core.hooksPath=/dev/null",
        ])
        .args(args)
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn git_is_read_only_and_undo_preserves_staging_and_user_changes() {
    let root = tempfile::tempdir().unwrap();
    let repo = root.path();
    git(repo, &["init", "-q", "-b", "main"]);
    let file = repo.join("a.txt");
    fs::write(&file, "base\n").unwrap();
    git(repo, &["add", "a.txt"]);
    git(repo, &["commit", "-qm", "base"]);
    fs::write(&file, "staged\n").unwrap();
    git(repo, &["add", "a.txt"]);
    fs::write(&file, "dirty\n").unwrap();
    fs::write(repo.join("new.txt"), "untracked").unwrap();
    fs::write(repo.join(".gitattributes"), "*.txt diff=trap filter=trap\n").unwrap();
    let marker = repo.join("unexpected");
    for key in [
        "core.fsmonitor",
        "diff.external",
        "diff.trap.textconv",
        "filter.trap.clean",
        "filter.trap.process",
    ] {
        git(repo, &["config", key, "echo unwanted > unexpected"]);
    }
    let index = fs::read(repo.join(".git/index")).unwrap();
    let ws = workspace(repo, json!({"git_path":executable("git")}));
    let status = ws.execute("git_status", json!({})).unwrap();
    let text = status["status"].as_str().unwrap();
    assert!(
        text.contains("## main") && text.contains("MM a.txt") && text.contains("?? new.txt"),
        "{status}"
    );
    assert_eq!(
        ws.execute("git_diff", json!({"path":"x"})),
        Err("bad_arguments")
    );
    let diff = ws.execute("git_diff", json!({})).unwrap();
    assert!(
        diff["unstaged"].as_str().unwrap().contains("+dirty"),
        "{diff}"
    );
    assert!(
        diff["staged"].as_str().unwrap().contains("+staged"),
        "{diff}"
    );
    assert_eq!(diff["truncated"], false);
    ws.run("batch","edit_files",json!({"edits":[{"path":"a.txt","old":"dirty","new":"x".repeat(20000),"expected_sha256":hash(&ws,"a.txt")}]})).unwrap();
    let long = ws.execute("git_diff", json!({})).unwrap();
    assert_eq!(long["truncated"], true);
    assert!(long["unstaged"].as_str().unwrap().len() <= 16384);
    ws.execute("rollback_changes", json!({"change_id":"batch"}))
        .unwrap();
    assert_eq!(fs::read_to_string(&file).unwrap(), "dirty\n");
    assert_eq!(fs::read(repo.join(".git/index")).unwrap(), index);
    assert!(!marker.exists());
}

#[test]
fn does_not_discover_parent_but_allows_a_registered_worktree() {
    let root = tempfile::tempdir().unwrap();
    git(root.path(), &["init", "-q", "-b", "main"]);
    git(root.path(), &["commit", "--allow-empty", "-qm", "base"]);
    let child = root.path().join("child");
    fs::create_dir(&child).unwrap();
    let config = json!({"git_path":executable("git")});
    let ws = workspace(&child, config.clone());
    assert_eq!(
        ws.execute("git_status", json!({})),
        Err("not_git_repository")
    );
    fs::write(child.join(".git"), "gitdir: ../.git\n").unwrap();
    assert_eq!(ws.execute("git_diff", json!({})), Err("not_git_repository"));
    git(
        root.path(),
        &[
            "worktree",
            "add",
            "--no-checkout",
            "-q",
            "-b",
            "test-worktree",
            "linked",
        ],
    );
    let linked = workspace(&root.path().join("linked"), config);
    let status = linked.execute("git_status", json!({})).unwrap();
    assert!(status["status"].as_str().unwrap().contains("test-worktree"));
}

#[test]
fn unittest_profile_runs_workspace_tests_and_reports_exit() {
    let dir = tempfile::tempdir().unwrap();
    let program = executable(if cfg!(windows) { "python" } else { "python3" });
    let ws = Workspace::new(dir.path().to_owned(), program).unwrap();
    fs::write(dir.path().join("local_target.py"), "answer = 42\n").unwrap();
    fs::write(
        dir.path().join("test_sample.py"),
        r#"import sys, unittest
from local_target import answer
class TestLocal(unittest.TestCase):
    def test_read(self):
        self.assertEqual(answer, 42)
        self.assertTrue(sys.flags.isolated and sys.flags.dont_write_bytecode)
"#,
    )
    .unwrap();
    let first = ws
        .run("check", "bg_start", json!({"profile":"python_unittest"}))
        .unwrap();
    assert_eq!(first["timeout_ms"], 60_000);
    let start = Instant::now();
    loop {
        let state = ws.execute("bg_status", json!({"job_id":"check"})).unwrap();
        if state["state"] != "running" {
            assert_eq!(state["exit_code"], 0, "{state}");
            assert!(state["stderr_tail"]
                .as_str()
                .unwrap()
                .contains("Ran 1 test"));
            break;
        }
        assert!(start.elapsed() < Duration::from_secs(8));
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(!dir.path().join("__pycache__").exists());
}
