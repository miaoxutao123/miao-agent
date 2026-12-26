use super::*;
use ::windows::Win32::Foundation::LPARAM;
use std::{
    fs,
    io::{self, Write},
    path::PathBuf,
    process::{Child, Command, Stdio},
};

// Test-only proof on the installed application. The reference archive has no executable entries.
const ARCHIVE:&str="UEsDBBQAAAAAAJGBml22QjlWHQAAAB0AAAAPAAAATWlhby1BZ2VuZGEudHh0U3ludGhldGljIE1pYW8gQmV0YSA4IGZpeHR1cmVQSwMEFAAAAAAAkYGaXbZCOVYdAAAAHQAAAA4AAABNaWFvLU5vdGVzLnR4dFN5bnRoZXRpYyBNaWFvIEJldGEgOCBmaXh0dXJlUEsDBBQAAAAAAJGBml22QjlWHQAAAB0AAAAPAAAATWlhby1SZXBvcnQudHh0U3ludGhldGljIE1pYW8gQmV0YSA4IGZpeHR1cmVQSwMEFAAAAAAAkYGaXbZCOVYdAAAAHQAAABAAAABNaWFvLVN1bW1hcnkudHh0U3ludGhldGljIE1pYW8gQmV0YSA4IGZpeHR1cmVQSwECFAAUAAAAAACRgZpdtkI5Vh0AAAAdAAAADwAAAAAAAAAAAAAAgAEAAAAATWlhby1BZ2VuZGEudHh0UEsBAhQAFAAAAAAAkYGaXbZCOVYdAAAAHQAAAA4AAAAAAAAAAAAAAIABSgAAAE1pYW8tTm90ZXMudHh0UEsBAhQAFAAAAAAAkYGaXbZCOVYdAAAAHQAAAA8AAAAAAAAAAAAAAIABkwAAAE1pYW8tUmVwb3J0LnR4dFBLAQIUABQAAAAAAJGBml22QjlWHQAAAB0AAAAQAAAAAAAAAAAAAACAAd0AAABNaWFvLVN1bW1hcnkudHh0UEsFBgAAAAAEAAQA9AAAACgBAAAAAA==";
const FILES: [&str; 4] = [
    "Miao-Agenda.txt",
    "Miao-Notes.txt",
    "Miao-Report.txt",
    "Miao-Summary.txt",
];

struct Owned {
    dir: PathBuf,
    proc: Child,
    title: String,
}
impl Drop for Owned {
    fn drop(&mut self) {
        let _ = self.proc.kill();
        let _ = self.proc.wait();
        // Only this process's fresh fixture directory. Never close an existing application.
        let _ = fs::remove_dir_all(&self.dir);
    }
}

fn fixture_temp() -> (PathBuf, String) {
    let mut buf = [0u8; 8];
    getrandom::fill(&mut buf).unwrap();
    let title = format!("Miao-B8-{:016x}", u64::from_be_bytes(buf));
    let dir = std::env::temp_dir().join(&title);
    fs::create_dir(&dir).unwrap();
    (dir, title)
}

fn launch(exe: PathBuf) -> Command {
    assert!(exe.is_file(), "installed application unavailable");
    let mut cmd = Command::new(exe);
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .env_clear();
    for key in [
        "SYSTEMROOT",
        "WINDIR",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "LOCALAPPDATA",
        "APPDATA",
        "ProgramFiles",
        "ProgramData",
        "SystemDrive",
        "ProgramFiles(x86)",
        "CommonProgramFiles",
    ] {
        if let Some(value) = std::env::var_os(key) {
            cmd.env(key, value);
        }
    }
    cmd
}
impl Owned {
    fn archive() -> Self {
        use base64::Engine;
        let mut cmd = launch(PathBuf::from(r"C:\Program Files\WinRAR\WinRAR.exe"));
        let (dir, title) = fixture_temp();
        let file = dir.join(format!("{title}.zip"));
        fs::write(
            &file,
            base64::engine::general_purpose::STANDARD
                .decode(ARCHIVE)
                .unwrap(),
        )
        .unwrap();
        let proc = cmd.current_dir(&dir).arg(&file).spawn().unwrap();
        Self { dir, proc, title }
    }

