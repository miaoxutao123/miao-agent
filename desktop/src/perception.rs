//! One foreground-window observation. Only the native picker can choose a target.
use serde_json::Value;
use std::sync::atomic::{AtomicU8, Ordering};

const IDLE: u8 = 0;
const WAITING: u8 = 1;
const STOPPED: u8 = 2;
static STATE: AtomicU8 = AtomicU8::new(IDLE);

#[tauri::command]
pub fn stop_perception() {
    let _ = STATE.compare_exchange(WAITING, STOPPED, Ordering::SeqCst, Ordering::SeqCst);
    #[cfg(windows)]
    native::actions::forget();
}

#[tauri::command]
pub async fn perceive_window(window: tauri::Window, pixels: bool) -> Result<Value, String> {
    #[cfg(not(windows))]
    return Err("原生窗口感知仅支持 Windows".into());
    #[cfg(windows)]
    {
        let owner = window.hwnd().map_err(|_| "无法获取工作台窗口")?.0 as isize;
        STATE
            .compare_exchange(IDLE, WAITING, Ordering::SeqCst, Ordering::SeqCst)
            .map_err(|_| "已有一次读取正在结束")?;
        native::actions::forget();
        let result =
            tauri::async_runtime::spawn_blocking(move || native::once(owner, pixels)).await;
        if STATE.swap(IDLE, Ordering::SeqCst) == STOPPED {
            native::actions::forget();
            return Ok(Value::Null);
        }
        result
            .map_err(|_| "未能完成窗口读取")?
            .map_err(String::from)
    }
}

#[tauri::command]
pub async fn execute_desktop(
    window: tauri::Window,
    ticket: String,
    steps: Vec<Value>,
) -> Result<Value, String> {
    #[cfg(not(windows))]
    return Err("原生桌面操作仅支持 Windows".into());
    #[cfg(windows)]
    {
        let owner = window.hwnd().map_err(|_| "无法获取工作台窗口")?.0 as isize;
        STATE
            .compare_exchange(IDLE, WAITING, Ordering::SeqCst, Ordering::SeqCst)
            .map_err(|_| "已有窗口任务正在进行")?;
        let result = tauri::async_runtime::spawn_blocking(move || {
            native::actions::execute(owner, ticket, steps)
        })
        .await;
        STATE.store(IDLE, Ordering::SeqCst);
        result.map_err(|_| "执行结果未知，请重新读取窗口，勿重复提交".to_string())
    }
}

#[cfg(windows)]
mod native {
    use super::{Ordering, Value, STATE, STOPPED};
    use ::windows::{
        core::{w, BOOL, HSTRING},
        Win32::{
            Foundation::{CloseHandle, FILETIME, HWND, RECT},
            System::{
                Com::{CoCreateInstance, CLSCTX_INPROC_SERVER},
                Threading::{GetProcessTimes, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION},
                WinRT::{RoInitialize, RoUninitialize, RO_INIT_MULTITHREADED},
            },
            UI::{
                Accessibility::*,
                HiDpi::{
                    GetDpiForWindow, SetThreadDpiAwarenessContext,
                    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
                },
                Input::KeyboardAndMouse::{
                    RegisterHotKey, UnregisterHotKey, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, VK_F8,
                },
                WindowsAndMessaging::*,
            },
        },
    };
    use serde_json::json;
    use std::{
        thread,
        time::{Duration, Instant},
    };

    type Result<T> = std::result::Result<T, &'static str>;
    const MOVED: &str = "窗口已变化或无法确认身份，请重新选择";
    const CANCELLED: &str = "已停止本次读取";
    const UNAVAILABLE: &str = "目标未提供可读的 Windows 控件树";
    const MAX_NODES: usize = 320;

    fn check() -> Result<()> {
        if STATE.load(Ordering::SeqCst) == STOPPED {
            Err(CANCELLED)
        } else {
            Ok(())
        }
    }

    // Only the selected HWND is inspected. Never enumerate desktop titles or take
    // a screen-wide frame. A replaced process or a moved window invalidates the result.
    #[derive(PartialEq, Clone)]
    struct Target {
        handle: isize,
        pid: u32,
        tid: u32,
        created: FILETIME,
        title: String,
        class: String,
        bounds: RECT,
        dpi: u32,
    }

    impl Target {
        fn hwnd(&self) -> HWND {
            HWND(self.handle as _)
        }

