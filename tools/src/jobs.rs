//! Fixed owner-defined commands with private per-job logs and a durable exit receipt.
#[cfg(test)]
mod tests;
pub(crate) mod tree;

use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    cell::{OnceCell, RefCell},
    collections::HashMap,
    fs::{self, File},
    io::{self, Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc,
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};
use tempfile::{NamedTempFile, TempDir};

// Only the runner holds the write end of stdin. Even abrupt runner termination
// closes that pipe. These fixed profiles never spawn descendants or run project code.
const SCRIPT: &str = r#"
import os, sys, threading, time
def watch_owner():
    try:
        os.read(0, 1)
    finally:
        os._exit(125)
threading.Thread(target=watch_owner, daemon=True).start()
profile = sys.argv[1]
if profile == 'python_syntax':
    import ast, stat
    checked = 0
    for entry in os.scandir('.'):
        if entry.name.startswith('.') or not entry.name.endswith('.py'):
            continue
        info = os.stat(entry, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        with open(entry, 'rb') as source:
            data = source.read(2_097_153)
        if len(data) > 2_097_152:
            sys.exit(f'{entry.name}: file too large')
        try:
            ast.parse(data, filename=entry.name)
        except SyntaxError as e:
            sys.exit(f'{entry.name}:{e.lineno}: SyntaxError: {e.msg}')
        checked += 1
    print(f'checked {checked} Python files')
else:
    count, pause = (5, 0.2) if profile == 'demo_count' else (60, 1)
    for i in range(count):
        print('tick', i + 1)
        time.sleep(pause)
    print('done')
"#;

const TAIL_BYTES: u64 = 4096;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    command: String,
    #[serde(default)]
    args: Vec<String>,
    timeout_ms: u64,
}

const TESTS: &[&str] = &["python_unittest", "pytest", "cargo", "go", "npm", "tsc"];

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TestProfile {
    binding: Profile,
    env: HashMap<String, String>,
    #[serde(default)]
    low_integrity: bool,
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Config {
    jobs_dir: Option<PathBuf>,
    #[serde(default)]
    profiles: HashMap<String, Profile>,
    #[serde(default)]
    test_profiles: HashMap<String, TestProfile>,
}

fn builtin(profile: &str) -> Option<Duration> {
    Some(Duration::from_secs(match profile {
        "demo_count" => 5,
        "demo_long" => 120,
        "python_syntax" => 10,
        "python_unittest" => 60,
        _ => return None,
    }))
}

impl Config {
    fn command(
        &self,
        mut python: Command,
        profile: &str,
        target: Option<&str>,
    ) -> Result<(Command, Duration), &'static str> {
        let test = self.test_profiles.get(profile);
        if target.is_some() && test.is_none() {
            return Err("bad_arguments");
        }
        if let Some(timeout) = builtin(profile).filter(|_| test.is_none()) {
            if profile == "python_unittest" {
                python
                    .args([
                        "-I", "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", ".", "-p",
                        "test*.py",
                    ])
                    .stdin(Stdio::null());
            } else {
                python
                    .args(["-I", "-S", "-u", "-X", "utf8", "-c", SCRIPT, profile])
                    .stdin(Stdio::piped());
            }
            return Ok((python, timeout));
        }
        let spec = test
            .map(|test| &test.binding)
            .or_else(|| self.profiles.get(profile))
            .ok_or("profile_denied")?;
        let mut cmd = if spec.command == "{python}" {
            Command::new(python.get_program())
        } else {
            Command::new(&spec.command)
        };
        if let Some(dir) = python.get_current_dir() {
            cmd.current_dir(dir);
        }
        cmd.env_clear().stdin(Stdio::null());
        if let Some(path) = target {
            let stem = path.strip_suffix(".py").ok_or("bad_arguments")?;
            let file = stem.rsplit('/').next().unwrap();
            if !stem
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-' | b'/'))
            {
                return Err("bad_arguments");
            }
            match profile {
                "python_unittest"
                    if file.starts_with("test")
                        && !stem.contains(['/', '-'])
                        && spec.args.last().is_some_and(|s| s == "test*.py") =>
                {
                    cmd.args(&spec.args[..spec.args.len() - 1]).arg(path);
                }
                "pytest" if file.starts_with("test") || file.ends_with("_test") => {
                    cmd.args(&spec.args).arg("--").arg(path);
                }
                _ => return Err("bad_arguments"),
            }
        } else {
            cmd.args(&spec.args);
        }
        if let Some(test) = test {
            cmd.envs(&test.env);
        }
        if let Some(root) = std::env::var_os("SystemRoot") {
            cmd.env("SystemRoot", root);
        }
        Ok((cmd, Duration::from_millis(spec.timeout_ms)))
    }
}