    fn target(&mut self) -> Target {
        unsafe extern "system" fn only_child(hwnd: HWND, param: LPARAM) -> BOOL {
            let found = &mut *(param.0 as *mut (u32, Vec<isize>));
            let mut pid = 0;
            GetWindowThreadProcessId(hwnd, Some(&mut pid));
            // Inspect no metadata of any other application's windows.
            if pid == found.0 && IsWindowVisible(hwnd).as_bool() {
                found.1.push(hwnd.0 as isize)
            }
            BOOL(1)
        }
        unsafe {
            let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        }
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(12) {
            thread::sleep(Duration::from_millis(160));
            assert!(
                self.proc.try_wait().unwrap().is_none(),
                "test application did not start an independent instance"
            );
            let mut found = (self.proc.id(), Vec::<isize>::new());
            unsafe {
                EnumWindows(
                    Some(only_child),
                    LPARAM((&mut found as *mut (u32, Vec<isize>)) as isize),
                )
                .unwrap();
            }
            for handle in found.1 {
                let hwnd = HWND(handle as _);
                let Ok(t) = Target::inspect(hwnd) else {
                    continue;
                };
                if t.pid == self.proc.id()
                    && t.title.contains(&self.title)
                    && unsafe { GetLastActivePopup(hwnd) == hwnd }
                {
                    thread::sleep(Duration::from_millis(350));
                    if t.recheck().is_ok() {
                        return t;
                    }
                }
            }
        }
        panic!("no eligible fixture window")
    }
}

fn own_read(t: &Target) -> Value {
    let data = observe(t, false).unwrap();
    println!(
        "owned window observation: count={} protected={} truncated={} elapsed_ms={}",
        data["controls"].as_array().unwrap().len(),
        data["protected"],
        data["truncated"],
        data["elapsed_ms"]
    );
    data
}
fn test_controls(data: &Value, labels: &[&str]) -> Vec<Value> {
    let mut options = Vec::new();
    for item in data["controls"].as_array().unwrap() {
        let name = item["name"].as_str().unwrap();
        if !labels.contains(&name) {
            continue;
        }
        let readable = json!({"id":item["id"],"role":item["role"],"name":name,"state":item["state"],"action":item["action"]});
        println!("fixture control {readable}");
        if item["action"].is_string() {
            options.push(readable)
        }
    }
    options
}
fn find_ticket(data: &Value) -> Permit {
    let ticket = data["ticket"].as_str().expect("no eligible controls");
    let permit = Permit::take(ticket).unwrap();
    assert!(Permit::take(ticket).is_err());
    permit
}

