"""Fresh, keyless startup against the actual loopback services. Never start a cloud service."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import json
import os
import secrets
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from demo import fetch, port, ROOT
from local import services, single_owner
from studio import launch_mode, startup_workspace
import install_rc
import studio


def check_new_window(base):
    """Launch the real argument parser in a fake managed installation with inert clients."""
    root = base / "managed test"
    app = root / "releases" / json.loads((ROOT/"desktop/tauri.conf.json").read_bytes())["version"]
    (app / "bin").mkdir(parents=True)
    (app / "bin" / ("miao-app" + studio.EXE)).touch()
    (root / "config").mkdir()
    manifest = dict(schema=install_rc.FORMAT, active=app.name, previous=None, versions={app.name: "fake"})
    (root / "installation.json").write_text(json.dumps(manifest), encoding="utf8")
    selected = base / "user project"
    selected.mkdir()
    (selected / ".env").write_text("MIAO_STRATA_KEY=ignored", encoding="utf8")
    profile = root / "config" / ".env"
    window = SimpleNamespace(poll=lambda: 0, returncode=0)

    def launch(path, expected):
        argv = ["studio.py", "--from-desktop", "--workspace", str(path)]
        output = StringIO()
        with patch.object(sys,"argv",argv), redirect_stdout(output), redirect_stderr(StringIO()):
            try:
                result = studio.main()
            except SystemExit as exc:
                result = exc.code
            assert result == {"MIAO_READY":0,"MIAO_SETUP":1,"MIAO_PRIVATE":2,"MIAO_MISSING":1}[expected], (expected, result, output.getvalue().strip())
        assert output.getvalue().strip() == expected

    def services(work, state, config, cfg, token, **options):
        assert work == selected and not options["strata"] and not options["demo_reason"]
        assert cfg["roles"]["main"] == ["chosen"] and options["profiles"].name=="profiles.dat"
        assert "MIAO_STRATA_KEY" not in os.environ
        assert "MIAO_OPENAI_KEY" not in os.environ
        assert "synthetic" not in config.read_text(encoding="utf8")
        return nullcontext((window,window))

    with (patch.dict(os.environ, dict.fromkeys(("LOCALAPPDATA","HOME","USERPROFILE"),str(base)), clear=True),
          patch.object(studio, "ROOT", app), patch.object(studio,"services",services),
          patch.object(studio.subprocess, "Popen", return_value=window) as spawn,
          patch.object(sys, "stdin", StringIO())):
        launch(selected,"MIAO_SETUP")
        profile.write_bytes(b"\xff")
        launch(selected,"MIAO_SETUP")
        assert not (app / ".runtime").exists() and not spawn.called
        profile.write_text("MIAO_STRATA_KEY='synthetic'\nMIAO_OPENAI_KEY=skip", encoding="utf-8-sig")
        # Legacy environment settings cannot silently select a provider.
        launch(selected,"MIAO_SETUP")
        with patch.object(studio.gateway_setup, "selected", return_value="chosen"):
            launch(selected,"MIAO_READY")
            assert "MIAO_STRATA_KEY" not in spawn.call_args.kwargs["env"]
            assert "synthetic" not in str(spawn.call_args)
            launch(profile.parent,"MIAO_PRIVATE")
            launch(selected/"missing","MIAO_MISSING")
        assert spawn.call_count == 1 and not (selected / "说明.txt").exists()


def check(base):
    check_new_window(base)
    config=json.loads((ROOT/"gateway/config.example.json").read_bytes())
    flags=SimpleNamespace(offline=False,config=None,cloud=False,google=False,pie=False,cpu_python=None,state=None)
    with patch.dict(os.environ,{"MIAO_STRATA_KEY":"","LOCALAPPDATA":str(base)}):
        why=launch_mode(flags)
        assert why=="no_model"
        flags.cloud=True
        assert launch_mode(flags) is None
        flags.cloud=False
        flags.offline=True
        assert launch_mode(flags)=="explicit"
    state,real=base/"state",base/"trusted"
    state.mkdir()
    real.mkdir()
    (real/"结果.txt").write_text("do not edit", encoding="utf8")
    project=startup_workspace(base,real,why)
    assert (project/"说明.txt").is_file()
    (project/"说明.txt").write_text("keep existing demo",encoding="utf8")
    assert project==startup_workspace(base,None,"explicit")==base/"demo"
    assert (project/"说明.txt").read_text(encoding="utf8")=="keep existing demo"
    assert startup_workspace(base,real,None)==startup_workspace(base,real,"explicit")==real
    assert startup_workspace(base,None,None)==base/"work"
    assert not (real/"说明.txt").exists()
    client,gw=port(),port()
    while client==gw:gw=port()
    config["listen"]="127.0.0.1:"+str(gw)
    profile=base/"profile.json"
    profile.write_text(json.dumps(config),encoding="utf8")
    owner=secrets.token_hex(24)
    started=perf_counter()
    with single_owner(state),services(project,state,profile,config,owner,port=client,demo_reason=why):
        url=f"http://127.0.0.1:{client}/v1/"
        info=fetch(url+"workspace",owner)
        elapsed=(perf_counter()-started)*1000
        assert info["demo"] and info["demo_reason"]==why and info["run_snapshot"]
        assert set(fetch(url+"models",owner))=={"fixture"}
        assert not fetch(url+"sessions",owner)
        first=fetch(url+"sessions/first/messages",owner,dict(message_id="one",text="demo"))
        assert first["state"]=="waiting"
        run=url+"runs/"+first["id"]
        snapshot=fetch(run+"/events?after=0&snapshot=1",owner)
        assert snapshot["run"]==fetch(run,owner)
        assert snapshot["events"]==fetch(run+"/events?after=0",owner)
        edge=snapshot["events"][-1]["seq"]
        ticket=snapshot["run"]["pending"]
        assert ticket["body"]["name"]=="write_file"
        fetch(run+"/approvals/"+ticket["id"],owner,dict(fingerprint=ticket["fingerprint"],allow=False))
        last=fetch(run+f"/events?after={edge}&snapshot=1",owner)
        assert last["run"]["state"]=="completed" and not last["run"]["pending"]
        assert last["events"] and all(row["seq"]>edge for row in last["events"])
        assert not (project/"结果.txt").exists()
        assert (real/"结果.txt").read_text("utf8")=="do not edit"
        fetch(run+"/events?after=-1&snapshot=1",owner,expect=400)
    return dict(keyless=True,profile="demo",service_ready_ms=round(elapsed),before="waiting",after="completed",
                original_events=len(snapshot["events"]),new_events=len(last["events"]),writes=0)


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("run without -O")
    with TemporaryDirectory(prefix="miao-first-") as tmp:
        # Match studio.ROOT even when Windows supplies an 8.3 alias for TEMP.
        print(json.dumps(check(Path(tmp).resolve())))
