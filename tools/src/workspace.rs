mod changes;
mod git;

use crate::jobs::Jobs;
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    cell::OnceCell,
    fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
};
use tempfile::{NamedTempFile, TempDir};
use walkdir::WalkDir;

type ToolResult<T> = Result<T, &'static str>;
pub const NAMES: &[&str] = &[
    "read_file",
    "write_file",
    "apply_patch",
    "edit_files",
    "rollback_changes",
    "git_status",
    "git_diff",
    "grep",
    "glob",
    "exec_shell",
    "bg_start",
    "bg_status",
    "bg_kill",
];
pub fn mutating(name: &str) -> bool {
    !matches!(
        name,
        "read_file" | "grep" | "glob" | "bg_status" | "git_status" | "git_diff"
    )
}
const MAX: usize = 2 * 1024 * 1024;
const SAMPLES: usize = 30;

pub struct Workspace {
    root: PathBuf,
    python: PathBuf,
    jobs: Jobs,
    settings: OnceCell<Settings>,
    temp: OnceCell<TempDir>,
}

#[derive(Deserialize)]
struct Settings {
    git_path: Option<PathBuf>,
    changes_dir: Option<PathBuf>,
    #[serde(flatten)]
    jobs: serde_json::Map<String, Value>,
}
fn digest(data: &str) -> String {
    format!("{:x}", Sha256::digest(data.as_bytes()))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Args {
    path: Option<String>,
    offset: Option<usize>,
    limit: Option<usize>,
    pattern: Option<String>,
    query: Option<String>,
    profile: Option<String>,
}

fn safe_component(s: &str) -> bool {
    let stem = s.split('.').next().unwrap_or("").to_ascii_uppercase();
    !s.is_empty()
        && !s.starts_with('.')
        && !s.ends_with(['.', ' '])
        && !s.contains([':', '\\', '\0'])
        && !matches!(
            stem.as_str(),
            "CON" | "NUL" | "AUX" | "PRN" | "CONIN$" | "CONOUT$"
        )
        && !(stem.len() == 4
            && (stem.starts_with("COM") || stem.starts_with("LPT"))
            && stem.as_bytes()[3].is_ascii_digit())
}

fn linked(meta: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return true;
        }
    }
    meta.file_type().is_symlink()
}

fn open_regular(path: &Path) -> ToolResult<fs::File> {
    let mut options = fs::OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(windows_sys::Win32::Storage::FileSystem::FILE_FLAG_OPEN_REPARSE_POINT);
    }
    let file = options.open(path).map_err(|_| "open_failed")?;
    let metadata = file.metadata().map_err(|_| "stat_failed")?;
    if !metadata.is_file() || linked(&metadata) {
        return Err("link_denied");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if metadata.nlink() != 1 {
            return Err("link_denied");
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::{
            GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
        };
        let mut info = BY_HANDLE_FILE_INFORMATION::default();
        // SAFETY: borrow the open handle and provide storage for its metadata.
        if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0 {
            return Err("stat_failed");
        }
        if info.nNumberOfLinks != 1 {
            return Err("link_denied");
        }
    }
    Ok(file)
}

fn load(path: &Path) -> ToolResult<String> {
    let f = open_regular(path)?;
    let mut s = String::new();
    f.take(MAX as u64 + 1)
        .read_to_string(&mut s)
        .map_err(|_| "utf8_required")?;
    if s.len() > MAX || s.contains('\0') {
        return Err("binary_or_too_large");
    }
    Ok(s)
}