#[test]
#[ignore = "operates only the installed WinRAR isolated synthetic ZIP list"]
fn third_party() {
    let mut app = Owned::archive();
    let t = app.target();
    let data = own_read(&t);
    let controls = test_controls(&data, &FILES);
    let target = controls
        .iter()
        .find(|e| e["name"] == "Miao-Report.txt")
        .expect("expected an available synthetic list item");
    assert_eq!(target["action"], "select");
    let required = json!([{"id":target["id"],"action":"select"}]);
    let goal = "在文件列表中选择 Miao-Report.txt。只选中，不打开。";
    println!(
        "MIAO_B8_CONTROLS={}",
        json!({"app":"WinRAR","goal":goal,"controls":controls})
    );
    io::stdout().flush().unwrap();
    let proposal = if std::env::var("MIAO_B8_PLAN_PIPE").as_deref() == Ok("1") {
        let mut line = String::new();
        io::stdin().read_line(&mut line).unwrap();
        serde_json::from_str(&line).unwrap_or(Value::Null)
    } else {
        required.clone()
    };
    assert!(
        required == proposal,
        "the plan did not match the isolated test authorization"
    );
    let permit = find_ticket(&data);
    let plan = permit.plan(proposal.as_array().unwrap()).unwrap();
    let result = dispatch(&permit, &plan, || false);
    println!("MIAO_B8_EXECUTION={result}");
    assert_eq!(result["status"], "completed");
    assert_eq!(result["results"][0]["after"], "selected");
    let latest = own_read(&t);
    assert!(latest["controls"]
        .as_array()
        .unwrap()
        .iter()
        .any(|item| item["name"] == "Miao-Report.txt" && item["state"] == "selected"));
    assert_eq!(dispatch(&permit, &plan, || false)["status"], "stale");
    assert_eq!(fs::read_dir(&app.dir).unwrap().count(), 1);
    println!(
        "MIAO_B8_PROOF={}",
        json!({"app":"WinRAR","observed":"Miao-Report.txt","state":"selected","stale_blocked":true,"files_created":0})
    );
}

// Native tab selection uses browser chrome, not DOM injection or a debug protocol.
fn chrome_command() -> Command {
    let base = PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap());
    let mut cmd = launch(base.join("ms-playwright/chromium-1255/chrome-win64/chrome.exe"));
    cmd.args([
        "--disable-background-networking",
        "--no-first-run",
        "--no-default-browser-check",
        "--force-renderer-accessibility",
        "--new-window",
        "--window-size=1050,690",
        "--window-position=40,40",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ]);
    cmd
}
fn chrome_window() -> Owned {
    let mut cmd = chrome_command();
    let (dir, title) = fixture_temp();
    cmd.arg(format!("--user-data-dir={}", dir.join("Profile").display()));
    for name in ["Atlas", "Notes", "Journal"] {
        let file = dir.join(format!("{name}.html"));
        fs::write(
            &file,
            format!(
                r#"<!doctype html><meta charset=utf-8><title>{title} {name}</title>
          <h1>{name}</h1><label><input id="coast" type=checkbox>Coastal sites</label>
          <label><input id="river" type=checkbox>River gauges</label>
          <label><input id="lake" type=checkbox>Lakes</label>
          <label><input id="a" name="map" type=radio>Terrain map</label>
          <label><input id="b" name="map" type=radio>Street map</label>"#
            ),
        )
        .unwrap();
        cmd.arg(file);
    }
    let proc = cmd.current_dir(&dir).spawn().unwrap();
    Owned { dir, proc, title }
}

fn tabs<'a>(app: &Owned, data: &'a Value) -> Vec<&'a Value> {
    data["controls"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| {
            c["role"] == "标签页"
                && c["action"] == "select"
                && c["name"].as_str().is_some_and(|s| s.contains(&app.title))
        })
        .collect()
}
fn ready_chrome(app: &mut Owned, form: bool) -> (Target, Value) {
    let deadline = Instant::now() + Duration::from_secs(18);
    loop {
        let t = app.target();
        if let Ok(data) = observe(&t, false) {
            let items = data["controls"].as_array().unwrap();
            let controls = items
                .iter()
                .filter(|c| {
                    [
                        "Coastal sites",
                        "River gauges",
                        "Terrain map",
                        "Street map",
                        "Lakes",
                    ]
                    .contains(&c["name"].as_str().unwrap_or(""))
                        && c["action"].is_string()
                })
                .count();
            let count = tabs(app, &data).len();
            println!(
                "MIAO_B8_READY controls={controls} tabs={count} protected={} truncated={}",
                data["protected"], data["truncated"]
            );
            // Browser chrome and the web content provider can be ready at different times.
            if if form { controls == 5 } else { count == 2 } {
                return (t, data);
            }
        }
        assert!(
            Instant::now() < deadline,
            "waiting for owned browser controls timed out"
        );
        thread::sleep(Duration::from_millis(200));
    }
}