fn save(dir: &Path, status: &Value) -> io::Result<()> {
    let mut tmp = NamedTempFile::new_in(dir)?;
    serde_json::to_writer(&mut tmp, status)?;
    tmp.persist(dir.join("status.json"))?;
    Ok(())
}

fn tail(path: &Path) -> io::Result<(String, u64)> {
    let mut file = File::open(path)?;
    let len = file.metadata()?.len();
    file.seek(SeekFrom::Start(len.saturating_sub(TAIL_BYTES)))?;
    let mut data = Vec::new();
    file.take(TAIL_BYTES).read_to_end(&mut data)?;
    Ok((String::from_utf8_lossy(&data).into_owned(), len))
}

fn supervise(
    mut child: Child,
    tree: tree::Tree,
    cancel: mpsc::Receiver<()>,
    start: Instant,
    timeout: Duration,
) -> io::Result<(&'static str, Option<i32>)> {
    loop {
        let left = timeout.saturating_sub(start.elapsed());
        let signal = cancel.recv_timeout(left.min(Duration::from_millis(25)));
        // A natural exit wins if the cancel arrived after the process finished.
        if let Some(status) = child.try_wait()? {
            let state = if status.success() {
                "succeeded"
            } else {
                "failed"
            };
            return Ok((state, status.code()));
        }
        let state = match signal {
            Err(mpsc::RecvTimeoutError::Timeout) if start.elapsed() < timeout => continue,
            Err(mpsc::RecvTimeoutError::Timeout) => "timed_out",
            _ => "cancelled",
        };
        drop(tree);
        return Ok((state, child.wait()?.code()));
    }
}

struct Job {
    start: Instant,
    running: Value,
    cancel: mpsc::Sender<()>,
    worker: Option<JoinHandle<io::Result<()>>>,
}

impl Job {
    fn launch(
        dir: PathBuf,
        id: &str,
        profile: &str,
        mut cmd: Command,
        timeout: Duration,
        low: bool,
        target: Option<&str>,
    ) -> io::Result<Self> {
        // Reserve an operation ID before launching and never truncate an old receipt.
        fs::create_dir(&dir)?;
        cmd.stdout(File::create(dir.join("stdout.log"))?)
            .stderr(File::create(dir.join("stderr.log"))?);
        let start = Instant::now();
        let (child, tree) = tree::spawn_with_identity(&mut cmd, low)?;
        let mut status = json!({
            "job_id":id, "profile":profile, "pid":child.id(), "state":"running",
            "timeout_ms":timeout.as_millis(), "elapsed_ms":0, "exit_code":null
        });
        if low {
            status["identity"] = json!("low");
        }
        if let Some(path) = target {
            status["targets"] = json!([path]);
        }
        save(&dir, &status)?;
        let running = status.clone();
        let (cancel, rx) = mpsc::channel();
        let worker = thread::spawn(move || {
            let (state, code) = supervise(child, tree, rx, start, timeout)?;
            status["state"] = json!(state);
            status["exit_code"] = json!(code);
            status["elapsed_ms"] = json!(start.elapsed().as_millis());
            save(&dir, &status)
        });
        Ok(Self {
            start,
            running,
            cancel,
            worker: Some(worker),
        })
    }
}

impl Drop for Job {
    fn drop(&mut self) {
        let _ = self.cancel.send(());
        let _ = self.worker.take().unwrap().join();
    }
}

#[derive(Default)]
pub struct Jobs {
    config: OnceCell<Config>,
    active: RefCell<HashMap<String, Job>>,
    // Temporary log files must outlive any active supervisors above.
    temp: OnceCell<TempDir>,
}

