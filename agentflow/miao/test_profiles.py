"""Fixed, owner-approved test commands. Workspaces supply code, never command lines."""
from importlib.util import find_spec
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

from .store import Conflict


def executable(name):
    suffix = ".exe" if os.name == "nt" else ""
    for item in os.get_exec_path():
        candidate = Path(item) / (name + suffix)
        if candidate.is_absolute() and candidate.is_file():
            return candidate
    return None


def cargo_executable():
    cargo = executable("cargo")
    rustup = executable("rustup")
    if not cargo or not rustup or cargo.parent != rustup.parent:
        return cargo
    # Resolve a rustup shim before changing HOME and the working directory.
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"SYSTEMROOT", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN", "HOME", "USERPROFILE", "PATH"}}
    try:
        result = subprocess.run([rustup, "which", "cargo"], env=dict(env, RUSTUP_AUTO_INSTALL="0"),
                                cwd=rustup.parent, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    path = Path(os.fsdecode(result.stdout.strip()))
    return path if path.is_absolute() and path.is_file() else None


def discover():
    node = executable("node")
    npm = None
    if node:
        npm = node.parent / "node_modules/npm/bin/npm-cli.js"
        if not npm.is_file() and (shim := executable("npm")):
            npm = shim.resolve()
        if not npm.is_file() or npm.name != "npm-cli.js":
            npm = None
    root = Path(__file__).resolve().parents[2]
    tsc = root / "lsp/node_modules/typescript/bin/tsc"
    if not tsc.is_file():
        tsc = root / "desktop/node_modules/typescript/bin/tsc"
    tsc = Path(os.environ.get("MIAO_TSC_JS", tsc))
    ts_node = node or root / "lsp/node.exe"
    python = sys.executable
    py_args = ["-I", "-B", "-X", "utf8", "-m"]
    tests = [
        ("python_unittest", "Python unittest", python,
         [*py_args, "unittest", "discover", "-s", ".", "-p", "test*.py"], 60),
        ("pytest", "pytest", python if find_spec("pytest") else None,
         [*py_args, "pytest", "-q", "-p", "no:cacheprovider", "-o", "pythonpath=."], 120),
        ("cargo", "Cargo test", cargo_executable(), ["test", "--offline"], 120),
        ("go", "Go test", executable("go"), ["test", "-mod=readonly", "./..."], 120),
        ("npm", "npm test", node if npm else None, [str(npm or ""), "--offline", "test"], 120),
        ("tsc", "TypeScript", ts_node if ts_node.is_file() and tsc.is_absolute() and tsc.is_file() else None,
         [str(tsc), "--noEmit", "--pretty", "false"], 120),
    ]
    return {name: {"name": name, "label": label, "available": bool(exe), "command": str(exe or ""),
                   "args": args, "timeout_ms": seconds * 1000} for name, label, exe, args, seconds in tests}


PROFILES = discover()
IDENTITY = os.environ.get("MIAO_TEST_IDENTITY", "normal")
CACHE = os.environ.get("MIAO_OFFLINE_CACHE", "")


def no_tests(profile, item):
    if profile in ("python_unittest", "pytest"):
        return item["exit_code"] == 5 or (profile == "python_unittest" and "Ran 0 tests in " in item["stderr_tail"])
    if item["exit_code"] != 0 or item.get("stdout_bytes", 0) > 4096:
        return False
    # An empty final doctest or package must not invalidate earlier real tests.
    lines = item["stdout_tail"].splitlines()
    if profile == "cargo":
        counts = [int(m[1]) for line in lines if (m := re.fullmatch(r"running (\d+) tests?", line))]
        return bool(counts) and not any(counts)
    if profile == "go":
        return bool(lines) and all(line.endswith(("[no test files]", "[no tests to run]")) for line in lines)
    return False


def action(name):
    if not isinstance(name, str) or name not in PROFILES or not PROFILES[name]["available"]:
        raise Conflict("test profile unavailable")
    profile = PROFILES[name]
    binding = {"command": profile["command"], "args": list(profile["args"]), "timeout_ms": profile["timeout_ms"]}
    if IDENTITY != "normal":
        binding["identity"] = IDENTITY
    if CACHE and name in ("cargo", "go", "npm"):
        binding["cache"] = CACHE
    return {"name": "bg_start", "arguments": {"profile": name}, "binding": binding}


def targeted(profile, paths):
    if (profile not in ("python_unittest", "pytest") or not isinstance(paths, list) or len(paths) != 1
            or not isinstance(paths[0], str) or not PROFILES[profile]["available"]):
        return None
    path = paths[0]
    pattern = r"test[a-zA-Z0-9_]*\.py" if profile == "python_unittest" else (
        r"(?:[a-zA-Z0-9_-]+/)*(?:test[a-zA-Z0-9_-]*|[a-zA-Z0-9_-]+_test)\.py")
    if not re.fullmatch(pattern, path) or len(path) > 512:
        return None
    operation = action(profile)
    operation["arguments"]["targets"] = [path]
    binding = operation["binding"]
    binding["targets"] = [path]
    if profile == "python_unittest":
        binding["args"][-1] = path
    else:
        binding["args"].extend(["--", path])
    return operation


def _directory(path):
    path.mkdir(parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise Conflict("unsafe test directory")


def _build_directory(runner):
    state = runner.jobs_dir.parent.resolve()
    build = state / "build"
    if not state.is_absolute() or build.is_relative_to(runner.root):
        raise Conflict("test directory inside workspace")
    _directory(build)
    if IDENTITY == "normal":
        return build
    if IDENTITY != "low" or os.name != "nt":
        raise Conflict("unsupported test identity")
    # Label only the fresh private directory. Never relabel an existing tree.
    private = build / "low"
    if not private.exists():
        with tempfile.TemporaryDirectory(dir=build) as scratch:
            staged = Path(scratch) / "low"
            staged.mkdir()
            tool = Path(os.environ["SystemRoot"]) / "System32/icacls.exe"
            try:
                subprocess.run([tool, staged, "/setintegritylevel", "(OI)(CI)L"], check=True,
                               capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
                               env={"SystemRoot": os.environ["SystemRoot"]})
            except (OSError, subprocess.SubprocessError) as exc:
                raise Conflict("cannot prepare low-integrity build directory") from exc
            staged.rename(private)
    _directory(private)
    return private


# Only dependency payloads. User profiles, Cargo config and npmrc stay outside.
SEEDS = ("cargo-home/registry/index", "cargo-home/registry/cache", "go/pkg/mod/cache/download",
         "npm-cache/_cacache", "node_modules")


def _cache_directory(build, workspace):
    if not CACHE:
        return build
    source = Path(CACHE)
    if (not source.is_absolute() or not source.is_dir() or source.resolve().is_relative_to(workspace)
            or source.resolve().is_relative_to(build) or build.is_relative_to(source.resolve())):
        raise Conflict("invalid offline cache")
    target = build / ("deps-" + sha256(CACHE.encode()).hexdigest()[:16])
    if target.exists():
        _directory(target)
        return target
    with tempfile.TemporaryDirectory(dir=build) as scratch:
        staged = Path(scratch) / "deps"
        for key in SEEDS:
            folder = source / key
            if not folder.is_dir():
                continue
            if folder.resolve() != folder:
                raise Conflict("link in offline cache")
            for current, dirs, files in os.walk(folder, onerror=_cache_error):
                current = Path(current)
                destination = staged / current.relative_to(source)
                destination.mkdir(parents=True, exist_ok=True)
                for name in dirs + files:
                    entry = current / name
                    info = entry.lstat()
                    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
                        raise Conflict("link in offline cache")
                    if stat.S_ISREG(info.st_mode):
                        shutil.copyfile(entry, destination / name)
        if not staged.exists():
            raise Conflict("no supported dependencies in offline cache")
        staged.rename(target)
    return target


def _cache_error(exc):
    raise Conflict("offline cache unreadable") from exc


def configure(runner):
    """Use the same command snapshot for approvals and the private Runner pipe."""
    build = _build_directory(runner)
    deps = _cache_directory(build, runner.root)
    home, tmp = build / "home", build / "tmp"
    for directory in (home, tmp):
        _directory(directory)
    base_env = {"HOME": home, "USERPROFILE": home, "TEMP": tmp, "TMP": tmp, "TMPDIR": tmp,
                "APPDATA": home, "LOCALAPPDATA": home, "LANG": "C.UTF-8"}
    if os.name == "nt":
        system = Path(os.environ["SystemRoot"]) / "System32"
        base_env["COMSPEC"] = system / "cmd.exe"
    else:
        system = Path("/usr/bin")
    tests = {}
    for name, profile in PROFILES.items():
        if not profile["available"]:
            continue
        binding = action(name)["binding"]
        path = [Path(binding["command"]).parent, system]
        env = base_env.copy()
        if name == "cargo":
            if compiler := executable("gcc") or executable("cc"):
                path.insert(1, compiler.parent)
            env.update(CARGO_HOME=deps / "cargo-home", CARGO_TARGET_DIR=build / "target",
                       CARGO_NET_OFFLINE="true")
        elif name == "go":
            env.update(GOPATH=deps / "go", GOCACHE=build / "go-cache", GOENV="off",
                       GOTOOLCHAIN="local", GOPROXY="off", GOSUMDB="off", GOTELEMETRY="off")
        elif name == "npm":
            env.update(NPM_CONFIG_CACHE=deps / "npm-cache", NPM_CONFIG_OFFLINE="true")
            if CACHE:
                env["NODE_PATH"] = deps / "node_modules"
        elif name == "pytest":
            env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        env["PATH"] = os.pathsep.join(map(str, dict.fromkeys(path)))
        tests[name] = {"binding": {k: binding[k] for k in ("command", "args", "timeout_ms")},
                       "low_integrity": IDENTITY == "low", "env": {k: str(v) for k, v in env.items()}}
    runner.config["test_profiles"] = tests