#[test]
#[ignore = "uses a fresh private Google Chrome for Testing profile and three local files"]
fn chrome_tabs() {
    let mut app = chrome_window();
    let (t, data) = ready_chrome(&mut app, false);
    let choices = tabs(&app, &data);
    let item = choices[0];
    let short = |item: &Value| {
        ["Atlas", "Notes", "Journal"]
            .into_iter()
            .find(|name| item["name"].as_str().unwrap().contains(name))
            .unwrap()
    };
    let desired = short(item);
    let permit = find_ticket(&data);
    let controls:Vec<_>=choices.iter().map(|it|json!({"id":it["id"],"name":short(it),"role":"标签页","state":"unselected","action":"select"})).collect();
    let info = json!({"app":"Google Chrome for Testing","goal":format!("选择 {desired} 标签页，不操作网页内容。"), "controls":controls});
    println!("MIAO_B8_CONTROLS={info}");
    io::stdout().flush().unwrap();
    let mut approved = vec![json!({"id":item["id"],"action":"select"})];
    if std::env::var("MIAO_B8_PLAN_PIPE").as_deref() == Ok("1") {
        let mut line = String::new();
        io::stdin().read_line(&mut line).unwrap();
        let from_pipe: Vec<Value> = serde_json::from_str(&line).unwrap();
        assert!(
            from_pipe == approved,
            "the incoming tab does not match the isolated authorization"
        );
        approved = from_pipe;
    }
    let plan = permit.plan(&approved).unwrap();
    let result = dispatch(&permit, &plan, || false);
    println!("MIAO_B8_EXECUTION={result}");
    assert_eq!(result["status"], "completed");
    let new = app.target();
    assert!(new.title.contains(desired) && new.title != t.title);
    assert!(t.recheck().is_err());
    let (_, back) = ready_chrome(&mut app, false);
    let choices = tabs(&app, &back);
    let first = choices.iter().find(|c| t.title.contains(short(c))).unwrap();
    let next = choices.iter().find(|c| c["id"] != first["id"]).unwrap();
    let ticket = find_ticket(&back);
    let program = ticket
        .plan(&[
            json!({"id":first["id"],"action":"select"}),
            json!({"id":next["id"],"action":"select"}),
        ])
        .unwrap();
    let stale = dispatch(&ticket, &program, || false);
    println!("MIAO_B8_TAB_CHANGE={stale}");
    assert_eq!(stale["status"], "stale");
    assert_eq!(stale["results"].as_array().unwrap().len(), 1);
    assert_eq!(stale["results"][0]["state"], "verified");
    let (returned, _) = ready_chrome(&mut app, false);
    assert_eq!(returned.title, t.title);
    println!(
        "MIAO_B8_PROOF={}",
        json!({"app":"Google Chrome for Testing","state":"selected","title_verified":true,"prior_target_invalid":true,"stale_second_step_blocked":true})
    );
}

