pub fn rgb_ycc(r: i64, g: i64, b: i64) -> i64 {
    let yy = (19595 * r + 38470 * g + 7471 * b + (1 << 15)) >> 16;
    let yy = if yy < 0 { 0 } else if yy > 255 { 255 } else { yy };
    let cb_raw = -11056 * r - 21712 * g + 32768 * b + (257 << 15);
    let cb = if cb_raw >= 0 {
        cb_raw >> 16
    } else {
        let v = cb_raw >> 31;
        !v
    };
    let cb = if cb < 0 { 0 } else if cb > 255 { 255 } else { cb };
    let cr_raw = 32768 * r - 27440 * g - 5328 * b + (257 << 15);
    let cr = if cr_raw >= 0 {
        cr_raw >> 16
    } else {
        let v = cr_raw >> 31;
        !v
    };
    let cr = if cr < 0 { 0 } else if cr > 255 { 255 } else { cr };
    yy * 65536 + cb * 256 + cr
}

pub fn ycc_rgb(y: i64, cb: i64, cr: i64) -> i64 {
    let yy1 = y * 0x10101;
    let cb1 = cb - 128;
    let cr1 = cr - 128;
    let r = yy1 + 91881 * cr1;
    let r = if r & 0xff000000 == 0 {
        (r >> 16) & 0xff
    } else {
        (!(r >> 31)) & 0xff
    };
    let g = yy1 - 22554 * cb1 - 46802 * cr1;
    let g = if g & 0xff000000 == 0 {
        (g >> 16) & 0xff
    } else {
        (!(g >> 31)) & 0xff
    };
    let b = yy1 + 116130 * cb1;
    let b = if b & 0xff000000 == 0 {
        (b >> 16) & 0xff
    } else {
        (!(b >> 31)) & 0xff
    };
    r * 65536 + g * 256 + b
}

pub fn intersection_area(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64) -> i64 {
    let x0 = if a > c { c } else { a };
    let x1 = if a > c { a } else { c };
    let y0 = if b > d { d } else { b };
    let y1 = if b > d { b } else { d };
    let x2 = if e > g { g } else { e };
    let x3 = if e > g { e } else { g };
    let y2 = if f > h { h } else { f };
    let y3 = if f > h { f } else { h };
    let ix0 = if x0 > x2 { x0 } else { x2 };
    let ix1 = if x1 < x3 { x1 } else { x3 };
    let iy0 = if y0 > y2 { y0 } else { y2 };
    let iy1 = if y1 < y3 { y1 } else { y3 };
    if ix0 >= ix1 || iy0 >= iy1 {
        0
    } else {
        (ix1 - ix0) * (iy1 - iy0)
    }
}

pub fn year_day(year: i64, month: i64, day: i64) -> i64 {
    let adj: i64 = if month >= 3 { -2 } else { 0 };
    let base: i64 = (214 * month - 211) / 7 + adj;
    let mask: i64 = if year % 25 != 0 { 3 } else { 15 };
    let leap: i64 = if year & mask == 0 { 1 } else { 0 };
    let extra: i64 = if month > 2 { leap } else { 0 };
    base + day + extra
}