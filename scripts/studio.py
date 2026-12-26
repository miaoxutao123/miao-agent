"""Launch a private AgentFlow instance and one or both first-party clients."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from demo import EXE, ROOT, fetch, port
from install_rc import local, managed_root
from local import STRATA, WorkspaceLocked, services, single_owner
from contextlib import nullcontext
import extensions_setup
from providers import CLOUD
import features_b7
import gateway_setup
import voice_runtime_b8


def workspace_state(work, project, state=None, *, desktop=False):
    """Return the stable per-directory state location. Never use a state tree as a new project."""
    base = (ROOT / ".runtime").resolve()
    digest = hashlib.sha256(os.path.normcase(str(work)).encode()).hexdigest()[:16]
    state = (state or base / f"{project}-{digest}").resolve()
    if not work.is_dir() or work.is_relative_to(state) or state.is_relative_to(work) or ROOT.is_relative_to(work):
        raise ValueError("Keep the workspace separate from the application and its state.")
    if desktop and (work.is_relative_to(ROOT) and work != base / "work" or work == Path.home().resolve()):
        raise ValueError("Select a project directory outside the application or your home root.")
    return state


def launch_mode(args):
    """Opt in to cloud providers explicitly. Never route an unconfigured PC to the network."""
    if args.offline:
        return "explicit"
    if args.config or args.cloud or args.google or args.pie or args.cpu_python:
        return None
    return "no_model"


def startup_workspace(base, requested, demo_reason):
    # Missing credentials must never cause the mock tool calls to target a real project.
    if demo_reason == "no_model" or (demo_reason and not requested):
        work = base / "demo"
        if not local(base) or not local(work):
            raise ValueError("The demo directory must not be redirected.")
        work.mkdir(parents=True, exist_ok=True)
        sample = work / "说明.txt"
        try:
            with sample.open("x", encoding="utf-8") as out:
                out.write("离线工作区")
        except FileExistsError:
            pass
    elif requested:
        work = requested
    else:
        work = base / "work"
        work.mkdir(parents=True, exist_ok=True)
    return work.resolve(strict=True)


def main():
    # Restart only after Windows clients, both local services and the lock are gone.
    restarted = False
    while True:
        result = launch_once(restarted)
        if result != 77:
            return result
        restarted = True


def launch_once(restarted):
    cli = argparse.ArgumentParser(description=__doc__)
    ui = cli.add_mutually_exclusive_group()
    ui.add_argument("--tui", action="store_true")
    ui.add_argument("--both", action="store_true")
    source = cli.add_mutually_exclusive_group()
    source.add_argument("--offline", action="store_true", help="mock provider; single mode only")
    source.add_argument("--config", type=Path, help="trusted gateway configuration")
    source.add_argument("--cloud", action="store_true", help="use the legacy multi-model example profile")
    cli.add_argument("--stay", action="store_true", help="keep services alive when the last UI closes")
    source_dir = cli.add_mutually_exclusive_group()
    source_dir.add_argument("--workspace", type=Path)
    source_dir.add_argument("--recent", help=argparse.SUPPRESS)
    cli.add_argument("--from-desktop", action="store_true", help=argparse.SUPPRESS)
    cli.add_argument("--state", type=Path)
    cli.add_argument("--context-tokens", type=int)
    search = cli.add_mutually_exclusive_group()
    search.add_argument("--mcp", type=Path)
    search.add_argument("--anysearch", action="store_const", dest="mcp", const=ROOT/"agentflow/mcp.anysearch.json")
    for name in ("ssh", "skills", "jobs"):
        cli.add_argument("--" + name, type=Path)
    features_b7.flags(cli)
    voice_runtime_b8.flags(cli)
    args = cli.parse_args()
    app = ROOT / "bin" / ("miao-app" + EXE)
    if not args.tui and not app.is_file():
        cli.error("Missing desktop build. Run python desktop/build.py or use --tui.")

    base = ROOT / ".runtime"
    catalog = base / "workspaces.sqlite"
    if args.recent:
        sys.path.insert(0, str(ROOT / "agentflow"))
        from miao.workspace_hub import Catalog
        try:
            args.workspace = Catalog(catalog).resolve(args.recent)
        except (OSError, ValueError):
            print("MIAO_MISSING", flush=True)
            return 1
    try:
        installed = managed_root(ROOT)
        profile_file = gateway_setup.settings_file()
        standard = gateway_setup.default_launch(args)
        active = gateway_setup.selected(profile_file) if standard else ""
        demo_reason = None if active else launch_mode(args)
        if args.from_desktop and demo_reason == "no_model":
            raise ValueError("A project window needs a default model.")
    except (OSError, ValueError, KeyError, TypeError):
        if not args.from_desktop:
            cli.error("无法读取本机配置，请检查安装目录和模型配置。")
        print("MIAO_SETUP", flush=True)
        return 1
    args.offline = bool(demo_reason)
    try:
        work = startup_workspace(base, args.workspace, demo_reason)
    except (OSError, ValueError):
        if args.from_desktop:
            print("MIAO_MISSING", flush=True)
            return 1
        cli.error("无法打开工作区，请检查目录是否存在、有权限访问，且演示目录未被重定向。")
    config_source = CLOUD if args.cloud else args.config or (ROOT/"gateway/config.example.json" if args.offline else STRATA)
    cfg = gateway_setup.config(active) if active else json.loads(config_source.read_text(encoding="utf-8-sig"))
    if cfg["clients"]["agent"]["token_env"] != "MIAO_GATEWAY_TOKEN":
        cli.error("Use MIAO_GATEWAY_TOKEN for the agent client.")
    project = cfg["clients"]["agent"]["project"]
    try:
        if installed and work.is_relative_to(installed / "config"):
            raise ValueError("Keep the installation profile outside the workspace.")
        state = workspace_state(work, project, args.state, desktop=args.from_desktop)
    except ValueError as exc:
        if args.from_desktop:
            print("MIAO_PRIVATE", flush=True)
        cli.error(str(exc))
    if config_source.resolve().is_relative_to(work) or profile_file.is_relative_to(work):
        cli.error("Keep gateway configuration outside the workspace.")
    state.mkdir(parents=True, exist_ok=True)
    gw, ag = port(), port()
    while ag == gw:
        ag = port()
    cfg["listen"] = f"127.0.0.1:{gw}"
    token = secrets.token_urlsafe(32)
    if args.cpu_python and args.models.resolve().is_relative_to(work):
        cli.error("Keep CPU model files outside the workspace.")
    if args.voice_python and args.voice_root.resolve().is_relative_to(work):
        cli.error("Keep voice model files outside the workspace.")
    # The explicit offline profile never starts managed third-party tools.
    extras = nullcontext() if demo_reason else extensions_setup.configured(args,work,profile_file.with_name("extensions.dat"))
    with single_owner(state), features_b7.configure(cfg,args), voice_runtime_b8.configure(cfg,args), extras:
        config = state / "launch.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        with services(work, state, config, cfg, token, port=ag, strata=not (active or args.offline or args.config),
                      profiles=profile_file if active else None,
                      demo_reason=demo_reason,
                      context_tokens=args.context_tokens, ssh=args.ssh, mcp=args.mcp,
                      jobs=args.jobs, skills=args.skills, cloud=args.cloud,
                      catalog=None if args.state or args.config or args.offline or args.cloud else catalog) as (gateway, daemon):
            # The owner secret remains in the clients' process environment.
            secret_names = {v.upper() for item in [*cfg["models"].values(), *cfg["clients"].values()]
                            for k, v in item.items() if k in ("key_env", "token_env") and v}
            client = {k: v for k, v in os.environ.items() if k.upper() not in secret_names
                      and not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_", "ANYSEARCH_"))}
            can_restart = standard and not args.both and not args.tui
            client.update(MIAO_DAEMON_TOKEN=token, MIAO_PORT=str(ag), PYTHONUTF8="1",
                          MIAO_SETUP_FILE=str(profile_file), MIAO_SETUP_EXE=str(gateway_setup.GATEWAY),
                          MIAO_SETUP_ACTIVE=active, MIAO_SETUP_RESTART="1" if can_restart else "0")
            if not args.from_desktop:
                if demo_reason=="no_model":
                    print("尚未选择默认模型，已打开独立演示。请在「模型与 API」添加模型并重启。",flush=True)
                print(f"Miao · {project} · {work}\nState · {state}", flush=True)
            windows = []
            try:
                choice = "b" if args.both else "t" if args.tui else "a"
                while True:
                    windows.clear()
                    if choice in ("a", "b"):
                        windows.append(subprocess.Popen([app], cwd=ROOT, env=client))
                        if args.from_desktop and not restarted:
                            print("MIAO_READY", flush=True)
                    if choice in ("t", "b"):
                        windows.append(subprocess.Popen([sys.executable, "-X", "utf8", "-m", "miao.tui"],
                                                        cwd=ROOT/"agentflow", env=client))
                    while any(p.poll() is None for p in windows):
                        if gateway.poll() is not None or daemon.poll() is not None:
                            raise SystemExit("Local service stopped unexpectedly.")
                        time.sleep(.3)
                    result = max(p.returncode for p in windows)
                    if result or not sys.stdin.isatty():
                        return 1 if result == 77 and not can_restart else result
                    status = fetch(f"http://127.0.0.1:{ag}/v1/activity", token)
                    if not args.stay and not any(status.values()):
                        return result
                    print(f"服务常驻 · 活动运行 {len(status['runs'])} · 本机作业 {len(status['local_jobs'])} · 值守组 {len(status.get('watches', []))}")
                    for key in ("runs", "local_jobs", "watches"):
                        if status.get(key):
                            print(key, *status[key])
                    while True:
                        choice = input("A 桌面 / T 终端 / B 双端 / Q 停止服务及本机作业 > ").strip().lower()
                        if choice == "q":
                            return result
                        if choice == "t" or choice in ("a", "b") and app.is_file():
                            break
            except (KeyboardInterrupt, EOFError):
                return 130
            finally:
                for proc in windows:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except WorkspaceLocked:
        if "--from-desktop" in sys.argv:
            print("MIAO_LOCKED", flush=True)
        raise
