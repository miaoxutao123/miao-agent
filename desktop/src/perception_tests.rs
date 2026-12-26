// Tests create only dedicated fixtures. There is no foreground lookup, keyboard input,
// or enumeration in this harness. Skip native UI tests in unattended builds.
use super::*;
use ::windows::Win32::{
    Foundation::{LPARAM, WPARAM},
    System::Threading::GetCurrentThreadId,
};
use std::sync::mpsc::sync_channel;

#[test]
fn coordinates_and_sensitive_labels() {
    let frame = RECT {
        left: -1080,
        top: -300,
        right: -480,
        bottom: 200,
    };
    assert_eq!(
        clipped(
            RECT {
                left: -1100,
                top: -290,
                right: -1020,
                bottom: -260
            },
            frame
        ),
        Some([0, 10, 60, 30])
    );
    assert_eq!(
        clipped(
            RECT {
                left: -420,
                top: -40,
                right: -380,
                bottom: 0
            },
            frame
        ),
        None
    );
    assert_eq!(role(UIA_EditControlTypeId), Some(("输入框", false)));
    assert_eq!(role(UIA_DocumentControlTypeId), Some(("文档", false)));
    assert_eq!(role(UIA_TextControlTypeId), None);
    assert_eq!(label("\nA\u{202e}B"), "AB");
}

struct Window {
    handle: isize,
    tid: u32,
    buttons: Vec<(String, RECT)>,
    worker: Option<thread::JoinHandle<()>>,
}
impl Drop for Window {
    fn drop(&mut self) {
        unsafe {
            let _ = PostThreadMessageW(self.tid, WM_QUIT, WPARAM(0), LPARAM(0));
        }
        if let Some(h) = self.worker.take() {
            let _ = h.join();
        }
    }
}

impl Window {
    fn create(sensitive: bool, layout: i32) -> Self {
        let (tx, rx) = sync_channel(1);
        let worker = thread::spawn(move || unsafe {
            let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            let hwnd = CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                w!("STATIC"),
                w!("Miao · 合成窗口"),
                WS_OVERLAPPEDWINDOW,
                40 + 3 * layout,
                60 + layout,
                560,
                425,
                None,
                None,
                None,
                None,
            )
            .unwrap();
            let mut known = vec![];
            for i in 0..14 {
                let name = match i {
                    10 | 11 => "同名按钮".to_owned(),
                    12 => "禁用测试".to_owned(),
                    13 => "不可见".to_owned(),
                    _ if !sensitive => [
                        "Preview", "Refresh", "Search", "Export", "Import", "Save", "Settings",
                        "Copy", "Close", "Open",
                    ][i as usize]
                        .to_owned(),
                    _ => format!("项目 {:02}", layout * 10 + i),
                };
                let mut style = WS_CHILD;
                if i != 13 {
                    style |= WS_VISIBLE;
                }
                if i == 12 {
                    style |= WS_DISABLED;
                }
                let child = CreateWindowExW(
                    Default::default(),
                    w!("BUTTON"),
                    &HSTRING::from(&name),
                    style,
                    12 + (i % 3) * 175 + layout,
                    15 + (i / 3) * 60 + layout,
                    155 - layout * 2,
                    42 - layout,
                    Some(hwnd),
                    None,
                    None,
                    None,
                )
                .unwrap();
                if i < 10 {
                    let mut bounds = RECT::default();
                    GetWindowRect(child, &mut bounds).unwrap();
                    known.push((name, bounds));
                }
            }
            if sensitive {
                CreateWindowExW(
                    Default::default(),
                    w!("EDIT"),
                    w!("synthetic-private-marker"),
                    WS_CHILD | WS_VISIBLE | WINDOW_STYLE(ES_PASSWORD as u32),
                    12,
                    314,
                    200,
                    30,
                    Some(hwnd),
                    None,
                    None,
                    None,
                )
                .unwrap();
                CreateWindowExW(
                    Default::default(),
                    w!("EDIT"),
                    w!("synthetic-plain-marker"),
                    WS_CHILD | WS_VISIBLE,
                    230,
                    314,
                    200,
                    30,
                    Some(hwnd),
                    None,
                    None,
                    None,
                )
                .unwrap();
            } else {
                // Three adjoining static rectangles. The contrast edge is known relative to button 00.
                const BLACK: u32 = 4; // SS_BLACKRECT
                const WHITE: u32 = 6; // SS_WHITERECT
                for (style, x, y, width, height) in [
                    (BLACK, 12, 307, 96, 22),
                    (WHITE, 108, 307, 58, 22),
                    (WHITE, 12, 329, 96, 18),
                ] {
                    CreateWindowExW(
                        Default::default(),
                        w!("STATIC"),
                        w!(""),
                        WS_CHILD | WS_VISIBLE | WINDOW_STYLE(style),
                        x,
                        y,
                        width,
                        height,
                        Some(hwnd),
                        None,
                        None,
                        None,
                    )
                    .unwrap();
                }
            }
            let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            tx.send((hwnd.0 as isize, GetCurrentThreadId(), known))
                .unwrap();
            let mut msg = MSG::default();
            while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            let _ = DestroyWindow(hwnd);
        });
        let (handle, tid, buttons) = rx.recv_timeout(Duration::from_secs(5)).unwrap();
        Self {
            handle,
            tid,
            buttons,
            worker: Some(worker),
        }
    }
    fn target(&self) -> Target {
        unsafe {
            let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        }
        let target = Target::inspect(HWND(self.handle as _)).unwrap();
        assert_eq!(target.pid, std::process::id());
        assert_eq!(target.tid, self.tid);
        target
    }
}

