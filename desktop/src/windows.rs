use std::{ffi::OsString, os::windows::ffi::OsStringExt, path::PathBuf};
use windows_sys::core::w;
use windows_sys::Win32::UI::{
    Controls::Dialogs::{
        CommDlgExtendedError, GetOpenFileNameW, GetSaveFileNameW, OFN_DONTADDTORECENT,
        OFN_FILEMUSTEXIST, OFN_NOCHANGEDIR, OFN_OVERWRITEPROMPT, OFN_PATHMUSTEXIST, OPENFILENAMEW,
    },
    Shell::{
        Shell_NotifyIconW, NIF_ICON, NIF_INFO, NIF_TIP, NIIF_INFO, NIIF_RESPECT_QUIET_TIME,
        NIM_ADD, NIM_DELETE, NIM_MODIFY, NOTIFYICONDATAW,
    },
    WindowsAndMessaging::{LoadIconW, IDI_INFORMATION},
};

// A worker STA keeps both the native folder dialog and launcher startup off the UI thread.
pub(super) fn choose_workspace(
    owner: isize,
    skill: bool,
) -> ::windows::core::Result<Option<PathBuf>> {
    use ::windows::{
        core::w,
        Win32::{
            Foundation::{ERROR_CANCELLED, HWND},
            System::Com::{
                CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize,
                CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED,
            },
            UI::Shell::{
                FileOpenDialog, IFileOpenDialog, FOS_DONTADDTORECENT, FOS_FORCEFILESYSTEM,
                FOS_NOCHANGEDIR, FOS_PATHMUSTEXIST, FOS_PICKFOLDERS, SIGDN_FILESYSPATH,
            },
        },
    };
    // SAFETY: dialog and Shell objects are created and released inside this STA.
    // The shell owns the modal dialog. GetDisplayName transfers an allocated string.
    unsafe {
        CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok()?;
        let selected = (|| {
            let dialog: IFileOpenDialog =
                CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER)?;
            dialog.SetOptions(
                dialog.GetOptions()?
                    | FOS_PICKFOLDERS
                    | FOS_FORCEFILESYSTEM
                    | FOS_PATHMUSTEXIST
                    | FOS_NOCHANGEDIR
                    | FOS_DONTADDTORECENT,
            )?;
            dialog.SetTitle(if skill {
                w!("Miao · 选择含 SKILL.md 的目录")
            } else {
                w!("Miao · 在新窗口打开可信项目")
            })?;
            dialog.SetOkButtonLabel(if skill {
                w!("选择目录")
            } else {
                w!("打开工作区")
            })?;
            if let Err(e) = dialog.Show(Some(HWND(owner as _))) {
                if e.code() == ERROR_CANCELLED.to_hresult() {
                    return Ok(None);
                }
                return Err(e);
            }
            let path = dialog.GetResult()?.GetDisplayName(SIGDN_FILESYSPATH)?;
            let selected = PathBuf::from(OsString::from_wide(path.as_wide()));
            CoTaskMemFree(Some(path.0.cast()));
            Ok(Some(selected))
        })();
        CoUninitialize();
        selected
    }
}

enum WorkspaceTarget {
    Selected(PathBuf),
    Recent(String),
}

