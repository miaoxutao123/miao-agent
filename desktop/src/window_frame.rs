//! Optional one-frame Windows.Graphics.Capture preview. No desktop or GDI fallback.
use ::windows::{
    core::{factory, Interface},
    Graphics::{
        Capture::{Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession},
        DirectX::{Direct3D11::IDirect3DDevice, DirectXPixelFormat},
    },
    Win32::{
        Foundation::{HWND, RECT},
        Graphics::{
            Direct3D::D3D_DRIVER_TYPE_HARDWARE,
            Direct3D11::*,
            Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS},
            Dxgi::IDXGIDevice,
        },
        System::WinRT::{
            Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess},
            Graphics::Capture::IGraphicsCaptureItemInterop,
        },
    },
};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    mem::size_of,
    thread,
    time::{Duration, Instant},
};

const UNAVAILABLE: &str = "系统无法提供单窗口画面，已保留控件位置";
const RESIZED: &str = "无法校准画面边界，已保留控件位置";
const TIMEOUT: &str = "未及时收到窗口画面，已保留控件位置";
type Result<T> = std::result::Result<T, &'static str>;

pub(crate) fn rect_for(hwnd: HWND, outer: &RECT, w: i32, h: i32) -> Result<RECT> {
    if w <= 0 || h <= 0 || i64::from(w) * i64::from(h) > 16_777_216 {
        return Err(RESIZED);
    }
    let mut visible = RECT::default();
    let result = unsafe {
        DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            (&mut visible as *mut RECT).cast(),
            size_of::<RECT>() as u32,
        )
    };
    if result.is_ok() && (visible.right - visible.left, visible.bottom - visible.top) == (w, h) {
        Ok(visible)
    } else if (outer.right - outer.left, outer.bottom - outer.top) == (w, h) {
        Ok(*outer)
    } else {
        Err(RESIZED)
    }
}

pub fn snapshot(hwnd: HWND, outer: &RECT, check: fn() -> Result<()>) -> Result<(String, RECT)> {
    if !GraphicsCaptureSession::IsSupported().unwrap_or(false) {
        return Err(UNAVAILABLE);
    }
    let factory: IGraphicsCaptureItemInterop =
        factory::<GraphicsCaptureItem, _>().map_err(|_| UNAVAILABLE)?;
    let item: GraphicsCaptureItem =
        unsafe { factory.CreateForWindow(hwnd) }.map_err(|_| UNAVAILABLE)?;
    let size = item.Size().map_err(|_| UNAVAILABLE)?;
    let rect = rect_for(hwnd, outer, size.Width, size.Height)?;
    let (mut device, mut context) = (None, None);
    unsafe {
        D3D11CreateDevice(
            None,
            D3D_DRIVER_TYPE_HARDWARE,
            Default::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut context),
        )
    }
    .map_err(|_| UNAVAILABLE)?;
    let device = device.ok_or(UNAVAILABLE)?;
    let context = context.ok_or(UNAVAILABLE)?;
    let dxgi: IDXGIDevice = device.cast().map_err(|_| UNAVAILABLE)?;
    let interop: IDirect3DDevice = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&dxgi) }
        .and_then(|v| v.cast())
        .map_err(|_| UNAVAILABLE)?;
    let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
        &interop,
        DirectXPixelFormat::B8G8R8A8UIntNormalized,
        1,
        size,
    )
    .map_err(|_| UNAVAILABLE)?;
    let session = pool.CreateCaptureSession(&item).map_err(|_| UNAVAILABLE)?;
    let result = (|| {
        check()?;
        session
            .SetIsCursorCaptureEnabled(false)
            .map_err(|_| UNAVAILABLE)?;
        session.StartCapture().map_err(|_| UNAVAILABLE)?;
        let start = Instant::now();
        let frame = loop {
            check()?;
            if let Ok(frame) = pool.TryGetNextFrame() {
                break frame;
            }
            if start.elapsed() >= Duration::from_millis(1500) {
                return Err(TIMEOUT);
            }
            thread::sleep(Duration::from_millis(16));
        };
        if frame.ContentSize().map_err(|_| UNAVAILABLE)? != size {
            return Err(RESIZED);
        }
        let surface: IDirect3DDxgiInterfaceAccess = frame
            .Surface()
            .and_then(|s| s.cast())
            .map_err(|_| UNAVAILABLE)?;
        let source: ID3D11Texture2D = unsafe { surface.GetInterface() }.map_err(|_| UNAVAILABLE)?;
        let mut d = D3D11_TEXTURE2D_DESC::default();
        unsafe {
            source.GetDesc(&mut d);
        }
        if (d.Width, d.Height) != (size.Width as u32, size.Height as u32) {
            return Err(RESIZED);
        }
        d.Usage = D3D11_USAGE_STAGING;
        d.BindFlags = 0;
        d.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
        d.MiscFlags = 0;
        let mut dest = None;
        unsafe { device.CreateTexture2D(&d, None, Some(&mut dest)) }.map_err(|_| UNAVAILABLE)?;
        let dest = dest.ok_or(UNAVAILABLE)?;
        unsafe {
            context.CopyResource(&dest, &source);
        }
        let _ = frame.Close();
        Ok((dest, d.Width, d.Height))
    })();
    let _ = session.Close();
    let _ = pool.Close();
    let (dest, w, h) = result?;
    check()?;
    let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
    unsafe { context.Map(&dest, 0, D3D11_MAP_READ, 0, Some(&mut mapped)) }
        .map_err(|_| UNAVAILABLE)?;
    // Copy only visible BGRA pixels. Never serialize driver row padding.
    let step = w.max(h).div_ceil(1440);
    let (width, height) = (w.div_ceil(step), h.div_ceil(step));
    let mut rgb = Vec::with_capacity((width * height * 3) as usize);
    for y in (0..h).step_by(step as usize) {
        let row = unsafe {
            std::slice::from_raw_parts(
                mapped
                    .pData
                    .cast::<u8>()
                    .add(y as usize * mapped.RowPitch as usize),
                4 * w as usize,
            )
        };
        for p in row.chunks_exact(4).step_by(step as usize) {
            rgb.extend_from_slice(&[p[2], p[1], p[0]]);
        }
    }
    unsafe {
        context.Unmap(&dest, 0);
    }
    let mut bytes = Vec::new();
    let mut encoder = png::Encoder::new(&mut bytes, width, height);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_compression(png::Compression::Fast);
    encoder
        .write_header()
        .and_then(|mut writer| writer.write_image_data(&rgb))
        .map_err(|_| UNAVAILABLE)?;
    Ok((
        format!("data:image/png;base64,{}", STANDARD.encode(bytes)),
        rect,
    ))
}
