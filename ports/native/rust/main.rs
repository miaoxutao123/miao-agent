mod port;
mod render;

use std::io::{self, Read, Write};

fn main() -> io::Result<()> {
    const STRIDE: usize = 8 + 128 * 96 * 3;
    let mut data = Vec::new();
    io::stdin().read_to_end(&mut data)?;
    if data.len() % STRIDE != 0 {
        std::process::exit(2);
    }
    let mut out = Vec::with_capacity(data.len());
    for frame in data.chunks_exact(STRIDE) {
        render::render(frame, &mut out);
    }
    io::stdout().write_all(&out)
}
