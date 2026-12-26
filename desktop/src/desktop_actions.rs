// Window handles, RuntimeIds and coordinates come only from the selected window.
// Tickets contain plain values. Never move a UIA interface across COM apartments.
use super::*;
use ::windows::Win32::{
    System::Ole::{
        SafeArrayDestroy, SafeArrayGetDim, SafeArrayGetElement, SafeArrayGetElemsize,
        SafeArrayGetLBound, SafeArrayGetUBound,
    },
    UI::Input::KeyboardAndMouse::{GetLastInputInfo, IsWindowEnabled, LASTINPUTINFO, VK_F9},
};
use std::sync::Mutex;

const VALID: Duration = Duration::from_secs(180);
const STALE: &str = "目标、布局或控件状态已经变化，请重新读取再判断";
const UNKNOWN: &str = "已尝试操作但未能核对结果，请先查看目标窗口，勿直接重试";

#[derive(Clone, Copy, PartialEq, Debug)]
pub(super) enum Reading {
    On,
    Off,
    Selected,
    Unselected,
    Expanded,
    Collapsed,
    Empty,
    Filled,
    Ready,
    Visible,
}

impl Reading {
    pub(super) fn name(self) -> &'static str {
        match self {
            Self::On => "on",
            Self::Off => "off",
            Self::Selected => "selected",
            Self::Unselected => "unselected",
            Self::Expanded => "expanded",
            Self::Collapsed => "collapsed",
            Self::Empty => "empty",
            Self::Filled => "filled",
            Self::Ready => "ready",
            Self::Visible => "visible",
        }
    }
    pub(super) fn action(self) -> Option<&'static str> {
        Some(match self {
            Self::On => "uncheck",
            Self::Off => "check",
            Self::Unselected => "select",
            Self::Collapsed => "expand",
            Self::Expanded => "collapse",
            Self::Empty => "fill",
            Self::Ready => "preview",
            Self::Selected | Self::Filled | Self::Visible => return None,
        })
    }
    fn intended(self) -> Self {
        match self {
            Self::On => Self::Off,
            Self::Off => Self::On,
            Self::Unselected | Self::Selected => Self::Selected,
            Self::Expanded => Self::Collapsed,
            Self::Empty | Self::Filled => Self::Filled,
            Self::Ready | Self::Visible => Self::Visible,
            Self::Collapsed => Self::Expanded,
        }
    }
    fn verb(self) -> &'static str {
        match self {
            Self::On => "取消勾选",
            Self::Off => "勾选",
            Self::Unselected | Self::Selected => "选中",
            Self::Expanded => "收起",
            Self::Collapsed => "展开",
            Self::Empty | Self::Filled => "填写",
            Self::Ready | Self::Visible => "点击",
        }
    }
}

#[derive(Clone, PartialEq)]
pub(super) struct Candidate {
    runtime: Vec<i32>,
    kind: UIA_CONTROLTYPE_ID,
    name: String,
    rect: RECT,
    pub(super) state: Reading,
}

unsafe fn runtime_id(el: &IUIAutomationElement) -> Option<Vec<i32>> {
    let id = el.GetRuntimeId().ok()?;
    if id.is_null() {
        return None;
    }
    let result = (|| {
        if SafeArrayGetDim(id) != 1 || SafeArrayGetElemsize(id) != 4 {
            return None;
        }
        let a = SafeArrayGetLBound(id, 1).ok()?;
        let b = SafeArrayGetUBound(id, 1).ok()?;
        if !(0..128).contains(&b.checked_sub(a)?) {
            return None;
        }
        (a..=b)
            .map(|i| {
                let mut v = 0_i32;
                SafeArrayGetElement(id, &i, (&mut v as *mut i32).cast()).ok()?;
                Some(v)
            })
            .collect()
    })();
    let _ = SafeArrayDestroy(id);
    result
}