        fn inspect(hwnd: HWND) -> Result<Self> {
            unsafe {
                if hwnd.is_invalid()
                    || hwnd == GetDesktopWindow()
                    || hwnd == GetShellWindow()
                    || GetAncestor(hwnd, GA_ROOT) != hwnd
                    || !IsWindowVisible(hwnd).as_bool()
                    || IsIconic(hwnd).as_bool()
                {
                    return Err("请选择一个可见的应用窗口");
                }
                let mut buf = [0u16; 512];
                let n = GetClassNameW(hwnd, &mut buf) as usize;
                let class = String::from_utf16_lossy(&buf[..n]);
                if matches!(
                    class.as_str(),
                    "" | "Progman" | "WorkerW" | "Shell_TrayWnd" | "Shell_SecondaryTrayWnd"
                ) {
                    return Err("请选择单个应用窗口");
                }
                let n = GetWindowTextW(hwnd, &mut buf) as usize;
                let title = String::from_utf16_lossy(&buf[..n]);
                let mut pid = 0;
                let tid = GetWindowThreadProcessId(hwnd, Some(&mut pid));
                let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid)
                    .map_err(|_| "无权核对目标进程")?;
                let mut created = FILETIME::default();
                let mut end = FILETIME::default();
                let mut kernel = FILETIME::default();
                let mut user = FILETIME::default();
                let times =
                    GetProcessTimes(process, &mut created, &mut end, &mut kernel, &mut user);
                let _ = CloseHandle(process);
                times.map_err(|_| MOVED)?;
                let mut bounds = RECT::default();
                GetWindowRect(hwnd, &mut bounds).map_err(|_| MOVED)?;
                let dpi = GetDpiForWindow(hwnd);
                if dpi == 0 || bounds.left >= bounds.right || bounds.top >= bounds.bottom {
                    return Err(MOVED);
                }
                Ok(Self {
                    handle: hwnd.0 as _,
                    pid,
                    tid,
                    created,
                    title,
                    class,
                    bounds,
                    dpi,
                })
            }
        }

