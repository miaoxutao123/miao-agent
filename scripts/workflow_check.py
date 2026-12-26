"""Qwen4 acceptance for measured budgets, durable jobs, SSH recovery, skills and Blender."""
import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time

from blender_check import BLENDER_CONFIG, SKILLS, create_fixture
from demo import ROOT, fetch, port
from local import STRATA, services

sys.path.insert(0, str(ROOT / "agentflow/tests"))
from ssh_fixture import ssh_fixture  # noqa: E402


class Fixture:
    def __init__(self, base):
        self.base = base
        self.owner = secrets.token_hex(32)
        self.work = base / "测试工作区"
        self.work.mkdir()
        self.passed = self.models = 0

    @contextmanager
    def start(self, **options):
        cfg = json.loads(STRATA.read_text(encoding="utf-8"))
        gw, ag = port(), port()
        while ag == gw:
            ag = port()
        cfg["listen"] = f"127.0.0.1:{gw}"
        config = self.base / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        self.api = f"http://127.0.0.1:{ag}/v1/"
        with services(self.work, self.base, config, cfg, self.owner, port=ag, strata=True, **options):
            yield

    def request(self, path, data=None, expect=200):
        return fetch(self.api + path, self.owner, data, expect, timeout=180)

    def run(self, title, prompt, *, tools=(), approve=None, state="completed",
            session=None, answer=None, resume=None):
        if resume:
            result = self.request("runs/" + resume + "/resume", {})
        else:
            result = self.request(f"sessions/{session or title}/messages", {
                "message_id": title, "text": prompt, "role_or_model": "role:code"})
        url = "runs/" + result["id"]
        approvals = []
        while result["state"] == "waiting":
            op = result["pending"]
            body = op["body"]
            proposal = (body["name"], body["arguments"])
            assert not approvals and proposal == approve and body.get("binding"), (title, proposal)
            approvals.append(op)
            result = self.request(url + "/approvals/" + op["id"],
                                  {"allow": True, "fingerprint": op["fingerprint"]})
        events = self.request(url + "/events")
        def rows(kind):
            return [e["body"] for e in events if e["kind"] == kind]
        dispatched = [d["name"] for d in rows("dispatched")]
        outcomes = [json.loads(m["content"]) for m in rows("message") if m["role"] == "tool"]
        budgets = rows("context_budget")
        models = rows("model")
        assert (result["state"] == state and dispatched == list(tools)
                and all(o["status"] == "ok" for o in outcomes)
                and (not answer or answer in result.get("answer", ""))), (
                    title, result.get("failure", result.get("answer")), dispatched, outcomes)
        assert budgets and all(b["count_method"] == "strata" for b in budgets), budgets
        if state != "blocked":
            assert models and all(m["model"] == "qwen4" for m in models)
            counts = {b["request_id"]: b for b in budgets}
            for m in models:
                b = counts[m["request_id"]]
                assert b["input_tokens"] + b["max_output_tokens"] <= b["effective_tokens"]
                assert b["input_tokens"] == m["usage"]["prompt_tokens"], (title, b, m["usage"])
            self.models += len(models) - int(bool(resume))
        self.passed += 1
        print("PASS", title, dispatched, state, flush=True)
        return result, [o["result"] for o in outcomes], budgets[-1], rows("checkpoint")

    def wait_for(self, jid, state="succeeded"):
        for _ in range(40):
            status = self.request("jobs/" + jid)
            if status["state"] == state:
                return status
            time.sleep(.15)
        raise AssertionError(status)


