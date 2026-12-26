use crate::port::{intersection_area, rgb_ycc, ycc_rgb, year_day};

pub fn render(frame: &[u8], out: &mut Vec<u8>) {
    let year = u16::from_be_bytes([frame[0], frame[1]]) as i64;
    let day = year_day(year, frame[2] as i64, frame[3] as i64);
    let coord = |i: usize| frame[i] as i64 - 64;
    let (x0, y0, x1, y1) = (coord(4), coord(5), coord(6), coord(7));
    let area = intersection_area(0, 0, 128, 96, x0, y0, x1, y1);
    out.extend_from_slice(&(day as u16).to_be_bytes());
    out.extend_from_slice(&(area as u16).to_be_bytes());
    if area == 0 {
        return;
    }

    let bias = day % 63 - 31;
    let left = x0.min(x1).max(0) as usize;
    let right = x0.max(x1).min(128) as usize;
    for y in y0.min(y1).max(0)..y0.max(y1).min(96) {
        let row = 8 + y as usize * 128 * 3;
        for rgb in frame[row + left * 3..row + right * 3].chunks_exact(3) {
            let packed = rgb_ycc(rgb[0] as i64, rgb[1] as i64, rgb[2] as i64);
            let luma = ((packed >> 16) + bias).clamp(0, 255);
            let adjusted = ycc_rgb(luma, (packed >> 8) & 255, packed & 255);
            out.extend_from_slice(&adjusted.to_be_bytes()[5..]);
        }
    }
}
