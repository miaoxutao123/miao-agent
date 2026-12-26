#![windows_subsystem = "windows"]

use serde_json::{json, Value};
use std::{env, time::Duration};

mod gateway_setup;
mod perception;
#[cfg(windows)]
mod window_frame;
#[cfg(windows)]
mod windows;

struct Daemon {
    client: reqwest::Client,
    token: String,
    port: u16,
}

fn allowed(path: &str, write: bool) -> bool {
    // Escapes are allowed only in the query string. Keep route segments
    // literal, so encoded separators cannot select another daemon endpoint.
    let (route, query) = path.split_once('?').unwrap_or((path, ""));
    if !route
        .bytes()
        .all(|c| c.is_ascii_alphanumeric() || b"_-/".contains(&c))
        || !query
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_.~*%-+=&".contains(&c))
    {
        return false;
    }
    let resource = route.split('/').collect::<Vec<_>>();
    if resource.contains(&"") {
        return false;
    }
    match &resource[..] {
        ["media" | "capabilities"] => query.is_empty(),
        ["library" | "vectors" | "voice" | "recall" | "workflows"] | ["desktop", "plan"] => {
            write && query.is_empty()
        }
        ["desktop", "ground"] => write && query.is_empty(),
        ["model-capabilities"] => !write && query.is_empty(),
        ["workspace", "hub"] | ["parallel"] | ["parallel", _, "watch"] => true,
        ["variables"] => !write,
        ["variables", "inspect" | "forget"] => write,
        ["parallel", "plan"] => write,
        ["parallel", _]
        | ["parallel", _, "diff"]
        | ["checkpoints"]
        | ["quality"]
        | ["quality", "history"] => !write,
        ["parallel", _, "integrate" | "decompose" | "repair" | "revise" | "retry" | "resume" | "cancel"
        | "discard"] => write,
        ["quality", "contest"]
        | ["tests"]
        | ["changes", _, "rollback"]
        | ["sessions", _, "messages" | "compact"]
        | ["runs", _, "approvals", _]
        | ["runs", _, "auto", "stop"]
        | ["runs", _, "resume" | "close" | "cancel" | "pause" | "publish" | "discard"] => write,
        ["workspace" | "activity" | "sessions" | "jobs" | "skills" | "tools" | "changes"
        | "usage" | "models" | "test-profiles"]
        | ["project", "tree" | "file" | "symbols" | "index" | "context" | "lsp"]
        | ["git", "diff" | "status"]
        | ["sessions", _, "runs" | "export"]
        | ["runs" | "jobs", _]
        | ["runs", _, "events" | "isolation" | "recovery" | "checkpoints"]
        | ["jobs", _, "logs"] => !write,
        _ => false,
    }
}

// Imports never accept paths or bytes from the renderer. New resource actions
// require explicit opt-in here even if the daemon grows new routes.
fn allowed_action(path: &str, body: Option<&Value>) -> bool {
    if !allowed(path, body.is_some()) {
        return false;
    }
    let Some(data) = body else { return true };
    let action = data.get("action").and_then(Value::as_str).unwrap_or("");
    match path.trim_end_matches('?') {
        "media" => matches!(
            action,
            "preview"
                | "download"
                | "submit"
                | "cancel"
                | "review_image"
                | "refine_image"
                | "compare_images"
                | "image_limit"
                | "prepare_variants"
        ),
        "desktop/ground" => action == "locate",
        "desktop/plan" => action == "plan",
        "workflows" => matches!(
            action,
            "list" | "get" | "start" | "stop" | "resume" | "download"
        ),
        "recall" => matches!(
            action,
            "status"
                | "configure"
                | "propose"
                | "accept"
                | "dismiss"
                | "forget"
                | "clear"
                | "preview"
                | "resolve"
                | "history"
                | "restore"
                | "feedback"
                | "lesson"
                | "merge"
                | "pin"
                | "export_selected"
                | "preview_import"
                | "import_selected"
                | "revoke_import"
                | "aliases"
        ),
        "vectors" => matches!(
            action,
            "sources"
                | "stats"
                | "index_document"
                | "index_assets"
                | "read_source"
                | "delete_source"
                | "search"
                | "index_library"
        ),
        "voice" => matches!(action, "speak" | "transcribe" | "interrupt"),
        "library" => matches!(action, "search" | "read" | "attachment" | "chat" | "forget"),
        "capabilities" => matches!(action, "enable" | "disable" | "bind" | "unbind"),
        _ => true,
    }
}

#[tauri::command]
async fn agent(
    daemon: tauri::State<'_, Daemon>,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    if !allowed_action(&path, body.as_ref()) {
        return Err("不支持的操作".into());
    }
    request(&daemon, &path, body).await
}

