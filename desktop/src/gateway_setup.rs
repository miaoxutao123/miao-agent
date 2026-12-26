use super::{request, Daemon};
use serde_json::Value;
use std::{
    env,
    io::Write,
    process::{Command, Stdio},
};

use std::sync::atomic::{AtomicBool, Ordering};

// On Windows the event loop can report a normal exit after a webview closes.
// Preserve the explicit user request until Tauri has released the WebView.
static RESTART_REQUESTED: AtomicBool = AtomicBool::new(false);

pub fn exit_code(code: i32) -> i32 {
    if RESTART_REQUESTED.load(Ordering::Acquire) {
        77
    } else {
        code
    }
}

fn can_restart() -> bool {
    env::var("MIAO_SETUP_RESTART").as_deref() == Ok("1")
}

#[tauri::command]
pub async fn gateway_setup(request: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || exchange(request))
        .await
        .map_err(|_| "网关设置进程异常".to_string())?
}

fn exchange(request: Value) -> Result<Value, String> {
    let file = env::var_os("MIAO_SETUP_FILE").ok_or("请用 Miao.cmd 启动工作台")?;
    let exe = env::current_exe()
        .map_err(|_| "找不到网关")?
        .with_file_name(if cfg!(windows) {
            "miao-gateway.exe"
        } else {
            "miao-gateway"
        });
    let mut cmd = Command::new(exe);
    cmd.env_clear();
    for name in [
        "SystemRoot",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOME",
        "LOCALAPPDATA",
        "APPDATA",
    ] {
        if let Some(value) = env::var_os(name) {
            cmd.env(name, value);
        }
    }
    cmd.arg("-profiles").arg(file).arg("-setup");
    let mut reply = communicate(cmd, request)?;
    reply["active_session"] = env::var("MIAO_SETUP_ACTIVE").unwrap_or_default().into();
    reply["can_relaunch"] = can_restart().into();
    Ok(reply)
}

fn communicate(mut cmd: Command, request: Value) -> Result<Value, String> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "找不到网关，请使用完整安装包")?;
    let data = serde_json::to_vec(&request).map_err(|_| "无效的连接参数")?;
    let sent = child.stdin.take().ok_or("无法访问网关")?.write_all(&data);
    let result = child.wait_with_output().map_err(|_| "无法读取网关状态")?;
    if sent.is_err() || !result.status.success() {
        return Err("网关设置请求失败".into());
    }
    let reply: Value = serde_json::from_slice(&result.stdout).map_err(|_| "网关设置回执无效")?;
    Ok(reply)
}

#[tauri::command]
pub async fn extensions_setup(request: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let file = std::path::PathBuf::from(
            env::var_os("MIAO_SETUP_FILE").ok_or("请从工作台启动扩展设置")?,
        );
        let (script, storage) = match request["kind"].as_str() {
            Some("skill" | "mcp") => ("extensions_setup.py", "extensions.dat"),
            Some("page") => ("page_setup.py", "pages.json"),
            _ => return Err("未知的扩展类型".into()),
        };
        let exe = env::current_exe().map_err(|_| "无法定位工作台")?;
        let root = exe
            .parent()
            .and_then(|p| p.parent())
            .ok_or("缺少安装目录")?;
        let python = root.join("runtime/python.exe");
        let mut cmd = Command::new(if python.is_file() {
            python
        } else {
            root.join(".venv/Scripts/python.exe")
        });
        cmd.current_dir(root)
            .args(["-E", "-s", "-B", "-X", "utf8"])
            .arg(root.join("scripts").join(script))
            .arg("--file")
            .arg(file.with_file_name(storage))
            .env_remove("MIAO_DAEMON_TOKEN")
            .env_remove("MIAO_PORT")
            .env_remove("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS");
        communicate(cmd, request)
    })
    .await
    .map_err(|_| "无法启动扩展设置".to_string())?
}

#[tauri::command]
pub async fn choose_skill_folder(window: tauri::Window) -> Result<Option<String>, String> {
    #[cfg(windows)]
    {
        let owner = window.hwnd().map_err(|_| "无法打开目录选择器")?.0 as isize;
        tauri::async_runtime::spawn_blocking(move || {
            super::windows::choose_workspace(owner, true)
                .map(|folder| folder.map(|p| p.to_string_lossy().to_string()))
                .map_err(|_| "目录选择失败".to_string())
        })
        .await
        .map_err(|_| "无法选择目录".to_string())?
    }
    #[cfg(not(windows))]
    Err("请手动填写目录".into())
}

#[tauri::command]
pub async fn gateway_relaunch(
    app: tauri::AppHandle,
    daemon: tauri::State<'_, Daemon>,
) -> Result<(), String> {
    if !can_restart() {
        return Err("请关闭当前客户端，再从默认入口启动 Miao。".into());
    }
    let state = request(&daemon, "activity", None).await?;
    let idle = state["status"] == 200
        && state["data"].as_object().is_some_and(|data| {
            data.contains_key("runs")
                && data.contains_key("local_jobs")
                && data
                    .values()
                    .all(|value| value.as_array().is_some_and(Vec::is_empty))
        });
    if !idle {
        return Err("仍有活动任务或无法确认状态，请在任务结束后再重启。".into());
    }
    // The original launcher owns the state lock and will start a new pair of services.
    RESTART_REQUESTED.store(true, Ordering::Release);
    app.exit(77);
    Ok(())
}