enum Pattern {
    Box(IUIAutomationTogglePattern),
    Item(IUIAutomationSelectionItemPattern),
    Tree(IUIAutomationExpandCollapsePattern),
    Field(IUIAutomationValuePattern),
    Preview(IUIAutomationInvokePattern),
}
impl Pattern {
    #[allow(non_upper_case_globals)]
    unsafe fn get(el: &IUIAutomationElement, kind: UIA_CONTROLTYPE_ID) -> Option<Self> {
        match kind {
            UIA_EditControlTypeId => Some(Self::Field(
                el.GetCurrentPatternAs(UIA_ValuePatternId).ok()?,
            )),
            UIA_ButtonControlTypeId => Some(Self::Preview(
                el.GetCurrentPatternAs(UIA_InvokePatternId).ok()?,
            )),
            UIA_CheckBoxControlTypeId => {
                Some(Self::Box(el.GetCurrentPatternAs(UIA_TogglePatternId).ok()?))
            }
            UIA_ListItemControlTypeId | UIA_TabItemControlTypeId | UIA_RadioButtonControlTypeId => {
                Some(Self::Item(
                    el.GetCurrentPatternAs(UIA_SelectionItemPatternId).ok()?,
                ))
            }
            UIA_TreeItemControlTypeId => Some(Self::Tree(
                el.GetCurrentPatternAs(UIA_ExpandCollapsePatternId).ok()?,
            )),
            _ => None,
        }
    }
    #[allow(non_upper_case_globals)]
    unsafe fn state(&self) -> Option<Reading> {
        use Reading::*;
        match self {
            Self::Field(p) => {
                if p.CurrentIsReadOnly().ok()?.as_bool() {
                    return None;
                }
                Some(if p.CurrentValue().ok()?.is_empty() {
                    Empty
                } else {
                    Filled
                })
            }
            Self::Preview(_) => Some(Ready),
            Self::Box(p) => match p.CurrentToggleState().ok()? {
                ToggleState_Off => Some(Off),
                ToggleState_On => Some(On),
                _ => None,
            },
            Self::Item(p) => Some(if p.CurrentIsSelected().ok()?.as_bool() {
                Selected
            } else {
                Unselected
            }),
            Self::Tree(p) => match p.CurrentExpandCollapseState().ok()? {
                ExpandCollapseState_Collapsed => Some(Collapsed),
                ExpandCollapseState_Expanded => Some(Expanded),
                _ => None,
            },
        }
    }
    unsafe fn apply(&self, step: &Step) -> ::windows::core::Result<()> {
        match self {
            Self::Field(p) => p.SetValue(&::windows::core::BSTR::from(
                step.text.as_deref().expect("checked field"),
            )),
            Self::Preview(p) => p.Invoke(),
            Self::Box(p) => p.Toggle(),
            Self::Item(p) => p.Select(),
            Self::Tree(p) if step.control.state == Reading::Collapsed => p.Expand(),
            Self::Tree(p) => p.Collapse(),
        }
    }
}

pub(super) fn plain_field(name: &str) -> bool {
    matches!(
        name.to_ascii_lowercase().as_str(),
        "part number"
            | "drawing number"
            | "project code"
            | "panel code"
            | "report title"
            | "零件编号"
            | "图纸编号"
            | "项目编号"
            | "项目代号"
            | "面板编号"
            | "报告标题"
    )
}

fn preview_button(name: &str) -> bool {
    matches!(
        name.to_ascii_lowercase().as_str(),
        "preview" | "show preview" | "预览" | "显示预览"
    )
}

fn plain_text(value: &str) -> bool {
    let n = value.chars().count();
    let folded = value.to_ascii_lowercase();
    let is_letter = |c: char| c.is_ascii_alphanumeric() || matches!(c, '\u{3400}'..='\u{9fff}');
    (1..=80).contains(&n)
        && value.chars().next().is_some_and(is_letter)
        && value.trim() == value
        && value
            .chars()
            .all(|c| is_letter(c) || matches!(c, ' ' | '-' | '_' | '.' | '(' | ')'))
        && ![
            "sk-",
            "as_sk_",
            "aiza",
            "aq.",
            "ghp_",
            "github_pat_",
            "bearer ",
            "akia",
        ]
        .iter()
        .any(|prefix| folded.starts_with(prefix))
}

fn usable_name(name: &str) -> bool {
    let folded = name.to_lowercase();
    !name.trim().is_empty()
        && ![
            "删除",
            "移除",
            "付款",
            "支付",
            "转账",
            "登录",
            "密码",
            "授权",
            "同意",
            "安全",
            "隐私",
            "发送",
            "上传",
            "提交",
            "购买",
            "delete",
            "remove",
            "password",
            "sign in",
            "log in",
            "payment",
            "purchase",
            "permission",
            "security",
            "privacy",
            "send",
            "submit",
            "upload",
            "i agree",
        ]
        .iter()
        .any(|s| folded.contains(s))
}