def check(f, ssh, marker):
    key = "QT-" + secrets.token_hex(4).upper()
    with f.start(context_tokens=4096):
        f.run("remember", "项目编号为 " + key + "，附录如下。" + "小猫。" * 320 + "不用工具，只回复已记录。")
        _, _, budget, checkpoints = f.run("recall", "小猫。" * 280 + "不用工具，只复述前一轮的完整项目编号。",
                                         session="remember", answer=key)
        assert budget["before_tokens"] > 2048 >= budget["input_tokens"] and budget["fits"]
        assert checkpoints[-1]["trigger"] == "tokens"
        print("window", budget["window_tokens"], "input", budget["before_tokens"], "->", budget["input_tokens"])
        run, _, budget, _ = f.run("oversized", "小猫。" * 1500, state="blocked")
        assert run["steps"] == 0 and run["failure"]["reason"] == "token budget exceeded" and not budget["fits"]

    options = dict(ssh=ssh.config, jobs=ROOT/"agentflow/jobs.example.json",
                   mcp=BLENDER_CONFIG, skills=SKILLS)
    target = "ssh:loopback"
    def remote(profile):
        return "ssh_job_start", {"target": target, "profile": profile}

    with f.start(**options):
        assert f.request("skills")[0]["name"] == "blender-audit"
        _, results, _, _ = f.run("local", "用 bg_start 执行本机 python_info 预设一次，不要查询，返回 job_id。",
            tools=["bg_start"], approve=("bg_start", {"profile": "python_info"}))
        local = results[0]["job_id"]
        status = f.wait_for(local)
        assert "Python " in status["stdout_tail"]
        page = f.request("jobs/" + local + "/logs")
        assert page["text"] == status["stdout_tail"] and page["next_offset"] == status["stdout_bytes"]
        f.request("jobs/" + local + "/logs?stream=invalid", expect=400)
        f.run("skill", "只用 skill_load 加载 blender-audit，告诉我目录预检的预设名，不要执行。",
              tools=["skill_load"], answer="skill_blender_audit")
        _, results, _, _ = f.run("script", "调用 bg_start 启动 skill_blender_audit 目录预检，只启动一次，不用查询。",
            tools=["bg_start"], approve=("bg_start", {"profile": "skill_blender_audit"}))
        audit = f.wait_for(results[0]["job_id"])
        assert json.loads(audit["stdout_tail"])["files"][0]["file"] == "sample.blend"
        inspect = "mcp__blender__inspect_scene"
        _, results, _, _ = f.run("blender", "先用 skill_load 读取 blender-audit 技能，再按说明用 Blender MCP "
             "检查 sample.blend。只回答网格对象完整名称，不做目录预检。",
             tools=["skill_load", inspect], approve=(inspect, {"path": "sample.blend"}), answer=marker)
        scene = results[-1]
        assert scene["faces"] == 6 and scene["triangles"] == 12 and scene["objects"] == [marker]
        print("Blender", scene["blender"], "faces", scene["faces"], "triangles", scene["triangles"])
        start = "使用 ssh_job_start 在 ssh:loopback 提交后台作业 demo_disconnect。只提交一次，不要查询，返回 job_id。"
        _, results, _, _ = f.run("reconnect", start, tools=["ssh_job_start"], approve=remote("demo_disconnect"))
        assert results[0]["reconciled"]
        jid = results[0]["job_id"]
        assert ssh.marker in f.wait_for(jid)["stdout_tail"]
        f.run("query", f"用 ssh_job_status 查询目标 {target} 作业 {jid}，回复标准输出中的完整标记。",
              tools=["ssh_job_status"], answer=ssh.marker)
        _, results, _, _ = f.run("long", start.replace("demo_disconnect", "demo_long"),
                                 tools=["ssh_job_start"], approve=remote("demo_long"))
        long_job = results[0]["job_id"]
        ssh.drop_status = True
        uncertain, _, _, _ = f.run("lost", start, tools=["ssh_job_start"],
                                    approve=remote("demo_disconnect"), state="unknown")
    ssh.drop_status = False
    with f.start(**options):
        assert f.request("jobs/" + local)["state"] == "succeeded"
        assert f.request("jobs/" + local + "/logs?offset=2")["text"] == page["text"][2:]
        assert f.request("jobs/" + long_job)["state"] == "running"
        _, results, _, _ = f.run("resume", "", tools=["ssh_job_start"], resume=uncertain["id"])
        assert results[0]["reconciled"] and results[0]["job_id"] == uncertain["pending"]["id"]
        assert f.wait_for(results[0]["job_id"])["stdout_tail"].strip() == ssh.marker
        assert sum(r["name"] == "ssh_job_start" for r in ssh.job_requests) == 3
        f.run("cancel", f"用 ssh_job_kill 取消 {target} 上的作业 {long_job}。只发起一次，完成后停止。",
              tools=["ssh_job_kill"], approve=("ssh_job_kill", {"target": target, "job_id": long_job}))
        f.wait_for(long_job, "cancelled")
    print(f"{f.passed} scenarios passed, {f.models} Qwen4 generations with matching prompt counts")


async def main():
    with tempfile.TemporaryDirectory(prefix="miao-workflows-") as tmp:
        f = Fixture(Path(tmp))
        marker = create_fixture(f.work)
        async with ssh_fixture(f.base, jobs=True) as ssh:
            await asyncio.to_thread(check, f, ssh, marker)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    asyncio.run(main())