        fn recheck(&self) -> Result<()> {
            check()?;
            if &Self::inspect(self.hwnd())? != self {
                return Err(MOVED);
            }
            Ok(())
        }
    }

    fn pick() -> Result<Target> {
        unsafe {
            RegisterHotKey(
                None,
                1,
                MOD_ALT | MOD_CONTROL | MOD_NOREPEAT,
                VK_F8.0 as u32,
            )
            .map_err(|_| "Ctrl + Alt + F8 已被占用，请释放此组合键后再试")?;
            let start = Instant::now();
            let mut msg = MSG::default();
            let target = loop {
                if check().is_err() {
                    break Err(CANCELLED);
                }
                if start.elapsed() >= Duration::from_secs(30) {
                    break Err("选择已超时，请重新开始");
                }
                if PeekMessageW(&mut msg, None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE).as_bool()
                    && msg.wParam.0 == 1
                {
                    let hwnd = GetForegroundWindow();
                    let mut pid = 0;
                    GetWindowThreadProcessId(hwnd, Some(&mut pid));
                    if pid == std::process::id() {
                        break Err("请先切换到需要查看的其他应用");
                    }
                    break Target::inspect(hwnd);
                }
                thread::sleep(Duration::from_millis(25));
            };
            let _ = UnregisterHotKey(None, 1);
            target
        }
    }

    fn label(s: &str) -> String {
        s.chars()
            .filter(|c| {
                !c.is_control() && !matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
            })
            .take(80)
            .collect()
    }

    fn confirm(owner: isize, t: &Target, pixels: bool) -> bool {
        let mode = if pixels {
            "读取控件并取得一帧窗口画面。画面可能含私人信息。"
        } else {
            "仅读取可见控件、名称和位置。不抓取画面。"
        };
        let prompt=format!("允许 Miao 本次查看这个窗口吗？\n\n应用窗口「{}」\n进程 {}  ·  {}\n\n{}\n本次不发送给模型，不执行操作。后续操作需另行确认。",
            label(&t.title), t.pid, label(&t.class), mode);
        unsafe {
            MessageBoxW(
                Some(HWND(owner as _)),
                &HSTRING::from(&prompt),
                w!("Miao · 单次窗口授权"),
                MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND,
            ) == IDYES
        }
    }

    pub fn once(owner: isize, pixels: bool) -> Result<Value> {
        // Hotkey registration, consent and the UIA client have separate lifetimes.
        // The MTA thread never owns any windows.
        let target = thread::spawn(|| {
            unsafe {
                let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            }
            pick()
        })
        .join()
        .map_err(|_| MOVED)??;
        check()?;
        if !confirm(owner, &target, pixels) {
            return Ok(Value::Null);
        }
        thread::spawn(move || observe(&target, pixels))
            .join()
            .map_err(|_| UNAVAILABLE)?
    }

    fn observe(t: &Target, pixels: bool) -> Result<Value> {
        unsafe {
            let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            RoInitialize(RO_INIT_MULTITHREADED).map_err(|_| UNAVAILABLE)?;
            let answer = read_window(t, pixels);
            RoUninitialize();
            answer
        }
    }

    #[allow(non_upper_case_globals)]
    fn role(id: UIA_CONTROLTYPE_ID) -> Option<(&'static str, bool)> {
        Some(match id {
            UIA_ButtonControlTypeId | UIA_SplitButtonControlTypeId => ("按钮", true),
            UIA_CheckBoxControlTypeId => ("复选框", true),
            UIA_RadioButtonControlTypeId => ("单选按钮", true),
            UIA_MenuItemControlTypeId => ("菜单项", true),
            UIA_TabItemControlTypeId => ("标签页", true),
            UIA_TreeItemControlTypeId => ("树节点", true),
            UIA_ListItemControlTypeId => ("列表项", true),
            UIA_HyperlinkControlTypeId => ("链接", true),
            UIA_ToolBarControlTypeId => ("工具栏", true),
            UIA_GroupControlTypeId => ("分组", true),
            UIA_EditControlTypeId => ("输入框", false),
            UIA_ComboBoxControlTypeId => ("下拉框", false),
            UIA_SliderControlTypeId => ("滑块", false),
            UIA_ListControlTypeId => ("列表", false),
            UIA_DocumentControlTypeId => ("文档", false),
            UIA_ImageControlTypeId => ("图像", false),
            _ => return None,
        })
    }

    struct Node {
        name: String,
        role: &'static str,
        bounds: RECT,
        enabled: bool,
        parent: Option<usize>,
        candidate: Option<actions::Candidate>,
        element: IUIAutomationElement,
    }

    fn clipped(r: RECT, frame: RECT) -> Option<[i32; 4]> {
        let x = r.left.max(frame.left);
        let y = r.top.max(frame.top);
        let w = r.right.min(frame.right) - x;
        let h = r.bottom.min(frame.bottom) - y;
        (w > 0 && h > 0).then_some([x - frame.left, y - frame.top, w, h])
    }

    struct Observation {
        walker: IUIAutomationTreeWalker,
        cache: IUIAutomationCacheRequest,
        start: Instant,
        visited: usize,
        blocked: bool,
        truncated: bool,
        nodes: Vec<Node>,
        // Only retain a text node when it matches the exact preview bound to this transaction.
        marker: Option<String>,
        observed: Option<String>,
    }

    impl Observation {
        unsafe fn walk(
            &mut self,
            root: &IUIAutomationElement,
            depth: u32,
            parent: Option<usize>,
        ) -> Result<()> {
            check()?;
            let mut next = self
                .walker
                .GetFirstChildElementBuildCache(root, &self.cache);
            loop {
                let child = match next {
                    Ok(c) => c,
                    Err(e) => {
                        // UIA returns a null COM interface at the end of the sibling chain.
                        if e.code().is_err() {
                            self.truncated = true;
                        }
                        return Ok(());
                    }
                };
                check()?;
                if self.visited >= MAX_NODES
                    || depth >= 20
                    || self.start.elapsed() > Duration::from_secs(6)
                {
                    self.truncated = true;
                    return Ok(());
                }
                self.visited += 1;
                if child.CachedIsPassword().unwrap_or(BOOL(1)).as_bool() {
                    self.blocked = true;
                } else if !child.CachedIsOffscreen().unwrap_or(BOOL(1)).as_bool() {
                    let kind = child.CachedControlType().map_err(|_| UNAVAILABLE)?;
                    if kind == UIA_TextControlTypeId {
                        if let Some(marker) = &self.marker {
                            if let Ok(name) = child.CurrentName() {
                                let text = name.to_string();
                                if text
                                    .strip_prefix("Preview: ")
                                    .or_else(|| text.strip_prefix("预览："))
                                    == Some(marker.as_str())
                                {
                                    self.observed = Some(text);
                                }
                            }
                        }
                    }
                    let mut group = parent;
                    if let Some((role, read_name)) = role(kind) {
                        let bounds = child.CachedBoundingRectangle().map_err(|_| UNAVAILABLE)?;
                        let name = if kind == UIA_EditControlTypeId {
                            // Do not expose arbitrary edit captions or field values to the WebView.
                            let raw = child.CurrentName().unwrap_or_default().to_string();
                            if actions::plain_field(&raw) {
                                raw
                            } else {
                                String::new()
                            }
                        } else if read_name {
                            label(&child.CurrentName().unwrap_or_default().to_string())
                        } else {
                            String::new()
                        };
                        let enabled = child.CachedIsEnabled().is_ok_and(|v| v.as_bool());
                        group = Some(self.nodes.len());
                        let candidate = actions::identify(&child, kind, &name, bounds, enabled);
                        self.nodes.push(Node {
                            candidate,
                            element: child.clone(),
                            name,
                            role,
                            bounds,
                            enabled,
                            parent,
                        });
                    }
                    if kind != UIA_EditControlTypeId && kind != UIA_ComboBoxControlTypeId {
                        self.walk(&child, depth + 1, group)?;
                    }
                }
                if self.truncated {
                    return Ok(());
                }
                next = self
                    .walker
                    .GetNextSiblingElementBuildCache(&child, &self.cache);
            }
        }
    }

    unsafe fn scan(t: &Target) -> Result<Observation> {
        scan_marker(t, None)
    }

    unsafe fn scan_marker(t: &Target, marker: Option<String>) -> Result<Observation> {
        t.recheck()?;
        let start = Instant::now();
        let client: IUIAutomation2 = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)
            .map_err(|_| UNAVAILABLE)?;
        client.SetConnectionTimeout(1000).map_err(|_| UNAVAILABLE)?;
        client
            .SetTransactionTimeout(1000)
            .map_err(|_| UNAVAILABLE)?;
        let root = client
            .ElementFromHandle(t.hwnd())
            .map_err(|_| UNAVAILABLE)?;
        let cache = client.CreateCacheRequest().map_err(|_| UNAVAILABLE)?;
        for id in [
            UIA_ControlTypePropertyId,
            UIA_IsPasswordPropertyId,
            UIA_IsOffscreenPropertyId,
            UIA_IsEnabledPropertyId,
            UIA_BoundingRectanglePropertyId,
        ] {
            cache.AddProperty(id).map_err(|_| UNAVAILABLE)?;
        }
        let mut tree = Observation {
            walker: client.ControlViewWalker().map_err(|_| UNAVAILABLE)?,
            cache,
            start,
            visited: 0,
            blocked: false,
            truncated: false,
            nodes: vec![],
            marker,
            observed: None,
        };
        tree.walk(&root, 0, None)?;
        t.recheck()?;
        Ok(tree)
    }

    unsafe fn read_window(t: &Target, pixels: bool) -> Result<Value> {
        let tree = scan(t)?;
        let start = tree.start;
        let mut frame = t.bounds;
        let mut preview = None;
        let mut note = None;
        if pixels {
            if tree.blocked || tree.truncated {
                note = Some("发现受保护的控件或控件树不完整，本次未取画面");
            } else {
                match crate::window_frame::snapshot(t.hwnd(), &t.bounds, check) {
                    Ok((data, rect)) => {
                        preview = Some(data);
                        frame = rect;
                    }
                    Err(msg) => note = Some(msg),
                }
            }
        }
        t.recheck()?;
        let mut options = Vec::new();
        let may_fill = tree.nodes.iter().any(|n| {
            clipped(n.bounds, frame).is_some()
                && n.candidate
                    .as_ref()
                    .is_some_and(|c| c.state == actions::Reading::Empty && tree.allows(c))
        });
        let controls:Vec<_>=tree.nodes.iter().enumerate().filter_map(|(id,n)| {
            let rect=clipped(n.bounds,frame)?;
            let mut item=json!({"id":id,"parent":n.parent,"role":n.role,"name":n.name,"enabled":n.enabled,"rect":rect});
            if let Some(c)=&n.candidate{
                item["state"]=json!(c.state.name());
                if tree.allows(c) {
                    if let Some(action)=c.state.action().filter(|&action|action!="preview" || may_fill){
                        item["action"]=json!(action);
                        options.push((id,c.clone()));
                    }
                }
            }
            Some(item)
        }).collect();
        let ticket = actions::issue(t, options)?;
        Ok(
            json!({"ticket":ticket,"width":frame.right-frame.left,"height":frame.bottom-frame.top,"dpi":t.dpi,
            "controls":controls,"truncated":tree.truncated,"protected":tree.blocked,"preview":preview,
            "note":note,"elapsed_ms":start.elapsed().as_millis()}),
        )
    }
    pub(super) mod actions {
        include!("desktop_actions.rs");
    }
    #[cfg(test)]
    mod tests {
        include!("perception_tests.rs");
    }
}
