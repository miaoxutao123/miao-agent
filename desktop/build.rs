fn main() {
    // Tauri 2.5's GNU loader scan expects an older Cargo OUT_DIR layout.
    // build.py copies WebView2Loader next to the exe on the newer layout.
    if std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("gnu") {
        let out = std::path::PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
        if let Some(dir) = out.ancestors().nth(3) {
            if dir.ends_with("build") {
                std::fs::create_dir_all(dir.join("build")).unwrap();
            }
        }
        // Keep Tauri's Common-Controls v6 manifest. Recent MinGW GCC also
        // supplies a default one which lacks TaskDialogIndirect.
        let specs = std::process::Command::new("gcc")
            .arg("-dumpspecs")
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&specs.stdout);
        let manifest = "%{!shared:%:if-exists(default-manifest.o%s)}";
        if let Some(rule) = text.lines().find(|line| line.contains(manifest)) {
            let file = out.join("miao.specs");
            std::fs::write(
                &file,
                format!("*endfile:\n{}\n\n", rule.replace(manifest, "")),
            )
            .unwrap();
            println!("cargo:rustc-link-arg-bins=-specs={}", file.display());
        }
    }
    tauri_build::build()
}