impl Jobs {
    pub fn initialize(&self, params: Value, root: &Path) -> Result<(), &'static str> {
        let config: Config = serde_json::from_value(params).map_err(|_| "bad_job_config")?;
        if config.profiles.iter().any(|(name, spec)| {
            name.is_empty()
                || builtin(name).is_some()
                || TESTS.contains(&name.as_str())
                || spec.timeout_ms == 0
                || (spec.command != "{python}" && !Path::new(&spec.command).is_absolute())
        }) || config.test_profiles.iter().any(|(name, test)| {
            !TESTS.contains(&name.as_str())
                || test.binding.timeout_ms == 0
                || !Path::new(&test.binding.command).is_absolute()
        }) {
            return Err("bad_job_config");
        }
        if let Some(dir) = &config.jobs_dir {
            if !dir.is_absolute() {
                return Err("bad_job_directory");
            }
            fs::create_dir_all(dir).map_err(|_| "job_storage_failed")?;
            if dir
                .canonicalize()
                .map_err(|_| "job_storage_failed")?
                .starts_with(root)
            {
                return Err("bad_job_directory");
            }
        }
        self.config.set(config).map_err(|_| "already_initialized")
    }

    fn folder(&self, id: &str) -> Result<PathBuf, &'static str> {
        if id.is_empty()
            || id.len() > 128
            || !id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
        {
            return Err("bad_arguments");
        }
        let config = self.config.get_or_init(Config::default);
        if let Some(dir) = &config.jobs_dir {
            return Ok(dir.join(id));
        }
        if self.temp.get().is_none() {
            self.temp
                .set(tempfile::tempdir().map_err(|_| "job_storage_failed")?)
                .unwrap();
        }
        Ok(self.temp.get().unwrap().path().join(id))
    }

    pub fn run(
        &self,
        op_id: &str,
        name: &str,
        args: Value,
        python: Command,
    ) -> Result<Value, &'static str> {
        let launch = name == "bg_start";
        let key = if launch { "profile" } else { "job_id" };
        let target = if launch && args.get("targets").is_some() {
            Some(
                args["targets"]
                    .as_array()
                    .filter(|v| v.len() == 1)
                    .and_then(|v| v[0].as_str())
                    .ok_or("bad_arguments")?,
            )
        } else {
            None
        };
        let arg = args
            .as_object()
            .filter(|a| a.len() == 1 + usize::from(target.is_some()))
            .and_then(|a| a.get(key))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .ok_or("bad_arguments")?;
        let id = if launch { op_id } else { arg };
        let dir = self.folder(id)?;
        let mut active = self.active.borrow_mut();
        active.retain(|_, job| !job.worker.as_ref().unwrap().is_finished());
        if launch && !dir.exists() {
            let config = self.config.get().unwrap();
            let (cmd, timeout) = config.command(python, arg, target)?;
            let low = config
                .test_profiles
                .get(arg)
                .is_some_and(|t| t.low_integrity);
            let job = Job::launch(dir.clone(), id, arg, cmd, timeout, low, target)
                .map_err(|_| "process_failed")?;
            active.insert(id.to_owned(), job);
        } else if name == "bg_kill" {
            // Drop joins the supervisor and waits for the terminal receipt.
            active.remove(id);
        }
        if !dir.is_dir() {
            return Err("job_not_found");
        }
        // Polling must not hold status.json open while the supervisor replaces it
        // on Windows. Reaping above joins the writer before reading its final receipt.
        let mut status = if let Some(job) = active.get(id) {
            let mut running = job.running.clone();
            running["elapsed_ms"] = json!(job.start.elapsed().as_millis());
            running
        } else {
            serde_json::from_slice(
                &fs::read(dir.join("status.json")).map_err(|_| "job_storage_failed")?,
            )
            .map_err(|_| "job_storage_failed")?
        };
        if launch && (status["profile"] != arg || status["targets"] != args["targets"]) {
            return Err("job_conflict");
        }
        if status["state"] == "running" && !active.contains_key(id) {
            // A stale PID cannot prove liveness, and may belong to another process.
            status["state"] = json!("interrupted");
            save(&dir, &status).map_err(|_| "job_storage_failed")?;
        }
        for stream in ["stdout", "stderr"] {
            let (text, len) =
                tail(&dir.join(format!("{stream}.log"))).map_err(|_| "job_storage_failed")?;
            status[format!("{stream}_tail")] = json!(text);
            status[format!("{stream}_bytes")] = json!(len);
        }
        Ok(status)
    }
}