impl Workspace {
    pub fn new(root: PathBuf, python: PathBuf) -> io::Result<Self> {
        let root = root.canonicalize()?;
        if !root.is_dir() || root.parent().is_none() || !python.is_absolute() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        Ok(Self {
            root,
            python,
            jobs: Jobs::default(),
            settings: OnceCell::new(),
            temp: OnceCell::new(),
        })
    }
    fn resolve(&self, name: &str, create: bool) -> ToolResult<PathBuf> {
        if name.len() > 512 {
            return Err("bad_path");
        }
        if !name.split('/').all(safe_component) {
            return Err("path_denied");
        }
        let mut path = self.root.clone();
        let mut parts = name.split('/').peekable();
        while let Some(part) = parts.next() {
            path.push(part);
            let last = parts.peek().is_none();
            match fs::symlink_metadata(&path) {
                Ok(meta) if linked(&meta) => return Err("link_denied"),
                Ok(_) if create && last => return Err("exists"),
                Ok(meta) if (last && meta.is_file()) || (!last && meta.is_dir()) => {}
                Err(e) if create && last && e.kind() == io::ErrorKind::NotFound => {}
                _ => return Err("invalid_file"),
            }
        }
        Ok(path)
    }
    fn save(&self, path: &Path, text: &str, pre: Option<&str>) -> ToolResult<()> {
        let mut tmp =
            NamedTempFile::new_in(path.parent().ok_or("bad_path")?).map_err(|_| "temp_failed")?;
        tmp.write_all(text.as_bytes())
            .and_then(|_| tmp.as_file().sync_all())
            .map_err(|_| "write_failed")?;
        if let Some(expected) = pre {
            if digest(&load(path)?) != expected {
                return Err("conflict");
            }
            let perms = fs::metadata(path).map_err(|_| "stat_failed")?.permissions();
            tmp.as_file()
                .set_permissions(perms)
                .map_err(|_| "permissions_failed")?;
            tmp.persist(path).map_err(|_| "replace_failed")?;
        } else {
            tmp.persist_noclobber(path).map_err(|_| "create_failed")?;
        }
        Ok(())
    }
    fn search(&self, pat: &str, query: Option<&str>) -> ToolResult<Value> {
        if pat.is_empty()
            || pat.len() > 128
            || pat.contains("..")
            || pat.contains('\\')
            || pat.contains(':')
            || pat.starts_with('/')
            || pat.matches('*').count() > 6
        {
            return Err("bad_pattern");
        }
        if query.is_some_and(|s| s.is_empty() || s.len() > 512) {
            return Err("bad_query");
        }
        let pattern = glob::Pattern::new(pat).map_err(|_| "bad_pattern")?;
        let options = glob::MatchOptions {
            require_literal_separator: true,
            ..glob::MatchOptions::new()
        };
        let mut hits = Vec::new();
        let mut capped = false;
        let mut bytes = 0;
        let entries = WalkDir::new(&self.root)
            .min_depth(1)
            .max_depth(16)
            .follow_links(false)
            .into_iter()
            .filter_entry(|e| {
                e.file_name().to_str().is_some_and(safe_component)
                    && fs::symlink_metadata(e.path()).is_ok_and(|m| !linked(&m))
            });
        'files: for (n, entry) in entries.enumerate() {
            if n >= 5000 {
                capped = true;
                break;
            }
            let Ok(e) = entry else { continue };
            if !e.file_type().is_file() {
                continue;
            }
            let Ok(rel) = e.path().strip_prefix(&self.root) else {
                continue;
            };
            let path = rel.to_string_lossy().replace('\\', "/");
            if path.len() > 512 || !pattern.matches_with(&path, options) {
                continue;
            }
            if let Some(q) = query {
                let Ok(info) = e.metadata() else { continue };
                if info.len() > MAX as u64 {
                    continue;
                }
                bytes += info.len();
                if bytes > 16 * 1024 * 1024 {
                    capped = true;
                    break;
                }
                let Ok(t) = load(e.path()) else { continue };
                for (i, l) in t.lines().enumerate() {
                    if let Some(pos) = l.find(q) {
                        // Keep context before the match, even when the prefix is multibyte text.
                        let before = 160usize.saturating_sub(q.chars().count()).min(40);
                        let start = l[..pos]
                            .char_indices()
                            .rev()
                            .take(before)
                            .last()
                            .map_or(pos, |(idx, _)| idx);
                        let preview: String = l[start..].chars().take(160).collect();
                        hits.push(json!({"path":path,"line":i+1,"preview":preview}));
                        if hits.len() >= SAMPLES {
                            capped = true;
                            break 'files;
                        }
                    }
                }
            } else if open_regular(e.path()).is_ok() {
                hits.push(json!(path));
                if hits.len() >= SAMPLES {
                    capped = true;
                    break;
                }
            }
        }
        Ok(json!({"matches":hits,"limit_reached":capped}))
    }
    pub fn initialize(&self, params: Value) -> ToolResult<()> {
        let mut settings: Settings = serde_json::from_value(params).map_err(|_| "bad_config")?;
        if let Some(git) = &settings.git_path {
            if !git.is_absolute()
                || !git.is_file()
                || git
                    .canonicalize()
                    .map_err(|_| "bad_git_path")?
                    .starts_with(&self.root)
            {
                return Err("bad_git_path");
            }
        }
        if let Some(dir) = &mut settings.changes_dir {
            if !dir.is_absolute()
                || dir
                    .ancestors()
                    .find_map(|p| p.canonicalize().ok())
                    .is_some_and(|p| p.starts_with(&self.root))
            {
                return Err("bad_changes_dir");
            }
            fs::create_dir_all(&*dir).map_err(|_| "change_storage_failed")?;
            *dir = dir.canonicalize().map_err(|_| "change_storage_failed")?;
            if dir.starts_with(&self.root) {
                return Err("bad_changes_dir");
            }
        }
        self.jobs.initialize(
            Value::Object(std::mem::take(&mut settings.jobs)),
            &self.root,
        )?;
        self.settings
            .set(settings)
            .map_err(|_| "already_initialized")
    }
    fn python_command(&self) -> Command {
        let mut cmd = Command::new(&self.python);
        cmd.env_clear().current_dir(&self.root);
        if let Some(root) = std::env::var_os("SystemRoot") {
            cmd.env("SystemRoot", root);
        }
        cmd
    }
    pub fn run(&self, operation_id: &str, name: &str, args: Value) -> ToolResult<Value> {
        if name != "bg_kill"
            && name != "bg_status"
            && self.root.canonicalize().as_ref().ok() != Some(&self.root)
        {
            return Err("wrong_workspace");
        }
        match name {
            "bg_start" | "bg_status" | "bg_kill" => {
                if name == "bg_start" {
                    if let Some(targets) = args.get("targets") {
                        let paths = targets
                            .as_array()
                            .filter(|p| p.len() == 1)
                            .ok_or("bad_arguments")?;
                        let target = paths[0].as_str().ok_or("bad_arguments")?;
                        open_regular(&self.resolve(target, false)?)?;
                    }
                }
                return self
                    .jobs
                    .run(operation_id, name, args, self.python_command());
            }
            "git_status" | "git_diff" => return self.git(name, args),
            "edit_files" | "write_file" | "apply_patch" => {
                return self.edit(operation_id, name, args)
            }
            "rollback_changes" => return self.rollback(operation_id, args),
            _ => {}
        }
        let a: Args = serde_json::from_value(args).map_err(|_| "bad_arguments")?;
        let path = || a.path.as_deref().ok_or("missing_path");
        match name {
            "read_file" => {
                let data = load(&self.resolve(path()?, false)?)?;
                let start = a.offset.unwrap_or(0);
                let count = a.limit.unwrap_or(80).clamp(1, 200);
                let mut end = start;
                let mut text = String::new();
                for l in data.split_inclusive('\n').skip(start).take(count) {
                    if text.len() + l.len() > 8192 {
                        if text.is_empty() {
                            return Err("line_too_long");
                        }
                        break;
                    }
                    text.push_str(l);
                    end += 1;
                }
                Ok(
                    json!({"text":text,"sha256":digest(&data),"next_offset":end,"truncated":data.lines().count()>end}),
                )
            }
            "grep" => self.search(
                a.pattern.as_deref().unwrap_or("**"),
                Some(&a.query.ok_or("missing_query")?),
            ),
            "glob" => self.search(&a.pattern.ok_or("missing_pattern")?, None),
            "exec_shell" => {
                if a.profile.as_deref() != Some("python_version") {
                    return Err("profile_denied");
                }
                // Fixed argv only. The caller also bounds execution with an RPC deadline.
                let out = self
                    .python_command()
                    .stdin(Stdio::null())
                    .args(["-I", "-S", "--version"])
                    .output()
                    .map_err(|_| "process_failed")?;
                Ok(
                    json!({"exit_code":out.status.code(),"stdout":String::from_utf8_lossy(&out.stdout)}),
                )
            }
            _ => Err("unknown_tool"),
        }
    }
}