#[tauri::command]
async fn import_asset(
    window: tauri::Window,
    daemon: tauri::State<'_, Daemon>,
    target: String,
) -> Result<Value, String> {
    if !matches!(target.as_str(), "library" | "media" | "document") {
        return Err("不支持的导入类型".into());
    }
    #[cfg(windows)]
    {
        let owner = window.hwnd().map_err(|_| "无法读取窗口")?.0 as isize;
        let library = target == "library";
        let document = target == "document";
        let file = tauri::async_runtime::spawn_blocking(move || {
            windows::import_asset(owner, library, document)
        })
        .await
        .map_err(|_| "无法读取文件")??;
        let Some(body) = file else {
            return Ok(Value::Null);
        };
        if document {
            return Ok(body);
        }
        request(&daemon, &target, Some(body)).await
    }
    #[cfg(not(windows))]
    Err("原生导入需要 Windows".into())
}

// Studying the owner workspace is a fixed GET. Do not expose a path, body
// or user-controlled query through this command or the general agent route.
#[tauri::command]
async fn project_study(daemon: tauri::State<'_, Daemon>) -> Result<Value, String> {
    request(&daemon, "project/study", None).await
}

async fn request(daemon: &Daemon, path: &str, body: Option<Value>) -> Result<Value, String> {
    if daemon.token.is_empty() {
        return Err("请在设置 MIAO_DAEMON_TOKEN 的终端启动 Miao".into());
    }
    let url = format!("http://127.0.0.1:{}/v1/{path}", daemon.port);
    let request = match body {
        Some(data)
            if matches!(
                path,
                "parallel/plan"
                    | "library"
                    | "media"
                    | "vectors"
                    | "voice"
                    | "workflows"
                    | "desktop/ground"
                    | "desktop/plan"
                    | "recall"
            ) || path.ends_with("/repair")
                || path.ends_with("/decompose") =>
        {
            daemon
                .client
                .post(url)
                .json(&data)
                .timeout(Duration::from_secs(180))
        }
        Some(data) => daemon.client.post(url).json(&data),
        None if path == "project/study" => daemon.client.get(url).timeout(Duration::from_secs(180)),
        None if path.starts_with("project/lsp?") => {
            daemon.client.get(url).timeout(Duration::from_secs(45))
        }
        None => daemon.client.get(url),
    };
    let response = request
        .bearer_auth(&daemon.token)
        .send()
        .await
        .map_err(|_| format!("无法连接 AgentFlow · 127.0.0.1:{}", daemon.port))?;
    let status = response.status().as_u16();
    let data: Value = response
        .json()
        .await
        .map_err(|_| "无法读取 AgentFlow 回执")?;
    Ok(json!({"status": status, "data": data}))
}

// Windows notifications intentionally contain no model output or workspace names.
#[tauri::command]
fn attention(window: tauri::Window, state: String) {
    if env::args().any(|arg| arg == "--hidden") || window.is_focused().unwrap_or(false) {
        return;
    }
    let message = match state.as_str() {
        "waiting" => "有操作等待审批",
        "completed" => "任务已完成",
        "blocked" => "任务已停止",
        "cancelled" => "任务已取消",
        "paused" => "任务已暂停",
        "unknown" => "需要核对操作回执",
        _ => return,
    };
    let _ = window.request_user_attention(Some(tauri::UserAttentionType::Informational));
    #[cfg(windows)]
    windows::notification(&window, Some(message));
}

#[tauri::command]
fn save_report(window: tauri::Window, content: String, jsonl: bool) -> Result<bool, String> {
    #[cfg(windows)]
    return windows::save_report(&window, &content, jsonl);
    #[cfg(not(windows))]
    Err("此平台尚未实现保存对话框".into())
}

// The renderer receives no API for specifying a directory or a command line.
#[tauri::command]
async fn open_workspace(window: tauri::Window, recent: Option<String>) -> Result<bool, String> {
    if recent
        .as_ref()
        .is_some_and(|id| id.len() != 32 || !id.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return Err("无效的工作区编号".into());
    }
    #[cfg(windows)]
    {
        let owner = window.hwnd().map_err(|e| e.to_string())?.0 as isize;
        tauri::async_runtime::spawn_blocking(move || windows::open_workspace(owner, recent))
            .await
            .map_err(|_| "无法启动独立工作区".to_string())?
    }
    #[cfg(not(windows))]
    Err("请使用 --workspace 打开项目".into())
}