pub(super) unsafe fn identify(
    el: &IUIAutomationElement,
    kind: UIA_CONTROLTYPE_ID,
    name: &str,
    rect: RECT,
    enabled: bool,
) -> Option<Candidate> {
    if !enabled
        || !usable_name(name)
        || kind == UIA_EditControlTypeId && !plain_field(name)
        || kind == UIA_ButtonControlTypeId && !preview_button(name)
    {
        return None;
    }
    let state = Pattern::get(el, kind)?.state()?;
    if el.CurrentName().ok()?.to_string() != name {
        return None;
    }
    Some(Candidate {
        runtime: runtime_id(el)?,
        kind,
        name: name.to_owned(),
        rect,
        state,
    })
}

impl Observation {
    pub(super) fn allows(&self, c: &Candidate) -> bool {
        !self.blocked
            && !self.truncated
            && self
                .nodes
                .iter()
                .filter(|n| n.name == c.name && Some(n.role) == role(c.kind).map(|v| v.0))
                .count()
                == 1
    }
    fn locate(&self, expected: &Candidate) -> Option<&IUIAutomationElement> {
        if !self.allows(expected) {
            return None;
        }
        self.nodes
            .iter()
            .find(|n| n.candidate.as_ref() == Some(expected))
            .map(|n| &n.element)
    }
}

struct Step {
    id: usize,
    control: Candidate,
    text: Option<String>,
}

struct Permit {
    token: String,
    target: Target,
    options: Vec<(usize, Candidate)>,
    issued: Instant,
}
static PERMIT: Mutex<Option<Permit>> = Mutex::new(None);

pub(crate) fn forget() {
    if let Ok(mut slot) = PERMIT.lock() {
        *slot = None
    }
}

pub(super) fn issue(t: &Target, options: Vec<(usize, Candidate)>) -> Result<Option<String>> {
    let mut slot = PERMIT.lock().map_err(|_| STALE)?;
    *slot = None;
    check()?;
    if options.is_empty() {
        return Ok(None);
    }
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(|_| UNAVAILABLE)?;
    let token = format!("{:032x}", u128::from_be_bytes(bytes));
    *slot = Some(Permit {
        token: token.clone(),
        target: t.clone(),
        options,
        issued: Instant::now(),
    });
    Ok(Some(token))
}

impl Permit {
    fn take(token: &str) -> Result<Self> {
        let mut slot = PERMIT.lock().map_err(|_| STALE)?;
        if slot.as_ref().is_none_or(|p| p.token != token) {
            return Err(STALE);
        }
        slot.take()
            .filter(|p| p.issued.elapsed() < VALID)
            .ok_or(STALE)
    }
    fn plan(&self, steps: &[Value]) -> Result<Vec<Step>> {
        if !(1..=5).contains(&steps.len()) {
            return Err(STALE);
        }
        let mut plan: Vec<Step> = Vec::new();
        for (index, row) in steps.iter().enumerate() {
            let id = row["id"].as_u64().ok_or(STALE)? as usize;
            let choice = self.options.iter().find(|x| x.0 == id).ok_or(STALE)?;
            let state = choice.1.state;
            let fill = state == Reading::Empty;
            if row
                .as_object()
                .is_none_or(|o| o.len() != if fill { 3 } else { 2 })
                || row["action"].as_str().ok_or(STALE)? != state.action().ok_or(STALE)?
                || plan.iter().any(|s| s.id == id)
                || state == Reading::Ready
                    && (index + 1 != steps.len() || !plan.last().is_some_and(|p| p.text.is_some()))
            {
                return Err(STALE);
            }
            let text = if fill {
                let value = row["value"]
                    .as_str()
                    .filter(|v| plain_text(v))
                    .ok_or(STALE)?;
                Some(value.to_owned())
            } else {
                None
            };
            plan.push(Step {
                id,
                control: choice.1.clone(),
                text,
            });
        }
        Ok(plan)
    }
}

fn receipt(status: &str, note: &str, rows: Vec<Value>) -> Value {
    json!({"status":status,"note":note,"results":rows})
}

