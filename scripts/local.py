"""Start a persistent, single-project development instance. Ctrl+C stops both processes."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from demo import EXE, ROOT, fetch, launch, stop
from providers import CLOUD, cloud_settings
from anysearch_key import for_mcp


STRATA = ROOT / "gateway/config.strata.json"


def strata_key():
    key=os.environ.get("MIAO_STRATA_KEY","").strip()
    if key:
        return key
    base=Path(os.environ.get("LOCALAPPDATA",Path.home()/"AppData/Local"))
    try:
        return (base/"Qwen4Api/api-key.txt").read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return ""


def strata_settings():
    """Only send this provider key to the local Strata endpoint."""
    key=strata_key()
    if not key:
        raise SystemExit("未找到本机 Strata 配置。先启动 Strata，或使用 Miao.cmd --offline 进入离线演示。")
    return {"MIAO_STRATA_KEY": key, "MIAO_STRATA_MODEL": "qwen4-35b-a3b",
            "MIAO_STRATA_URL": "http://127.0.0.1:17893/v1/chat/completions"}


def openai_settings(local_key):
    """Only the explicit hybrid profile opts into the official endpoint."""
    explicit = os.getenv("MIAO_OPENAI_KEY")
    key = (explicit or os.getenv("OPENAI_API_KEY") or "").strip()
    if not key:
        raise SystemExit("Set MIAO_OPENAI_KEY for the hybrid profile")
    if key == local_key.strip():
        raise SystemExit("OpenAI credential matches Strata. Set a separate MIAO_OPENAI_KEY. No request sent.")
    if not explicit and os.getenv("OPENAI_BASE_URL", "").rstrip("/") not in ("", "https://api.openai.com/v1"):
        raise SystemExit("Custom OPENAI_BASE_URL detected. Set MIAO_OPENAI_KEY for the official API.")
    return {"MIAO_OPENAI_KEY": key, "MIAO_OPENAI_URL": "https://api.openai.com/v1/chat/completions",
            "MIAO_GPT54_MINI": "gpt-5.4-mini", "MIAO_GPT5_MINI": "gpt-5-mini"}


class WorkspaceLocked(SystemExit):
    """The launcher already owns this project's state."""


@contextmanager
def single_owner(state):
    # A second instance must not reconcile a live daemon's operations as interrupted.
    with (state / "instance.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise WorkspaceLocked("This workspace is already open. Use --both to launch both clients.") from exc
        yield


def supervise(start, max_restarts=0):
    """Restart the service pair on a crash, never on an owner shutdown."""
    for attempt in range(max_restarts + 1):
        with start() as (gateway, daemon):
            print(f"AgentFlow ready (restart {attempt}/{max_restarts}). Ctrl+C to stop.", flush=True)
            while gateway.poll() is None and daemon.poll() is None:
                time.sleep(.5)
            if daemon.poll() == 0:
                return
        if attempt == max_restarts:
            raise SystemExit("Local service exited unexpectedly. Restart allowance exhausted.")
        time.sleep(min(2 ** attempt, 10))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--max-restarts", type=int, choices=range(11), default=0,
                        help="restart a crashed service pair, keeping the same state directory")
    parser.add_argument("--context-bytes", type=int)
    parser.add_argument("--context-tokens", type=int)
    parser.add_argument("--jobs", type=Path)
    parser.add_argument("--skills", type=Path)
    parser.add_argument("--ssh", type=Path)
    search = parser.add_mutually_exclusive_group()
    search.add_argument("--mcp", type=Path)
    search.add_argument("--anysearch", action="store_const", dest="mcp", const=ROOT/"agentflow/mcp.anysearch.json")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--config", type=Path, default=ROOT / "gateway/config.example.json")
    source.add_argument("--strata", action="store_true", help="use local Qwen4 via Strata")
    source.add_argument("--cloud", action="store_true", help="opt in to Strata, Kimi Coding and OpenAI Responses")
    args = parser.parse_args()
    work = args.workspace.resolve(strict=True)
    state = args.state.resolve()
    config = CLOUD if args.cloud else STRATA if args.strata else args.config
    cfg = json.loads(config.read_text(encoding="utf-8"))
    if not work.is_dir() or state.is_relative_to(work) or work.is_relative_to(state):
        parser.error("workspace and state must be separate directories")
    owner = os.environ.get("MIAO_DAEMON_TOKEN", "")
    if len(owner) < 24:
        parser.error("set MIAO_DAEMON_TOKEN to a random token with 24+ characters")
    state.mkdir(parents=True, exist_ok=True)
    client = cfg["clients"]["agent"]
    if not cfg["listen"].startswith("127.0.0.1:") or client["token_env"] != "MIAO_GATEWAY_TOKEN":
        parser.error("use the agent client, loopback and MIAO_GATEWAY_TOKEN with this launcher")
    def start():
        return services(work, state, config, cfg, owner, strata=args.strata, ssh=args.ssh,
                        mcp=args.mcp, context_bytes=args.context_bytes, jobs=args.jobs,
                        skills=args.skills, context_tokens=args.context_tokens, cloud=args.cloud)

    with single_owner(state):
        try:
            supervise(start, args.max_restarts)
        except KeyboardInterrupt:
            pass


