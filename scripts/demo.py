"""Offline three-process acceptance test. Uses only throwaway files and loopback."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
EXE = ".exe" if os.name == "nt" else ""
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fetch(url, token, body=None, expect=200, timeout=30):
    req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
                                 {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        resp = HTTP.open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        resp = exc
    with resp:
        raw = resp.read()
        if resp.status != expect:
            raise RuntimeError((url, resp.status, raw[:512]))
        return json.loads(raw)


def launch(args, env, address):
    p = subprocess.Popen(args, env=env, cwd=ROOT / "agentflow")
    try:
        for _ in range(375):
            if p.poll() is not None:
                raise RuntimeError(f"process exited: {p.returncode}")
            try:
                with HTTP.open(address + "/healthz", timeout=0.3) as resp:
                    resp.read()
                    if resp.status == 200:
                        return p
            except OSError:
                pass
            time.sleep(0.08)
        raise RuntimeError("startup timeout")
    except BaseException:
        stop(p)
        raise


def stop(p):
    if p is not None and p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def exercise(folder, approve):
    workspace = folder / "工作区 with spaces"
    workspace.mkdir()
    (workspace / "说明.txt").write_text("离线测试工程", encoding="utf-8")
    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    gw_url = f"http://127.0.0.1:{gw}"
    api = f"http://127.0.0.1:{ag}"
    cfg = json.loads((ROOT / "gateway/config.example.json").read_text(encoding="utf-8"))
    cfg["listen"] = f"127.0.0.1:{gw}"
    if cfg["projects"] != {"demo": ["fixture"]} or cfg["models"]["fixture"]["protocol"] != "mock":
        raise RuntimeError("demo requires the offline fixture")
    config = folder / "gateway.json"
    config.write_text(json.dumps(cfg), encoding="utf-8")
    token, owner = secrets.token_hex(24), secrets.token_hex(24)
    clean = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "HOME", "USERPROFILE", "LOCALAPPDATA"}}
    env = dict(clean, MIAO_GATEWAY_TOKEN=token, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    gateway_cmd = [ROOT / "bin" / ("miao-gateway"+EXE), "-config", config, "-db", folder/"gateway.db"]
    agent_cmd = [sys.executable, "-m", "miao.server", "--workspace", workspace, "--db", folder/"flow.db",
                 "--port", str(ag), "--gateway", gw_url, "--runner", ROOT/"bin"/("miao-tools"+EXE)]
    g = a = None
    try:
        g = launch(gateway_cmd, env, gw_url)
        fetch(gw_url+"/v1/models", "invalid", expect=401)
        a = launch(agent_cmd, dict(env, MIAO_DAEMON_TOKEN=owner), api)
        submit = api + "/v1/sessions/example/messages"
        message = {"message_id": "m1", "text": "demo"}
        first = fetch(submit, owner, message)
        assert first["state"] == "waiting", first
        run = api + "/v1/runs/" + first["id"]
        op = first["pending"]
        dst = workspace / "结果.txt"
        assert op["body"]["name"] == "write_file" and not dst.exists()
        print("1. Read succeeded. Write paused for owner approval.")
        stop(a)
        assert "fixture" in fetch(gw_url + "/v1/models", token)
        a = launch(agent_cmd, dict(env, MIAO_DAEMON_TOKEN=owner), api)
        assert fetch(submit, owner, message)["pending"]["id"] == op["id"]
        fetch(submit, owner, message | {"message_id": "m2"}, 409)
        fetch(submit, owner, message | {"text": "changed"}, 409)
        print("2. Agent restart preserved approval. Duplicate and competing messages checked.")
        approval_url = run + "/approvals/" + op["id"]
        vote = {"fingerprint": op["fingerprint"], "allow": approve}
        fetch(approval_url, "wrong", vote, 401)
        fetch(approval_url, owner, vote | {"fingerprint": "altered"}, 409)
        end = fetch(approval_url, owner, vote)
        assert end["state"] == "completed", end
        fetch(approval_url, owner, vote, 409)
        events = fetch(run + "/events", owner)
        assert any(e["kind"]=="message" and "离线测试工程" in e["body"]["content"] for e in events)
        dispatched = [e["body"]["name"] for e in events if e["kind"] == "dispatched"]
        assert dispatched == (["read_file", "write_file"] if approve else ["read_file"])
        assert dst.exists() == approve
        if approve:
            assert "AgentFlow" in dst.read_text(encoding="utf-8")
        print("3. Dispatched:", dispatched, "Duplicate approval rejected.")
        stop(g)
        assert fetch(run, owner)["state"] == "completed"
        assert fetch(run + "/events?after=" + str(events[-1]["seq"]), owner) == []
        print("4. Session readable with gateway offline. PASS")
    finally:
        stop(a)
        stop(g)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--approve-demo-write", action="store_true",
                        help="approve creation of one test file only inside the temporary fixture")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("acceptance tests require Python without -O")
    with tempfile.TemporaryDirectory(prefix="miao-smoke-") as tmp:
        exercise(Path(tmp), args.approve_demo_write)