fn consent(owner: isize, t: &Target, plan: &[Step]) -> bool {
    let mut text = format!(
        "仅允许以下一次操作序列？\n\n窗口「{}」\n进程 {} · {}\n\n",
        label(&t.title),
        t.pid,
        label(&t.class)
    );
    for (i, step) in plan.iter().enumerate() {
        let c = &step.control;
        let (kind, _) = role(c.kind).unwrap();
        text.push_str(&format!(
            "{}. {}{}「{}」{}\n",
            i + 1,
            c.state.verb(),
            kind,
            c.name,
            step.text
                .as_ref()
                .map(|s| format!("  ← 「{s}」"))
                .unwrap_or_default()
        ));
    }
    text.push_str("\n操作后将重新读取同一窗口的控件，不取画面。选择会替代原选择。填写和预览可能触发应用自身的行为或联网，请核对目标和内容。\n移动鼠标、按键或按 Ctrl + Alt + F9 可阻止后续步骤。已派发的步骤无法撤销。");
    unsafe {
        MessageBoxW(
            Some(HWND(owner as _)),
            &HSTRING::from(text),
            w!("Miao · 核对桌面操作"),
            MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND,
        ) == IDYES
    }
}

unsafe fn last_input() -> Option<u32> {
    let mut i = LASTINPUTINFO {
        cbSize: std::mem::size_of::<LASTINPUTINFO>() as _,
        ..Default::default()
    };
    GetLastInputInfo(&mut i).as_bool().then_some(i.dwTime)
}

pub(crate) fn execute(owner: isize, token: String, steps: Vec<Value>) -> Value {
    authorize(&token, &steps, |target, items| {
        consent(owner, target, items)
    })
}
fn authorize(
    token: &str,
    steps: &[Value],
    approve: impl FnOnce(&Target, &[Step]) -> bool,
) -> Value {
    let stale = || {
        if check().is_err() {
            receipt("stopped", "已停止，本次没有执行", vec![])
        } else {
            receipt("stale", STALE, vec![])
        }
    };
    let Ok(permit) = Permit::take(token) else {
        return stale();
    };
    let Ok(plan) = permit.plan(steps) else {
        return stale();
    };
    unsafe {
        let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }
    if permit.target.recheck().is_err() {
        return stale();
    }
    if !approve(&permit.target, &plan) {
        return receipt("cancelled", "未批准操作", vec![]);
    }
    if check().is_err() {
        return receipt("stopped", "已停止，本次没有执行", vec![]);
    }
    // No UIA objects survive a pick, consent dialog or apartment change.
    thread::spawn(move || unsafe {
        let Some(start) = last_input() else {
            return receipt("stopped", "无法检查人工接管", vec![]);
        };
        if RegisterHotKey(
            None,
            2,
            MOD_ALT | MOD_CONTROL | MOD_NOREPEAT,
            VK_F9.0 as u32,
        )
        .is_err()
        {
            return receipt("stopped", "停止热键不可用，本次没有执行", vec![]);
        }
        let mut result = dispatch(&permit, &plan, || {
            let mut msg = MSG::default();
            PeekMessageW(&mut msg, None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE).as_bool()
                || last_input() != Some(start)
        });
        // A refresh is never a retry. It returns a fresh control-only snapshot and
        // new nonce for a *separate* decision, bound to the same unmodified window.
        if last_input() == Some(start) {
            refresh(&mut result, &permit.target)
        }
        let _ = UnregisterHotKey(None, 2);
        result
    })
    .join()
    .unwrap_or_else(|_| receipt("uncertain", UNKNOWN, vec![]))
}

fn refresh(result: &mut Value, target: &Target) {
    if matches!(
        result["status"].as_str(),
        Some("completed" | "stale" | "uncertain")
    ) && target.recheck().is_ok()
    {
        if let Ok(fresh) = observe(target, false) {
            result["refreshed"] = fresh;
        }
    }
}

impl Step {
    unsafe fn matches_text(&self, tree: &Observation) -> bool {
        let Some(text) = self.text.as_deref() else {
            return false;
        };
        let mut filled = self.control.clone();
        filled.state = Reading::Filled;
        let Some(el) = tree.locate(&filled) else {
            return false;
        };
        let Some(Pattern::Field(value)) = Pattern::get(el, filled.kind) else {
            return false;
        };
        value
            .CurrentValue()
            .is_ok_and(|actual| actual.to_string() == text)
    }
}

fn dispatch(permit: &Permit, plan: &[Step], takeover: impl FnMut() -> bool) -> Value {
    unsafe {
        let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        if RoInitialize(RO_INIT_MULTITHREADED).is_err() {
            return receipt("stale", UNAVAILABLE, vec![]);
        }
        let value = run(permit, plan, takeover);
        RoUninitialize();
        value
    }
}

