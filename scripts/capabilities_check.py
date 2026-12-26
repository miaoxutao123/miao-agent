"""Real Qwen4 + Rust jobs + SSH loopback + stdio MCP. No user project or remote host."""
import asyncio
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time

from demo import ROOT, fetch, port
from local import services, STRATA

sys.path.insert(0, str(ROOT / "agentflow/tests"))
from ssh_fixture import ssh_fixture  # noqa: E402


def check(api, owner, ssh):
    def request(path, body=None, expected=200):
        return fetch(api + "/v1/" + path, owner, body, expected, timeout=180)

    def tools(path="tools", body=None):
        names = {s["name"] for s in request(path, body)}
        assert "mcp__lab__lookup" in names and "mcp__lab__count" not in names and "ssh_exec" in names

    rows = []

    def run(label, text, tool=None, args=None, session=None, deny=False, must_contain=None,
            failed=False, disconnect=False):
        start = time.monotonic()
        result = request(f"sessions/{session or label}/messages",
                         {"message_id": label, "text": text, "role_or_model": "role:code"})
        path = "runs/" + result["id"]
        approvals = []
        while result["state"] == "waiting":
            op = result["pending"]
            body = op["body"]
            allow = not deny and not approvals and (body["name"], body["arguments"]) == (tool, args)
            if body["name"] == "ssh_exec":
                assert body["binding"]["host"] == "127.0.0.1"
                assert body["binding"]["command"] == "miao-test " + args["profile"]
            if body["name"] == "mcp__lab__lookup":
                assert body["binding"]["server"] == "lab"
            approvals.append((op["id"], body["name"], body["arguments"], allow))
            result = request(path + "/approvals/" + op["id"],
                             {"fingerprint": op["fingerprint"], "allow": allow})
        events = request(path + "/events")
        models = [e["body"] for e in events if e["kind"] == "model"]
        dispatched = [e["body"]["name"] for e in events if e["kind"] == "dispatched"]
        outcomes = [json.loads(e["body"]["content"]) for e in events
                    if e["kind"] == "message" and e["body"]["role"] == "tool"]
        expected = [] if not tool or deny else [tool]
        statuses = ["denied" if deny else "failed" if failed else "ok"] if tool else []
        if disconnect:
            assert result["state"] == "unknown" and dispatched == [tool] and not outcomes
            assert len(models) == 1 and models[0]["model"] == "qwen4"
            assert request(path + "/resume", {})["state"] == "unknown"
            assert request(path + "/close", {"note": "Test server confirmed receipt"})["state"] == "blocked"
            rows.append(len(models))
            print("PASS", label, "unknown, no replay", flush=True)
            return
        ok = (models and all(m["model"] == "qwen4" for m in models)
              and result["state"] == "completed" and result.get("answer", "").strip()
              and dispatched == expected and [o["status"] for o in outcomes] == statuses
              and (must_contain is None or must_contain in result["answer"]))
        print("PASS" if ok else "FAIL", label, round(time.monotonic()-start, 2), "s", dispatched, flush=True)
        if not ok:
            raise AssertionError((result.get("failure", result.get("answer")), approvals, outcomes))
        rows.append(len(models))
        return events, outcomes[0].get("result") if outcomes else None, approvals

    tools()
    marker = "QR-" + secrets.token_hex(4).upper()
    note = "项目编号为 " + marker + "。以下为附录，无需复述。" + "样本记录。" * 155 + "不要调用工具，只回复已记录。"
    recall = "不用工具，只回复刚才的完整项目编号。"
    run("manual", note)
    checkpoint = request("sessions/manual/compact", {})
    assert checkpoint["compacted"] and marker in checkpoint["summary"]
    assert not request("sessions/manual/compact", {})["compacted"]
    run("recall", recall, session="manual", must_contain=marker)
    run("auto", note)
    events, _, _ = run("auto_recall", recall, session="auto", must_contain=marker)
    auto = next(e["body"] for e in events if e["kind"] == "checkpoint")
    assert auto["trigger"] == "auto" and auto["after_bytes"] < auto["before_bytes"]
    for item in (checkpoint, auto):
        print(item["trigger"], item["before_bytes"], "->", item["after_bytes"], "bytes", flush=True)

    def start(profile):
        _, result, approvals = run(profile, f"用 bg_start 启动 {profile}，只启动一次，不要查询，只回复 job_id。",
                                  "bg_start", {"profile": profile})
        job = result["job_id"]
        assert job == approvals[0][0] and request("jobs")[0]["job_id"] == job
        return job

    def wait_job(job):
        for _ in range(50):
            status = request("jobs/" + job)
            if status["state"] != "running":
                return status
            time.sleep(.1)
        raise AssertionError("job did not finish")

    job = start("demo_count")
    status = wait_job(job)
    assert status["state"] == "succeeded" and status["exit_code"] == 0 and "done" in status["stdout_tail"]
    _, result, _ = run("query", f"请用 bg_status 查询作业 {job}，回答实际状态和输出。",
                       "bg_status", {"job_id": job})
    assert result["job_id"] == job and result["state"] == "succeeded"
    job = start("demo_long")
    assert request("jobs/" + job)["state"] == "running"
    run("cancel", f"请用 bg_kill 终止任务 {job}，只调用一次。", "bg_kill", {"job_id": job})
    assert request("jobs/" + job)["state"] == "cancelled"
    status = wait_job(start("python_syntax"))
    assert status["state"] == "failed" and "broken.py:1: SyntaxError" in status["stderr_tail"]

    prompt = "用 ssh_exec 在目标 ssh:loopback 上执行 probe 预设。只调用一次，成功后回复标准输出，拒绝后就停止。"
    args = {"target": "ssh:loopback", "profile": "probe"}
    run("ssh_denied", prompt, "ssh_exec", args, deny=True)
    assert ssh.seen == []
    _, remote, _ = run("ssh", prompt, "ssh_exec", args, must_contain=ssh.marker)
    assert remote["exit_code"] == 0 and remote["stdout"].strip() == ssh.marker
    assert ssh.seen == ["miao-test probe"]
    for profile in ("fail", "disconnect"):
        response = run("ssh_" + profile, f"使用 ssh_exec，目标 ssh:loopback，预设 {profile}，只调用一次，失败也不要重试。",
                       "ssh_exec", {"target": "ssh:loopback", "profile": profile},
                       failed=profile == "fail", disconnect=profile == "disconnect")
        if profile == "fail":
            assert response[1]["exit_code"] == 7 and "test failure" in response[1]["stderr"]
    assert ssh.seen == ["miao-test probe", "miao-test fail", "miao-test disconnect"]

    run("mcp_deny", "用 MCP 工具查询样品 A17 的库位，拒绝后不要重试。",
        "mcp__lab__lookup", {"code": "A17"}, deny=True)
    for code, slot in [("A17", "RACK-283"), ("B21", "RACK-941")]:
        if code == "B21":
            tools("mcp/reload", {})
        _, item, _ = run("mcp_" + code, f"通过 MCP 工具查询样品 {code} 的库位，只返回库位编号。",
                         "mcp__lab__lookup", {"code": code}, must_contain=slot)
        assert item == {"code": code, "slot": slot}
    print(f"{len(rows)} scenarios passed, {sum(rows)} Qwen4 generations", flush=True)


async def main():
    cfg = json.loads(STRATA.read_text(encoding="utf-8"))
    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    cfg["listen"] = f"127.0.0.1:{gw}"
    owner = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="miao-cap-") as tmp:
        state = Path(tmp)
        work = state / "临时工作区"
        work.mkdir()
        (work / "broken.py").write_text("def broken(:\n", encoding="utf-8")
        config = state / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        async with ssh_fixture(state) as ssh:
            with services(work, state, config, cfg, owner, port=ag, strata=True,
                          ssh=ssh.config, mcp=ROOT / "agentflow/mcp.example.json",
                          context_bytes=2048):
                await asyncio.to_thread(check, f"http://127.0.0.1:{ag}", owner, ssh)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    asyncio.run(main())