// This command exposes no URL parameter or generic shell access.
#[tauri::command]
fn open_project_home() -> Result<(), String> {
    #[cfg(windows)]
    {
        use windows_sys::{core::w, Win32::UI::Shell::ShellExecuteW};
        // SAFETY: both strings are fixed UTF-16 literals. No WebView value becomes a command.
        let result = unsafe {
            ShellExecuteW(
                std::ptr::null_mut(),
                w!("open"),
                w!("https://github.com/miaoxutao123"),
                std::ptr::null(),
                std::ptr::null(),
                1,
            )
        };
        if result as isize > 32 {
            return Ok(());
        }
    }
    Err("请使用浏览器访问 github.com/miaoxutao123".into())
}

fn main() {
    let mut context = tauri::generate_context!();
    if env::args().any(|a| a == "--hidden") {
        context.config_mut().app.windows[0].visible = false;
    }
    let daemon = Daemon {
        client: reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(20))
            .build()
            .expect("HTTP client"),
        token: env::var("MIAO_DAEMON_TOKEN").unwrap_or_default(),
        port: env::var("MIAO_PORT")
            .unwrap_or_else(|_| "8722".into())
            .parse()
            .expect("MIAO_PORT must be a valid port"),
    };
    // Do not propagate the owner secret to child WebView processes.
    env::remove_var("MIAO_DAEMON_TOKEN");
    let app = tauri::Builder::default()
        .manage(daemon)
        .invoke_handler(tauri::generate_handler![
            perception::perceive_window,
            perception::stop_perception,
            perception::execute_desktop,
            agent,
            import_asset,
            project_study,
            open_workspace,
            open_project_home,
            gateway_setup::gateway_setup,
            gateway_setup::extensions_setup,
            gateway_setup::choose_skill_folder,
            gateway_setup::gateway_relaunch,
            attention,
            save_report
        ])
        .on_window_event(|window, event| {
            #[cfg(windows)]
            if matches!(
                event,
                tauri::WindowEvent::Focused(true) | tauri::WindowEvent::CloseRequested { .. }
            ) {
                windows::notification(window, None);
            }
        })
        .build(context)
        .expect("could not start Miao");
    let code = app.run_return(|_, _| {});
    std::process::exit(gateway_setup::exit_code(code));
}

#[cfg(test)]
mod tests {
    use super::allowed;
    #[test]
    fn owner_workbench_actions() {
        use super::allowed_action;
        use serde_json::json;
        for path in ["media", "library", "library?", "capabilities"] {
            assert!(!allowed_action(
                path,
                Some(&json!({"action":"import","path":"D:/private"}))
            ));
        }
        assert!(!allowed("vectors", false));
        assert!(!allowed("model-capabilities", true));
        assert!(!allowed_action(
            "vectors",
            Some(&json!({"action":"upsert"}))
        ));
        assert!(allowed_action(
            "vectors",
            Some(&json!({"action":"index_assets"}))
        ));
        assert!(allowed_action(
            "voice",
            Some(&json!({"action":"transcribe"}))
        ));
        assert!(!allowed_action(
            "voice",
            Some(&json!({"action":"microphone"}))
        ));
        assert!(!allowed("library", false));
        assert!(!allowed("library/import", true));
        assert!(!allowed("media?path=test", false));
        assert!(allowed_action(
            "capabilities",
            Some(&json!({"action":"enable"}))
        ));
        assert!(allowed_action("library", Some(&json!({"action":"read"}))));
        assert!(allowed_action("media", Some(&json!({"action":"submit"}))));
    }
    #[test]
    fn variable_routes() {
        assert!(allowed("variables?session=chat_1", false));
        assert!(!allowed("variables", true));
        for path in ["variables/inspect?session=chat_1", "variables/forget"] {
            assert!(allowed(path, true));
            assert!(!allowed(path, false));
        }
        assert!(!allowed("variables/read", false));
        assert!(!allowed("variables/read", true));
    }

