//! Fixed Git queries. Never discover an enclosing repository or invoke project helpers.
use super::*;
use crate::jobs::tree;
use std::{
    thread,
    time::{Duration, Instant},
};

const LIMIT: usize = 16 * 1024;

fn repository(root: &Path) -> ToolResult<()> {
    let entry = root.join(".git");
    let meta = fs::symlink_metadata(&entry).map_err(|_| "not_git_repository")?;
    if linked(&meta) {
        return Err("link_denied");
    }
    if meta.is_dir() {
        return Ok(());
    }
    // A linked worktree is a two-way registration, not an arbitrary gitdir pointer.
    if meta.is_file() {
        let text = load(&entry)?;
        if let Some(dir) = text.trim_end().strip_prefix("gitdir: ") {
            let gitdir = root
                .join(dir)
                .canonicalize()
                .map_err(|_| "not_git_repository")?;
            let back = load(&gitdir.join("gitdir")).map_err(|_| "not_git_repository")?;
            if gitdir
                .parent()
                .and_then(Path::file_name)
                .is_some_and(|n| n == "worktrees")
                && gitdir.join(back.trim_end()).canonicalize().ok() == Some(entry)
            {
                return Ok(());
            }
        }
    }
    Err("not_git_repository")
}

fn output(cmd: &mut Command) -> ToolResult<(Option<i32>, String, bool)> {
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let (mut child, group) = tree::spawn(cmd).map_err(|_| "git_unavailable")?;
    let mut pipe = child.stdout.take().unwrap();
    let reader = thread::spawn(move || -> io::Result<_> {
        let mut bytes = Vec::new();
        pipe.by_ref()
            .take((LIMIT + 1) as u64)
            .read_to_end(&mut bytes)?;
        io::copy(&mut pipe, &mut io::sink())?;
        Ok(bytes)
    });
    let start = Instant::now();
    let code = loop {
        if let Some(status) = child.try_wait().map_err(|_| "git_failed")? {
            break status.code();
        }
        if start.elapsed() >= Duration::from_secs(4) {
            drop(group);
            let _ = child.wait();
            return Err("git_timeout");
        }
        thread::sleep(Duration::from_millis(10));
    };
    drop(group);
    let bytes = reader.join().unwrap().map_err(|_| "git_failed")?;
    let mut text = String::from_utf8_lossy(&bytes).into_owned();
    let cut = text.len() > LIMIT;
    text.truncate(text.floor_char_boundary(LIMIT));
    Ok((code, text, cut))
}

impl Workspace {
    pub(super) fn git(&self, name: &str, args: Value) -> ToolResult<Value> {
        if args != json!({}) {
            return Err("bad_arguments");
        }
        let exe = self
            .settings
            .get()
            .and_then(|s| s.git_path.as_deref())
            .ok_or("git_unavailable")?;
        repository(&self.root)?;
        let command = || {
            let mut cmd = Command::new(exe);
            cmd.current_dir(&self.root)
                .env_clear()
                .env("GIT_CONFIG_NOSYSTEM", "1")
                .env(
                    "GIT_CONFIG_GLOBAL",
                    if cfg!(windows) { "NUL" } else { "/dev/null" },
                )
                .env("GIT_TERMINAL_PROMPT", "0")
                .env("GIT_NO_LAZY_FETCH", "1")
                .env("GIT_ALLOW_PROTOCOL", "")
                .env("LC_ALL", "C")
                .args([
                    "--no-pager",
                    "--no-optional-locks",
                    "--git-dir=.git",
                    "--work-tree=.",
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "core.quotePath=false",
                    "-c",
                    "core.untrackedCache=false",
                    "-c",
                    "maintenance.auto=false",
                    "-c",
                    "gc.auto=0",
                ]);
            if let Some(system) = std::env::var_os("SystemRoot") {
                cmd.env("SystemRoot", system);
            }
            cmd
        };

        // Both status and diff may call a clean/process filter via .gitattributes.
        let (code, keys, cut) = output(command().args([
            "config",
            "--includes",
            "--null",
            "--name-only",
            "--get-regexp",
            r"^filter\..*\.(clean|process|required)$",
        ]))?;
        if cut || !matches!(code, Some(0 | 1)) || keys.contains('\u{fffd}') {
            return Err("git_failed");
        }
        let query = |args: &[&str]| -> ToolResult<_> {
            let mut cmd = command();
            for key in keys.split_terminator('\0') {
                let value = if key.ends_with(".required") {
                    "false"
                } else {
                    ""
                };
                cmd.arg("-c").arg(format!("{key}={value}"));
            }
            let (code, text, cut) = output(cmd.args(args))?;
            if code != Some(0) {
                return Err("git_failed");
            }
            Ok((text, cut))
        };
        if name == "git_status" {
            let (status, cut) = query(&[
                "status",
                "--porcelain=v1",
                "--branch",
                "--untracked-files=normal",
                "--ignore-submodules=all",
                "--",
            ])?;
            return Ok(json!({"status":status, "truncated":cut}));
        }
        let mut args = vec![
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--ignore-submodules=all",
            "--",
        ];
        let (unstaged, first) = query(&args)?;
        args.insert(1, "--cached");
        let (staged, second) = query(&args)?;
        Ok(json!({"staged":staged,"unstaged":unstaged,"truncated":first || second}))
    }
}