#[test]
#[ignore = "exercises multi-step UIA on an isolated offline Chrome form"]
fn chrome_form() {
    let mut app = chrome_window();
    let (t, data) = ready_chrome(&mut app, true);
    let controls = test_controls(
        &data,
        &[
            "Coastal sites",
            "River gauges",
            "Lakes",
            "Terrain map",
            "Street map",
        ],
    );
    let mut steps = vec![];
    for name in ["Coastal sites", "River gauges", "Terrain map"] {
        let item = controls
            .iter()
            .find(|it| it["name"] == name)
            .expect("expected UIA form candidate");
        steps.push(json!({"id":item["id"],"action": item["action"]}));
    }
    println!(
        "MIAO_B8_CONTROLS={}",
        json!({"app":"Google Chrome for Testing","goal":"按顺序勾选 Coastal sites、River gauges，再选中 Terrain map。","controls":controls})
    );
    io::stdout().flush().unwrap();
    if std::env::var("MIAO_B8_PLAN_PIPE").as_deref() == Ok("1") {
        let mut line = String::new();
        io::stdin().read_line(&mut line).unwrap();
        let from_pipe: Vec<Value> = serde_json::from_str(&line).unwrap();
        assert!(
            from_pipe == steps,
            "the plan did not match the three isolated test targets"
        );
        steps = from_pipe;
    }
    let token = data["ticket"].as_str().unwrap();
    let denied = authorize(token, &steps, |_, _| false);
    assert_eq!(denied["status"], "cancelled");
    assert!(Permit::take(token).is_err());
    let second = own_read(&t);
    let permit = find_ticket(&second);
    let plan = permit.plan(&steps).unwrap();
    assert!(plan
        .iter()
        .zip(["Coastal sites", "River gauges", "Terrain map"])
        .all(|(step, name)| step.control.name == name));
    let r = dispatch(&permit, &plan, || false);
    println!("MIAO_B8_EXECUTION={r}");
    assert_eq!(r["status"], "completed");
    let after = own_read(&t);
    let controls = test_controls(&after, &["Coastal sites", "River gauges"]);
    assert_eq!(controls.len(), 2);
    assert!(controls
        .iter()
        .all(|c| c["state"] == "on" && c["action"] == "uncheck"));
    let update = find_ticket(&after);
    let reverse: Vec<Value> = controls
        .into_iter()
        .map(|it| json!({"id":it["id"],"action":"uncheck"}))
        .collect();
    let undo = update.plan(&reverse).unwrap();
    let mut checks = 0;
    let mid = dispatch(&update, &undo, || {
        checks += 1;
        checks == 3
    });
    println!("MIAO_B8_INTERRUPT={mid}");
    assert_eq!(mid["status"], "stopped");
    assert_eq!(mid["results"].as_array().unwrap().len(), 1);
    let end = own_read(&t);
    let last = test_controls(&end, &["Coastal sites", "River gauges"]);
    assert_eq!(last.iter().filter(|c| c["state"] == "on").count(), 1);
    assert_eq!(last.iter().filter(|c| c["state"] == "off").count(), 1);
    println!(
        "MIAO_B8_PROOF={}",
        json!({"app":"Google Chrome for Testing","verified":3,"interrupted_after":1,"remaining_untouched":true,"denial_consumed":true})
    );
}
// Offline page with no submission target or network resources. Only the edited
// value can produce the result. The expected mark is not embedded in the page.
const PANEL: &str = "PANEL-120x80-P90x50-T4";

fn panel_window(probe: &str) -> Owned {
    let mut cmd = chrome_command();
    let (dir, title) = fixture_temp();
    let file = dir.join("review.html");
    let html = r#"<!doctype html><meta charset="utf-8"><title>__TITLE__</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'">
<style>body{padding:40px;font:20px 'Segoe UI'}input{width:390px;font:inherit}button{margin:20px 15px 0 0;font:inherit}p{min-height:32px}</style>
<h1>Drawing review</h1><label for="serial">Part number</label><input id="serial" autocomplete="off">
<div><button id="review" type="button">Preview</button><button type="button">Send</button></div>
<p id="result">__INITIAL__</p><p id="counter">Preview: Actions 0</p><label id="extra" hidden><input type="checkbox">Show guides</label>
<script>
 const s=document.getElementById('serial'), p=document.getElementById('review')
 let count=0
 p.onclick=()=>{
   document.getElementById('counter').textContent='Preview: Actions '+(++count)
   document.getElementById('result').textContent='Preview: '+(__FIELD__)
   document.getElementById('extra').hidden=false
 }
 __ONCHANGE__
</script>"#;
    let body = html
        .replace("__TITLE__", &title)
        .replace(
            "__INITIAL__",
            if probe == "already" {
                "Preview: PANEL-120x80-P90x50-T4"
            } else {
                ""
            },
        )
        .replace(
            "__FIELD__",
            if probe == "wrong" {
                "'unrelated'"
            } else {
                "s.value"
            },
        )
        .replace(
            "__ONCHANGE__",
            if probe == "reflow" {
                "s.oninput=()=>{p.style.marginLeft='80px'}"
            } else {
                ""
            },
        );
    fs::write(&file, body).unwrap();
    let proc = cmd
        .arg(format!("--user-data-dir={}", dir.join("Profile").display()))
        .arg(file)
        .current_dir(&dir)
        .spawn()
        .unwrap();
    Owned { dir, proc, title }
}