unsafe fn run(permit: &Permit, plan: &[Step], mut takeover: impl FnMut() -> bool) -> Value {
    let t = &permit.target;
    let mut rows = vec![];
    let mut stopped = || check().is_err() || takeover();
    for (index, step) in plan.iter().enumerate() {
        let id = step.id;
        let c = &step.control;
        let row = |state: &str, after: Option<Reading>| {
            json!({
                "id":id,"action":c.state.action(),"state":state,"before":c.state.name(),"after":after.map(|s|s.name())
            })
        };
        if stopped() {
            return receipt("stopped", "用户已接管，剩余操作未执行", rows);
        }
        let previous = (c.state == Reading::Ready).then(|| &plan[index - 1]);
        let marker = || previous.and_then(|s| s.text.clone());
        let current = scan_marker(t, marker()).ok();
        if let Some(input) = previous {
            if !current
                .as_ref()
                .is_some_and(|tree| tree.observed.is_none() && input.matches_text(tree))
            {
                rows.push(row("stale", None));
                return receipt("stale", "输入已变化或预览结果已存在，未点击", rows);
            }
        }
        let resolved = current.as_ref().and_then(|tree| tree.locate(c));
        let pat = resolved.and_then(|el| Pattern::get(el, c.kind));
        let ready = pat.filter(|p| {
            p.state() == Some(c.state)
                && permit.issued.elapsed() < VALID
                && t.recheck().is_ok()
                && IsWindowEnabled(t.hwnd()).as_bool()
                && GetLastActivePopup(t.hwnd()) == t.hwnd()
                && resolved.is_some_and(|e| {
                    e.CurrentIsEnabled().is_ok_and(|v| v.as_bool())
                        && e.CurrentIsOffscreen().is_ok_and(|v| !v.as_bool())
                        && e.CurrentIsPassword().is_ok_and(|v| !v.as_bool())
                        && e.CurrentName().is_ok_and(|v| v.to_string() == c.name)
                        && e.CurrentBoundingRectangle().is_ok_and(|v| v == c.rect)
                        && e.CurrentControlType().is_ok_and(|v| v == c.kind)
                        && runtime_id(e).as_ref() == Some(&c.runtime)
                })
        });
        if stopped() {
            return receipt("stopped", "用户已接管，剩余操作未执行", rows);
        }
        let Some(pattern) = ready else {
            rows.push(row("stale", None));
            return receipt("stale", STALE, rows);
        };
        if pattern.apply(step).is_err() {
            rows.push(row("uncertain", None));
            return receipt("uncertain", UNKNOWN, rows);
        }
        let mut expected = c.clone();
        expected.state = c.state.intended();
        let start = Instant::now();
        let mut verified = false;
        // Re-read the selected window, not an optimistic state from the pattern object.
        while start.elapsed() < Duration::from_millis(1500) {
            if check().is_err() {
                break;
            }
            thread::sleep(Duration::from_millis(35));
            let Ok(latest) = Target::inspect(t.hwnd()) else {
                break;
            };
            if c.kind == UIA_TabItemControlTypeId {
                // A tab selection may change the title. Further steps still require the original one.
                let mut compare = latest.clone();
                compare.title = t.title.clone();
                if compare != *t {
                    break;
                }
                if latest.title != t.title && !latest.title.contains(&c.name) {
                    continue;
                }
            } else if latest != *t {
                break;
            }
            if scan_marker(&latest, marker()).is_ok_and(|obs| {
                if let Some(input) = previous {
                    obs.observed.is_some() && input.matches_text(&obs)
                } else if step.text.is_some() {
                    step.matches_text(&obs)
                } else {
                    obs.locate(&expected).is_some()
                }
            }) {
                verified = true;
                break;
            }
        }
        if !verified {
            rows.push(row("uncertain", None));
            return receipt("uncertain", UNKNOWN, rows);
        }
        rows.push(row("verified", Some(expected.state)));
        if c.kind == UIA_TabItemControlTypeId && index + 1 < plan.len() {
            return receipt("stale", "标签页已切换，其余操作需重新读取并核对", rows);
        }
    }
    receipt("completed", "已逐项核对控件状态", rows)
}

#[cfg(test)]
mod tests {
    include!("desktop_action_tests.rs");
}
