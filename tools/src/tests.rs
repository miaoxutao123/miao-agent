mod coding;

use super::*;

impl Workspace {
    fn execute(&self, name: &str, args: Value) -> Result<Value, &'static str> {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        self.run(
            &NEXT.fetch_add(1, Ordering::Relaxed).to_string(),
            name,
            args,
        )
    }
}

fn fixture() -> (tempfile::TempDir, Workspace) {
    let root = tempfile::tempdir().unwrap();
    let ws = Workspace::new(root.path().into(), std::env::current_exe().unwrap()).unwrap();
    (root, ws)
}

#[test]
fn hard_links_never_become_file_or_search_results() {
    let (root, ws) = fixture();
    let other = tempfile::tempdir().unwrap();
    let outside = other.path().join("original.txt");
    std::fs::write(&outside, "fixture").unwrap();
    if let Err(error) = std::fs::hard_link(&outside, root.path().join("alias.txt")) {
        // Some virtualized test filesystems disallow creating hard links.
        if matches!(
            error.kind(),
            io::ErrorKind::PermissionDenied | io::ErrorKind::Unsupported
        ) {
            return;
        }
        panic!("{error}");
    }
    let item = json!({"path":"alias.txt"});
    assert_eq!(ws.execute("read_file", item).unwrap_err(), "link_denied");
    assert_eq!(
        ws.execute("glob", json!({"pattern":"**"})).unwrap()["matches"],
        json!([])
    );
    assert_eq!(
        ws.execute("grep", json!({"query":"fixture"})).unwrap()["matches"],
        json!([])
    );
    let patch = json!({"path":"alias.txt", "expected_sha256":"0", "old":"fixture","new":"bad"});
    assert_eq!(ws.execute("apply_patch", patch).unwrap_err(), "link_denied");
    assert_eq!(std::fs::read_to_string(&outside).unwrap(), "fixture");
}

#[test]
fn targeted_tests_require_a_trusted_profile_and_one_regular_file() {
    let (root, ws) = fixture();
    std::fs::write(root.path().join("test_a.py"), "").unwrap();
    let call = |paths: Value| {
        ws.execute(
            "bg_start",
            json!({"profile":"python_unittest","targets":paths}),
        )
    };
    assert_eq!(call(json!(["test_a.py"])).unwrap_err(), "bad_arguments");
    assert_eq!(call(json!(["../test_a.py"])).unwrap_err(), "path_denied");
    assert_eq!(call(json!([])).unwrap_err(), "bad_arguments");
    assert_eq!(
        call(json!(["test_a.py", "test_b.py"])).unwrap_err(),
        "bad_arguments"
    );
    assert_eq!(call(json!(["missing.py"])).unwrap_err(), "invalid_file");
}

#[test]
fn job_controls_require_approval_except_status() {
    let (_root, ws) = fixture();
    let mut pending = None;
    let mut invoke = |method: &str, params| {
        dispatch(
            &ws,
            &mut pending,
            Rpc {
                jsonrpc: "2.0".into(),
                id: 1,
                method: method.into(),
                params,
            },
        )
    };
    for (name, arguments, expected) in [
        (
            "bg_start",
            json!({"profile":"demo_long"}),
            "approval_required",
        ),
        ("bg_kill", json!({"job_id":"job"}), "approval_required"),
        ("bg_status", json!({"job_id":"job"}), "job_not_found"),
        ("git_status", json!({}), "git_unavailable"),
        ("git_diff", json!({}), "git_unavailable"),
        ("edit_files", json!({"edits":[]}), "approval_required"),
        (
            "rollback_changes",
            json!({"change_id":"x"}),
            "approval_required",
        ),
    ] {
        let plan = invoke(
            "tools.prepare",
            json!({"operation_id":"job","name":name,"arguments":arguments}),
        )
        .unwrap();
        assert_eq!(plan["requires_approval"], expected == "approval_required");
        let request = json!({"operation_id":"job","approved":false,"ticket":plan["ticket"]});
        assert_eq!(invoke("tools.execute", request).unwrap_err(), expected);
    }
}

#[test]
fn scoped_utf8_and_conflict() {
    let (root, ws) = fixture();
    let w = json!({"path":"中文 空格.txt","content":"第一行\n第二行\n"});
    let hash = ws.execute("write_file", w.clone()).unwrap()["sha256"].clone();
    assert_eq!(ws.execute("write_file", w).unwrap_err(), "exists");
    let v = ws
        .execute("read_file", json!({"path":"中文 空格.txt","limit":1}))
        .unwrap();
    assert_eq!(v["text"], "第一行\n");
    assert_eq!(v["truncated"], true);
    let patch =
        json!({"path":"中文 空格.txt","expected_sha256":hash,"old":"第二行","new":"已替换"});
    ws.execute("apply_patch", patch.clone()).unwrap();
    assert_eq!(ws.execute("apply_patch", patch).unwrap_err(), "conflict");
    assert_eq!(
        std::fs::read_to_string(root.path().join("中文 空格.txt")).unwrap(),
        "第一行\n已替换\n"
    );
    assert_eq!(
        ws.execute("grep", json!({"query":"替换"})).unwrap()["matches"][0]["line"],
        2
    );
    assert_eq!(
        ws.execute("glob", json!({"pattern":"*.txt"})).unwrap()["matches"][0],
        "中文 空格.txt"
    );
}