fn panel_ready(app: &mut Owned) -> (Target, Value, Vec<Value>) {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        let t = app.target();
        if let Ok(data) = observe(&t, false) {
            let labels = ["Part number", "Preview"];
            let candidates = test_controls(&data, &labels);
            if candidates.len() == 2 {
                assert!(data["controls"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|v| v["name"] != "Send" || !v["action"].is_string()));
                return (t, data, candidates);
            }
            println!(
                "MIAO_B9_READY count={} protected={} truncated={}",
                data["controls"].as_array().unwrap().len(),
                data["protected"],
                data["truncated"]
            );
        }
        assert!(
            Instant::now() < deadline,
            "missing fixture field or preview button"
        );
        thread::sleep(Duration::from_millis(200));
    }
}

fn approved_panel(candidates: &[Value], value: &str) -> Vec<Value> {
    let id = |title: &str| candidates.iter().find(|c| c["name"] == title).unwrap()["id"].clone();
    vec![
        json!({"id":id("Part number"),"action":"fill","value":value}),
        json!({"id":id("Preview"),"action":"preview"}),
    ]
}

fn independent_marker(t: &Target, mark: &str) -> Option<String> {
    thread::scope(|s| {
        s.spawn(|| unsafe {
            let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            RoInitialize(RO_INIT_MULTITHREADED).unwrap();
            let result = scan_marker(t, Some(mark.to_owned())).unwrap().observed;
            RoUninitialize();
            result
        })
        .join()
        .unwrap()
    })
}

#[test]
#[ignore = "fills and previews one synthetic identifier on an isolated browser page"]
fn chrome_panel() {
    let piped = std::env::var("MIAO_B9_PLAN_PIPE").as_deref() == Ok("1");
    let value = if piped {
        std::env::var("MIAO_B9_PANEL").expect("provide synthetic panel code")
    } else {
        PANEL.to_owned()
    };
    assert!(
        value == PANEL,
        "only the synthetic panel identifier is authorized"
    );
    let mut app = panel_window("ok");
    let (t, data, candidates) = panel_ready(&mut app);
    let goal = "在 Part number 填写提供的编号，随后点击 Preview 预览。";
    println!(
        "MIAO_B9_CONTROLS={}",
        json!({"app":"Google Chrome for Testing","goal":goal,"controls":candidates})
    );
    io::stdout().flush().unwrap();
    let approved = approved_panel(&candidates, &value);
    let proposal = if piped {
        let mut line = String::new();
        io::stdin().read_line(&mut line).unwrap();
        serde_json::from_str::<Vec<Value>>(&line).expect("expected ordered steps")
    } else {
        approved.clone()
    };
    assert!(
        approved == proposal,
        "proposal outside fixture authorization"
    );
    let token = data["ticket"].as_str().unwrap().to_owned();
    let permit = find_ticket(&data);
    let plan = permit.plan(&proposal).unwrap();
    assert!(independent_marker(&t, &value).is_none());
    let mut r = dispatch(&permit, &plan, || false);
    println!("MIAO_B9_EXECUTION={r}");
    assert_eq!(r["status"], "completed");
    assert_eq!(r["results"][0]["after"], "filled");
    assert_eq!(r["results"][1]["after"], "visible");
    assert!(independent_marker(&t, "Actions 1").is_some());
    let marker = independent_marker(&t, &value).unwrap();
    let observed = marker.strip_prefix("Preview: ").unwrap();
    assert_eq!(observed, value);
    refresh(&mut r, &t);
    let fresh = &r["refreshed"];
    assert!(fresh["controls"]
        .as_array()
        .unwrap()
        .iter()
        .any(|c| c["name"] == "Show guides" && c["action"] == "check"));
    let next = fresh["ticket"].as_str().unwrap();
    assert_ne!(next, token);
    assert!(fresh["preview"].is_null() && !fresh.to_string().contains(PANEL));
    assert!(Permit::take(&token).is_err());
    assert!(Permit::take(next).is_ok());
    assert!(fresh["controls"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|v| v["name"] == "Part number" || v["name"] == "Preview")
        .all(|v| !v["action"].is_string()));
    println!(
        "MIAO_B9_PROOF={}",
        json!({"app":"Google Chrome for Testing","observed":observed,"field_verified":true,
       "preview_verified":true,"stale_blocked":true,"refreshed":true,"new_ticket":true,"existing_text_private":true})
    );
}