@contextmanager
def services(work, state, config, cfg, owner, port=8722, strata=False,
             ssh=None, mcp=None, context_bytes=None, jobs=None, skills=None, context_tokens=None, cloud=False, catalog=None, demo_reason=None, profiles=None):
    gateway_url = "http://" + cfg["listen"]
    extra = ["--generations", str(cfg["max_inflight"] + cfg.get("max_queue", 0))]
    if catalog:
        extra.extend(["--workspace-catalog", catalog])
    if "review" in cfg["roles"]:
        extra.extend(["--review-selector", "role:review"])
    for option, path in (("--ssh", ssh), ("--mcp", mcp), ("--jobs", jobs), ("--skills", skills)):
        if path:
            extra.extend([option, path.resolve(strict=True)])
    if context_tokens is not None:
        extra.extend(["--context-tokens", str(context_tokens)])
    strata = strata or any(m.get("url_env") == "MIAO_STRATA_URL" for m in cfg["models"].values())
    if strata and context_bytes is None:
        context_bytes = 512000
    if context_bytes is not None:
        extra.extend(["--context-bytes", str(context_bytes)])
    common = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "HOME", "USERPROFILE", "LOCALAPPDATA"}}
    common.update(MIAO_GATEWAY_TOKEN=secrets.token_urlsafe(32), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    gateway_env = common.copy()
    if cfg.get("gemini_speech") or "embed-google" in cfg.get("models",{}):
        from providers import google_settings
        if (ROOT/".env").resolve().is_relative_to(work.resolve()):
            raise SystemExit("Application credentials must be outside the workspace.")
        gateway_env.update(google_settings())
    if cfg.get("sensevoice"):
        gateway_env.update({key:os.environ[key] for key in ("MIAO_SENSEVOICE_URL","MIAO_SENSEVOICE_TOKEN")})
    if cfg.get("windows_speech"):
        gateway_env.update({k:os.environ[k] for k in ("APPDATA","ProgramFiles","ProgramData","COMSPEC") if k in os.environ})
    for item in [*cfg["clients"].values(), *cfg["models"].values()]:
        for field in ("url_env", "key_env", "model_env", "token_env"):
            name = item.get(field)
            if name and name.upper() == "ANYSEARCH_API_KEY":
                raise ValueError("AnySearch credentials are reserved for the MCP host")
            if name and name not in common and name in os.environ:
                gateway_env[name] = os.environ[name]
    if strata:
        gateway_env.update(strata_settings())
    if cloud:
        if (ROOT / ".env").resolve().is_relative_to(work.resolve()):
            raise SystemExit("Keep application credentials outside the workspace")
        kimi_only = not any(m.get("key_env") == "MIAO_OPENAI_KEY" for m in cfg["models"].values())
        gateway_env.update(cloud_settings(gateway_env["MIAO_STRATA_KEY"], kimi_only=kimi_only))
    elif any(m.get("key_env") == "MIAO_OPENAI_KEY" for m in cfg["models"].values()):
        gateway_env.update(openai_settings(gateway_env.get("MIAO_STRATA_KEY", "")))
    toolchain = {k: os.environ[k] for k in ("ProgramFiles", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN", "MIAO_TSC_JS",
                                            "MIAO_TEST_IDENTITY", "MIAO_OFFLINE_CACHE",
                                            "MIAO_GOPLS", "MIAO_RUST_ANALYZER")
                 if k in os.environ}
    for key in ("MIAO_APP_PYTHON","MIAO_BLENDER","ProgramFiles(x86)","ProgramData","APPDATA","COMSPEC"):
        if os.environ.get(key):toolchain[key]=os.environ[key]
    if profiles:
        toolchain["MIAO_QUICK_MODEL"] = cfg["roles"]["main"][0]
    if demo_reason:
        toolchain["MIAO_DEMO_REASON"]=demo_reason
    search = for_mcp(mcp, work)
    if mcp:
        from extensions_setup import runtime_env
        search.update(runtime_env(mcp))
    g = a = None
    try:
        g = launch([ROOT/"bin"/("miao-gateway"+EXE), "-config", config.resolve(),
                    "-db", state/"gateway.db", *(["-profiles", profiles] if profiles else [])], gateway_env, gateway_url)
        a = launch([sys.executable, "-m", "miao.server", "--workspace", work,
                    "--db", state/"flow.db", "--project", cfg["clients"]["agent"]["project"], "--port", str(port),
                    "--gateway", gateway_url, "--runner", ROOT/"bin"/("miao-tools"+EXE), *extra],
                   dict(common, **toolchain, **search, MIAO_DAEMON_TOKEN=owner,
                        MIAO_VARIABLE_DB=str(ROOT / ".runtime" / "variables.sqlite3"), USERNAME=os.environ.get("USERNAME", "miao")),
                   f"http://127.0.0.1:{port}")
        yield g, a
    finally:
        if a is not None and a.poll() is None:
            try:
                fetch(f"http://127.0.0.1:{port}/v1/shutdown", owner, {}, timeout=8)
                a.wait(8)
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                pass
        stop(a)
        stop(g)


if __name__ == "__main__":
    main()