#[test]
fn path_and_command_boundaries() {
    let (_root, ws) = fixture();
    for p in [
        "../escape",
        "/root",
        "C:/root",
        "x:stream",
        "dir/../a",
        ".git/config",
        "x\\y",
        "CON.txt",
    ] {
        assert_eq!(
            ws.execute("read_file", json!({"path":p})).unwrap_err(),
            "path_denied"
        );
    }
    assert!(ws
        .execute("exec_shell", json!({"profile":"anything"}))
        .is_err());
    assert!(ws
        .execute("exec_shell", json!({"profile":"python_version","cmd":"no"}))
        .is_err());
}

#[test]
fn single_use_grant() {
    let (root, ws) = fixture();
    let mut pending = None;
    let mut invoke = |name: &str, params: Value| {
        dispatch(
            &ws,
            &mut pending,
            Rpc {
                jsonrpc: "2.0".into(),
                id: 1,
                method: name.into(),
                params,
            },
        )
    };
    let params =
        json!({"operation_id":"one","name":"write_file","arguments":{"path":"out","content":"ok"}});
    let t = invoke("tools.prepare", params.clone()).unwrap();
    let mut issue = json!({"operation_id":"one","ticket":t["ticket"],"approved":false});
    assert_eq!(
        invoke("tools.execute", issue.clone()).unwrap_err(),
        "approval_required"
    );
    issue["approved"] = json!(true);
    assert!(invoke("tools.execute", issue.clone()).is_err());
    assert!(!root.path().join("out").exists());
    invoke("tools.prepare", params.clone()).unwrap();
    let mut wrong = issue.clone();
    wrong["operation_id"] = json!("two");
    assert_eq!(
        invoke("tools.execute", wrong).unwrap_err(),
        "stale_or_mismatched"
    );
    invoke("tools.prepare", params).unwrap();
    invoke("tools.execute", issue.clone()).unwrap();
    assert_eq!(
        invoke("tools.execute", issue).unwrap_err(),
        "no_pending_operation"
    );
}

#[test]
fn ambiguous_patch_never_writes() {
    let (root, ws) = fixture();
    let p = root.path().join("a.txt");
    std::fs::write(&p, "z z").unwrap();
    let h = ws.execute("read_file", json!({"path":"a.txt"})).unwrap()["sha256"].clone();
    assert_eq!(
        ws.execute(
            "apply_patch",
            json!({"path":"a.txt","old":"z","new":"x","expected_sha256":h})
        )
        .unwrap_err(),
        "ambiguous_edit"
    );
    assert_eq!(std::fs::read_to_string(p).unwrap(), "z z");
}

#[test]
fn glob_and_grep_distinguish_one_directory_from_recursive() {
    let (root, ws) = fixture();
    std::fs::create_dir_all(root.path().join("模块/二级")).unwrap();
    for name in [
        "顶层.py",
        "模块/中文 空格.py",
        "模块/二级/a.py",
        "模块/备注.txt",
    ] {
        std::fs::write(root.path().join(name), "显存\n").unwrap();
    }
    let matches =
        |pattern: &str| ws.execute("glob", json!({"pattern":pattern})).unwrap()["matches"].clone();
    assert_eq!(matches("*.py"), json!(["顶层.py"]));
    assert_eq!(matches("模块/*.py"), json!(["模块/中文 空格.py"]));
    assert_eq!(matches("**/*.py").as_array().unwrap().len(), 3);
    assert_eq!(matches("模块/**/*.py").as_array().unwrap().len(), 2);
    let direct = ws
        .execute("grep", json!({"pattern":"模块/*.py","query":"显存"}))
        .unwrap();
    assert_eq!(direct["matches"].as_array().unwrap().len(), 1);
    let all = ws.execute("grep", json!({"query":"显存"})).unwrap();
    assert_eq!(all["matches"].as_array().unwrap().len(), 4);
}

#[test]
fn grep_preview_includes_late_unicode_match() {
    let (root, ws) = fixture();
    let text = format!(
        "头部\r\n{}检索目标{}\r\n",
        "字".repeat(200),
        "尾".repeat(200)
    );
    std::fs::write(root.path().join("工作 记录.txt"), text).unwrap();
    let result = ws.execute("grep", json!({"query":"检索目标"})).unwrap();
    let hit = &result["matches"][0];
    assert_eq!(hit["line"], 2);
    let preview = hit["preview"].as_str().unwrap();
    assert!(preview.contains("检索目标"));
    assert!(preview.chars().count() <= 160);
}

#[test]
fn overlapping_patch_is_ambiguous() {
    let (root, ws) = fixture();
    let written = ws
        .execute("write_file", json!({"path":"a.txt","content":"aaa"}))
        .unwrap();
    let patch = json!({"path":"a.txt","old":"aa","new":"x","expected_sha256":written["sha256"]});
    assert_eq!(
        ws.execute("apply_patch", patch).unwrap_err(),
        "ambiguous_edit"
    );
    assert_eq!(
        std::fs::read_to_string(root.path().join("a.txt")).unwrap(),
        "aaa"
    );
}

#[test]
fn multiline_lf_patch_preserves_windows_line_endings() {
    let (root, ws) = fixture();
    let source = "第一行\r\n第二行\r\n末行";
    let written = ws
        .execute("write_file", json!({"path":"记录.txt","content":source}))
        .unwrap();
    let first = ws
        .execute("read_file", json!({"path":"记录.txt","limit":1}))
        .unwrap();
    assert_eq!(first["text"], "第一行\r\n");
    assert_eq!(first["sha256"], written["sha256"]);
    let patch = json!({"path":"记录.txt","old":"第一行\n第二行","new":"更新\n完成","expected_sha256":first["sha256"]});
    ws.execute("apply_patch", patch).unwrap();
    assert_eq!(
        std::fs::read_to_string(root.path().join("记录.txt")).unwrap(),
        "更新\r\n完成\r\n末行"
    );
}