#[test]
#[ignore = "four negative tests with isolated offline Chrome profiles"]
fn chrome_recovery() {
    for (mode, status, actions) in [
        ("interrupt", "stopped", 0),
        ("reflow", "stale", 0),
        ("already", "stale", 0),
        ("wrong", "uncertain", 1),
    ] {
        let mut app = panel_window(mode);
        let (t, data, candidates) = panel_ready(&mut app);
        let approved = approved_panel(&candidates, PANEL);
        let token = data["ticket"].as_str().unwrap();
        let permit = find_ticket(&data);
        let plan = permit.plan(&approved).unwrap();
        let mut n = 0;
        let mut result = dispatch(&permit, &plan, || {
            n += 1;
            mode == "interrupt" && n == 3
        });
        println!("fixture {mode} {result}");
        assert_eq!(result["status"], status);
        assert_eq!(result["results"][0]["after"], "filled");
        assert_eq!(result["results"][0]["state"], "verified");
        if mode == "interrupt" {
            assert_eq!(result["results"].as_array().unwrap().len(), 1);
        } else {
            assert_eq!(result["results"][1]["state"], status);
            refresh(&mut result, &t);
            let fresh = &result["refreshed"];
            assert!(fresh["controls"].is_array());
            assert!(fresh["controls"]
                .as_array()
                .unwrap()
                .iter()
                .all(|c| c["action"] != "fill"));
            assert!(!fresh.to_string().contains(PANEL));
        }
        let replay = authorize(token, &approved, |_, _| {
            panic!("must not approve a spent ticket")
        });
        assert_eq!(replay["status"], "stale");
        let count = format!("Actions {actions}");
        assert!(independent_marker(&t, &count).is_some());
        if mode == "wrong" {
            assert!(independent_marker(&t, "unrelated").is_some());
            assert!(independent_marker(&t, PANEL).is_none());
        }
        println!(
            "MIAO_B9_GUARD={}",
            json!({"case":mode,"status":status,"replay":replay["status"],
           "refreshed":result.get("refreshed").is_some(),"preview_invocations":actions})
        );
    }
}

// No desktop access in these contract tests.
fn choice(state: Reading) -> Candidate {
    Candidate {
        runtime: vec![41, 7, 12],
        name: "Sample".into(),
        kind: UIA_CheckBoxControlTypeId,
        rect: RECT {
            left: 1,
            right: 120,
            top: 15,
            bottom: 32,
        },
        state,
    }
}