    #[test]
    fn parallel_routes() {
        assert!(allowed("parallel", true));
        assert!(allowed("parallel", false));
        for read in [
            "quality",
            "quality/history?limit=30",
            "activity",
            "parallel/123",
            "parallel/team_a/diff",
        ] {
            assert!(allowed(read, false));
            assert!(!allowed(read, true));
        }
        assert!(allowed("parallel/team_a/watch", true));
        assert!(allowed("parallel/team_a/watch", false));
        assert!(!allowed("parallel/team_a/watch/allow", true));
        assert!(allowed("quality/contest", true));
        assert!(!allowed("quality/contest", false));
        assert!(allowed("parallel/plan", true));
        assert!(!allowed("parallel/plan", false));
        for operation in [
            "revise",
            "repair",
            "decompose",
            "retry",
            "integrate",
            "resume",
            "cancel",
            "discard",
        ] {
            let path = format!("parallel/team_a/{operation}");
            assert!(allowed(&path, true));
            assert!(!allowed(&path, false));
        }
        assert!(!allowed("parallel/team_a/approve", true));
        assert!(!allowed("parallel/team_a/publish", true));
        assert!(!allowed("parallel/../discard", true));
    }
    #[test]
    fn study_is_only_available_via_its_dedicated_command() {
        for path in [
            "project/study",
            "project/study?path=other",
            "project/study/run",
        ] {
            assert!(!allowed(path, false));
            assert!(!allowed(path, true));
        }
    }
    #[test]
    fn inspection_is_read_only() {
        for path in [
            "project/lsp?path=src%2F%E4%B8%BB%E9%A1%B5.ts&line=2&column=9&run_id=aa",
            "project/tree?run_id=aa",
            "project/file?path=main.py&line=2",
            "runs/aa/recovery",
            "checkpoints",
            "runs/aa/checkpoints",
        ] {
            assert!(allowed(path, false));
            assert!(!allowed(path, true));
        }
        assert!(!allowed("project/lsp/../tools", false));
        assert!(!allowed("runs/aa/recovery/commit", true));
    }
    #[test]
    fn rc_resources_are_post_only() {
        use super::{allowed_action, json};
        for (path, actions) in [
            ("desktop/ground", "locate"),
            ("workflows", "list get start stop resume download"),
            (
                "recall",
                "export_selected preview_import import_selected revoke_import aliases",
            ),
        ] {
            for action in actions.split_whitespace() {
                assert!(allowed_action(path, Some(&json!({"action":action}))));
            }
            assert!(!allowed_action(path, None));
            assert!(!allowed_action(path, Some(&json!({"action":"execute"}))));
            assert!(!allowed_action(path, Some(&json!({}))));
            assert!(!allowed(&format!("{path}?file=a"), true));
            assert!(!allowed(&format!("{path}/get"), true));
        }
    }
    #[test]
    fn approved_b8_routes_only() {
        use super::{allowed_action, json};
        for (path, action) in [
            ("desktop/plan", "plan"),
            ("recall", "status"),
            ("recall", "preview"),
            ("recall", "history"),
            ("recall", "restore"),
            ("recall", "feedback"),
            ("recall", "lesson"),
            ("recall", "merge"),
            ("recall", "pin"),
            ("media", "prepare_variants"),
            ("media", "compare_images"),
            ("media", "refine_image"),
        ] {
            assert!(allowed_action(path, Some(&json!({"action":action}))));
            assert!(!allowed_action(path, Some(&json!({"action":"execute"}))));
        }
        assert!(!allowed("desktop/plan", false));
        assert!(!allowed("desktop/execute", true));
        assert!(!allowed("recall/log", false));
    }
    #[test]
    fn supervision_is_stop_only() {
        assert!(allowed("workspace/hub", false));
        assert!(allowed("workspace/hub", true));
        assert!(!allowed("workspace/hub/add", true));
        assert!(allowed("runs/aa/auto/stop", true));
        assert!(!allowed("runs/aa/auto/stop", false));
        for path in [
            "runs/aa/auto",
            "runs/aa/auto/start",
            "workspace/open",
            "workspace/switch",
        ] {
            assert!(!allowed(path, true));
            assert!(!allowed(path, false));
        }
    }
    #[test]
    fn route_boundary() {
        assert!(allowed("runs/aa/events?after=42", false));
        assert!(allowed("runs/aa/approvals/bb?async=1", true));
        assert!(allowed("runs/aa/cancel", true));
        assert!(allowed("changes/aa/rollback", true));
        assert!(allowed("tests", true));
        assert!(allowed("test-profiles", false));
        assert!(allowed(
            "project/symbols?q=%E6%80%BB%E4%BB%B7&path=src%2Fa.py&run_id=r1",
            false
        ));
        assert!(allowed("project/index?run_id=r1", false));
        assert!(allowed("project/context?q=check+invoice", false));
        assert!(allowed("runs/aa/isolation", false));
        assert!(allowed("runs/aa/pause", true));
        assert!(allowed("runs/aa/publish", true));
        assert!(allowed("runs/aa/discard", true));
        assert!(!allowed("runs/aa/publish", false));
        assert!(!allowed("runs//discard", true));
        assert!(!allowed("runs/%2e%2e/cancel", true));
        assert!(!allowed("project/symbols?q=x#abc", false));
        assert!(!allowed("project/symbols?q=x", true));
        assert!(allowed("git/diff", false));
        assert!(allowed("sessions/aa/export", false));
        assert!(!allowed("sessions/aa/export", true));
        assert!(!allowed("git/push", true));
        assert!(!allowed("git/status", true));
        assert!(!allowed("runs/aa/events", true));
        assert!(!allowed("sessions/../jobs", false));
        assert!(!allowed("http://localhost/other", false));
    }
}