fn launcher(root: &std::path::Path, target: WorkspaceTarget) -> std::process::Command {
    use std::{
        os::windows::process::CommandExt,
        process::{Command, Stdio},
    };
    let python = root.join("runtime/python.exe");
    let mut cmd = Command::new(if python.is_file() {
        python
    } else {
        root.join(".venv/Scripts/python.exe")
    });
    cmd.current_dir(root)
        .args(["-E", "-s", "-X", "utf8"])
        .arg(root.join("scripts/studio.py"))
        .arg("--from-desktop");
    match target {
        WorkspaceTarget::Selected(path) => cmd.arg("--workspace").arg(path),
        WorkspaceTarget::Recent(id) => cmd.arg("--recent").arg(id),
    };
    cmd.env_remove("MIAO_DAEMON_TOKEN")
        .env_remove("MIAO_PORT")
        .env_remove("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(0x08000000); // CREATE_NO_WINDOW
    cmd
}

pub fn open_workspace(owner: isize, recent: Option<String>) -> Result<bool, String> {
    use std::io::{BufRead, BufReader};
    let target = match recent {
        Some(id) => WorkspaceTarget::Recent(id),
        None => match choose_workspace(owner, false).map_err(|e| e.to_string())? {
            Some(path) => WorkspaceTarget::Selected(path),
            None => return Ok(false),
        },
    };
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let root = exe
        .parent()
        .and_then(|bin| bin.parent())
        .ok_or("缺少安装目录")?;
    let mut child = launcher(root, target)
        .spawn()
        .map_err(|_| "找不到运行环境，请从完整的 Miao 目录启动")?;
    let pipe = child.stdout.take().ok_or("无法读取启动状态")?;
    for line in BufReader::new(pipe).lines().map_while(Result::ok) {
        match line.as_str() {
            "MIAO_READY" => return Ok(true),
            "MIAO_MISSING" => return Err("工作区已移动或已从最近列表移除，请重新选择。".into()),
            "MIAO_SETUP" => {
                return Err("请在「模型与 API」里添加模型并设为默认，再打开项目。".into())
            }
            "MIAO_LOCKED" => return Err("工作区已打开，请切换到原窗口。".into()),
            "MIAO_PRIVATE" => return Err("请选择独立于程序、凭据和私有状态目录的项目。".into()),
            _ => (),
        }
    }
    Err("未能打开工作区。请检查目录权限、模型配置和运行环境。".into())
}

fn put(slot: &mut [u16], value: &str) {
    for (ch, pos) in value.encode_utf16().chain([0]).zip(slot) {
        *pos = ch;
    }
}

// Keep one icon only while the window is in the background, then release it.
// The shell handles quiet hours and the user's notification preferences.
pub fn notification(window: &tauri::Window, message: Option<&str>) {
    let Ok(hwnd) = window.hwnd() else { return };
    let mut item = NOTIFYICONDATAW {
        cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
        hWnd: hwnd.0,
        uID: 1,
        ..Default::default()
    };
    // SAFETY: the shell copies the fixed-size structure during the call. LoadIconW
    // with a system ID returns a shared icon that the application must not free.
    unsafe {
        let Some(message) = message else {
            Shell_NotifyIconW(NIM_DELETE, &item);
            return;
        };
        item.hIcon = LoadIconW(std::ptr::null_mut(), IDI_INFORMATION);
        item.uFlags = NIF_TIP | NIF_ICON | NIF_INFO;
        item.dwInfoFlags = NIIF_INFO | NIIF_RESPECT_QUIET_TIME;
        put(&mut item.szTip, "Miao");
        put(&mut item.szInfoTitle, "Miao · 开发工作台");
        put(&mut item.szInfo, message);
        if Shell_NotifyIconW(NIM_MODIFY, &item) == 0 {
            Shell_NotifyIconW(NIM_ADD, &item);
        }
    }
}

pub fn import_asset(
    owner: isize,
    library: bool,
    document: bool,
) -> Result<Option<serde_json::Value>, String> {
    let mut path = vec![0u16; 32768];
    let (title, filter) = if document {
        (
            w!("Miao · 选择本机文档"),
            w!("UTF-8 文档\0*.md;*.txt;*.rst;*.csv\0"),
        )
    } else if library {
        (
            w!("Miao · 导入会话知识库"),
            w!("会话导出文件 (*.json;*.zip)\0*.json;*.zip\0"),
        )
    } else {
        (
            w!("Miao · 导入媒体"),
            w!("图片、音频或短片\0*.png;*.jpeg;*.jpg;*.gif;*.wav;*.mp4\0"),
        )
    };
    let mut spec = OPENFILENAMEW {
        lStructSize: std::mem::size_of::<OPENFILENAMEW>() as u32,
        hwndOwner: owner as _,
        lpstrFile: path.as_mut_ptr(),
        nMaxFile: path.len() as u32,
        lpstrTitle: title,
        lpstrFilter: filter,
        nFilterIndex: 1,
        Flags: OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST | OFN_FILEMUSTEXIST | OFN_DONTADDTORECENT,
        ..Default::default()
    };
    // SAFETY: GetOpenFileNameW uses this live, bounded UTF-16 buffer only during the call.
    if unsafe { GetOpenFileNameW(&mut spec) } == 0 {
        if unsafe { CommDlgExtendedError() } == 0 {
            return Ok(None);
        }
        return Err("无法打开文件选择窗口".into());
    }
    let len = path.iter().position(|v| *v == 0).unwrap_or(path.len());
    let file = PathBuf::from(OsString::from_wide(&path[..len]));
    if document {
        use std::io::Read;
        let ext = file
            .extension()
            .and_then(|v| v.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        if !matches!(ext.as_str(), "md" | "txt" | "rst" | "csv") {
            return Err("请选择 UTF-8 文本文件".into());
        }
        let mut text = String::new();
        std::fs::File::open(&file)
            .and_then(|f| f.take(1048577).read_to_string(&mut text))
            .map_err(|_| "请检查文本编码")?;
        if text.trim().is_empty() || text.len() > 1048576 || text.chars().count() > 262144 {
            return Err("文件为空或超过 256K 字符".into());
        }
        return Ok(Some(
            serde_json::json!({"text":text.trim_start_matches('\u{feff}'),
            "title":file.file_name().unwrap().to_string_lossy()}),
        ));
    }
    read_import(&file, library).map(Some)
}

fn read_import(file: &std::path::Path, library: bool) -> Result<serde_json::Value, String> {
    use base64::{engine::general_purpose::STANDARD, Engine};
    use std::io::Read;
    let ext = file
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    let ok = if library {
        matches!(ext.as_str(), "json" | "zip")
    } else {
        matches!(ext.as_str(), "png" | "jpg" | "jpeg" | "gif" | "wav" | "mp4")
    };
    if !ok {
        return Err("不支持的文件格式".into());
    }
    let max = if library {
        32 * 1024 * 1024
    } else {
        8 * 1024 * 1024
    };
    let mut bytes = Vec::new();
    std::fs::File::open(file)
        .and_then(|f| f.take(max + 1).read_to_end(&mut bytes))
        .map_err(|_| "无法读取所选文件")?;
    if bytes.is_empty() || bytes.len() as u64 > max {
        return Err("文件为空或超出大小限制".into());
    }
    let data = STANDARD.encode(bytes);
    Ok(if library {
        serde_json::json!({"action":"import","filename":file.file_name().unwrap().to_string_lossy(),"data":data})
    } else {
        serde_json::json!({"action":"import","data_base64":data})
    })
}

// Only the native picker supplies a destination. The WebView cannot specify a path.
pub fn save_report(window: &tauri::Window, content: &str, jsonl: bool) -> Result<bool, String> {
    let mut path = vec![0u16; 32768];
    let (extension, default_ext, pattern) = if jsonl {
        ("jsonl", w!("jsonl"), w!("JSON Lines (*.jsonl)\0*.jsonl\0"))
    } else {
        ("md", w!("md"), w!("Markdown (*.md)\0*.md\0"))
    };
    put(&mut path, &format!("Miao-session.{extension}"));
    let mut spec = OPENFILENAMEW {
        lStructSize: std::mem::size_of::<OPENFILENAMEW>() as u32,
        hwndOwner: window.hwnd().map_err(|e| e.to_string())?.0,
        lpstrFile: path.as_mut_ptr(),
        nMaxFile: path.len() as u32,
        lpstrTitle: w!("导出 Miao 会话"),
        lpstrDefExt: default_ext,
        lpstrFilter: pattern,
        nFilterIndex: 1,
        Flags: OFN_OVERWRITEPROMPT | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST,
        ..Default::default()
    };
    // SAFETY: the owner window and path buffer live through this modal call.
    // Win32 writes at most nMaxFile UTF-16 units including the final NUL.
    if unsafe { GetSaveFileNameW(&mut spec) } == 0 {
        if unsafe { CommDlgExtendedError() } == 0 {
            return Ok(false);
        }
        return Err("无法打开保存窗口".into());
    }
    let len = path.iter().position(|&v| v == 0).unwrap_or(path.len());
    let target = PathBuf::from(OsString::from_wide(&path[..len]));
    save_to_path(target, extension, content)
}

fn save_to_path(target: PathBuf, extension: &str, content: &str) -> Result<bool, String> {
    if !target
        .extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case(extension))
    {
        return Err(format!("导出文件请使用 .{extension} 扩展名"));
    }
    std::fs::write(target, content).map_err(|e| e.to_string())?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn import_keeps_paths_private() {
        let file = std::env::temp_dir().join(format!("miao-sample-{}.json", std::process::id()));
        std::fs::write(&file, b"[]").unwrap();
        let result = read_import(&file, true).unwrap();
        assert_eq!(
            result["filename"],
            file.file_name().unwrap().to_str().unwrap()
        );
        assert_eq!(result["data"], "W10=");
        assert!(read_import(&file, false).is_err());
        std::fs::remove_file(file).unwrap();
    }
    #[test]
    fn folder_is_a_literal_argument() {
        let folder = std::path::Path::new(r"E:\project & demo\新建 (1)");
        let cmd = launcher(
            std::path::Path::new(r"C:\Miao"),
            WorkspaceTarget::Selected(folder.into()),
        );
        let args: Vec<_> = cmd.get_args().collect();
        assert_eq!(args.last().unwrap(), &folder.as_os_str());
        assert!(!args.contains(&std::ffi::OsStr::new("--cloud")));
        assert!(cmd
            .get_envs()
            .any(|(k, v)| k == "MIAO_DAEMON_TOKEN" && v.is_none()));
    }

    #[test]
    fn only_save_selected_format() {
        let base = std::env::temp_dir().join(format!("miao-report-{}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        let target = base.join("测试.MD");
        assert!(save_to_path(target.clone(), "jsonl", "wrong").is_err());
        assert!(!target.exists());
        assert_eq!(save_to_path(target.clone(), "md", "# 项目").unwrap(), true);
        assert_eq!(std::fs::read_to_string(&target).unwrap(), "# 项目");
        std::fs::remove_file(target).unwrap();
        std::fs::remove_dir(base).unwrap();
    }
}