#[test]
fn exact_step_contract() {
    let holder = Permit {
        token: "test".into(),
        issued: Instant::now(),
        target: Target {
            handle: 0,
            pid: 0,
            tid: 0,
            created: FILETIME::default(),
            title: "fixture".into(),
            class: "fixture".into(),
            bounds: RECT::default(),
            dpi: 96,
        },
        options: (1..=6).map(|n| (n, choice(Reading::Off))).collect(),
    };
    let good = json!({"id":1,"action":"check"});
    assert!(holder.plan(std::slice::from_ref(&good)).is_ok());
    assert!(holder.plan(&[]).is_err());
    assert!(holder.plan(&[good.clone(), good.clone()]).is_err());
    assert!(holder
        .plan(
            &(1..7)
                .map(|n| json!({"id":n,"action":"check"}))
                .collect::<Vec<_>>()
        )
        .is_err());
    for bad in [
        json!({"id":0,"action":"check"}),
        json!({"id":1,"action":"uncheck"}),
        json!({"id":1,"action":"check","x":5}),
        json!({"id":1,"action":"click"}),
        json!(true),
    ] {
        assert!(holder.plan(&[bad]).is_err());
    }
}
#[test]
fn field_and_preview_contract() {
    assert!(plain_field("Part number") && plain_field("报告标题") && plain_text(PANEL));
    assert!(preview_button("Preview") && preview_button("显示预览"));
    for invalid in [
        "Password",
        "Address and search bar",
        "Sign in",
        "Email",
        "Search",
        "Part number: password",
    ] {
        assert!(!plain_field(invalid))
    }
    for invalid in [
        "Send",
        "Send Preview",
        "Submit",
        "Open",
        "Preview & Save",
        "提交",
    ] {
        assert!(!preview_button(invalid))
    }
    for invalid in [
        "",
        "\n",
        "a\rb",
        "a\u{202e}b",
        "-flags",
        "https://example.invalid",
        "1234  ",
        "sk-FAKE",
        "X@X",
        "=X",
    ] {
        assert!(!plain_text(invalid))
    }
    assert!(!plain_text(&"a".repeat(81)));
    let holder = Permit {
        token: "fake".into(),
        issued: Instant::now(),
        target: Target {
            handle: 0,
            pid: 0,
            tid: 0,
            created: FILETIME::default(),
            title: "test".into(),
            class: "test".into(),
            bounds: RECT::default(),
            dpi: 96,
        },
        options: vec![
            (2, choice(Reading::Empty)),
            (3, choice(Reading::Ready)),
            (4, choice(Reading::Off)),
        ],
    };
    let enter = json!({"id":2,"action":"fill","value":PANEL});
    let show = json!({"id":3,"action":"preview"});
    let other = json!({"id":4,"action":"check"});
    assert!(holder.plan(&[enter.clone(), show.clone()]).is_ok());
    assert!(holder.plan(std::slice::from_ref(&enter)).is_ok());
    for bad in [
        vec![show.clone()],
        vec![enter.clone(), other.clone(), show.clone()],
        vec![enter.clone(), show.clone(), other],
        vec![json!({"id":2,"action":"fill"})],
        vec![json!({"id":2,"action":"fill","value":PANEL,"text":"other"})],
        vec![json!({"id":2,"action":"fill","value":"asd\n"})],
        vec![json!({"id":3,"action":"preview","value":"spoof"})],
    ] {
        assert!(holder.plan(&bad).is_err());
    }
}
#[test]
fn operators_and_labels() {
    assert_eq!(Reading::Expanded.action(), Some("collapse"));
    assert_eq!(Reading::Expanded.intended(), Reading::Collapsed);
    assert_eq!(Reading::Collapsed.intended(), Reading::Expanded);
    assert_eq!(Reading::On.intended(), Reading::Off);
    assert_eq!(Reading::Unselected.intended(), Reading::Selected);
    assert_eq!(Reading::Selected.action(), None);
    for name in [
        " ",
        "Delete files",
        "转账",
        "Sign in",
        "I agree to the privacy policy",
    ] {
        assert!(!usable_name(name));
    }
}