#[test]
#[ignore = "creates a temporary Win32 controls fixture"]
fn fixture_controls() {
    let mut timings = vec![];
    for layout in 0..10 {
        let win = Window::create(true, layout);
        let t = win.target();
        let data = observe(&t, true).unwrap();
        let nodes = data["controls"].as_array().unwrap();
        assert!(!data.to_string().contains("marker"));
        assert_eq!(data["protected"], true);
        assert!(data["preview"].is_null());
        assert_eq!(data["truncated"], false);
        assert_eq!(nodes.iter().filter(|n| n["name"] == "同名按钮").count(), 2);
        assert!(nodes
            .iter()
            .any(|n| n["name"] == "禁用测试" && n["enabled"] == false));
        assert!(!nodes.iter().any(|n| n["name"] == "不可见"));
        for (name, rect) in &win.buttons {
            let hits: Vec<_> = nodes.iter().filter(|n| n["name"] == *name).collect();
            assert_eq!(hits.len(), 1);
            assert_eq!(hits[0]["enabled"], true);
            assert_eq!(hits[0]["role"], "按钮");
            assert_eq!(hits[0]["rect"], json!(clipped(*rect, t.bounds)));
        }
        timings.push(data["elapsed_ms"].as_u64().unwrap());
        drop(win);
        assert!(t.recheck().is_err());
    }
    println!("UIA 100 distinct buttons on 10 windows, 10 checks each for password, edit, hidden, disabled and duplicate labels, latency ms {timings:?}");
}

#[test]
#[ignore = "uses Windows.Graphics.Capture only on an owned synthetic window"]
fn fixture_pixels() {
    let win = Window::create(false, 0);
    let t = win.target();
    let data = observe(&t, true).unwrap();
    assert_eq!(data["truncated"], false);
    assert_eq!(data["protected"], false);
    let data_url = data["preview"]
        .as_str()
        .unwrap_or_else(|| panic!("WGC {:?}", data["note"]));
    let bytes = base64::Engine::decode(
        &base64::engine::general_purpose::STANDARD,
        data_url.strip_prefix("data:image/png;base64,").unwrap(),
    )
    .unwrap();
    let mut decoder = png::Decoder::new(bytes.as_slice()).read_info().unwrap();
    let mut buf = vec![0; decoder.output_buffer_size()];
    let info = decoder.next_frame(&mut buf).unwrap();
    assert_eq!(data["width"], info.width);
    assert_eq!(data["height"], info.height);
    let first = data["controls"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["name"] == "Preview")
        .unwrap();
    let x = first["rect"][0].as_u64().unwrap() as usize;
    let y = first["rect"][1].as_u64().unwrap() as usize;
    let pixel = |dx, dy| buf[3 * ((y + dy) * info.width as usize + x + dx)];
    assert!(
        pixel(95, 302).abs_diff(pixel(96, 302)) > 50,
        "horizontal calibration"
    );
    assert!(
        pixel(40, 313).abs_diff(pixel(40, 314)) > 50,
        "vertical calibration"
    );
    if std::env::var("MIAO_TEST_SYNTHETIC_PIPE").as_deref() == Ok("1") {
        // The test harness consumes this one process-owned frame through a private pipe.
        // UIA and Win32 ground truth stay on the evaluator side of the model call.
        let frame = crate::window_frame::rect_for(
            t.hwnd(),
            &t.bounds,
            info.width as i32,
            info.height as i32,
        )
        .unwrap();
        let truth: Vec<_> = win
            .buttons
            .iter()
            .map(|(name, rect)| json!({"name":name,"rect":clipped(*rect,frame)}))
            .collect();
        println!(
            "MIAO_TEST_FRAME={}",
            json!({"width":info.width,"height":info.height,"png":data_url,"truth":truth,"uia":data["controls"]})
        );
    }
    println!(
        "WGC single-window preview {} x {} in {} ms",
        info.width, info.height, data["elapsed_ms"]
    );
}
