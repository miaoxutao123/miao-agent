"""Real model routing on temporary synthetic inputs. No user files or publication."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

import httpx

from demo import ROOT, fetch, port, stop
from local import STRATA, services, strata_settings
from providers import CLOUD, credentials


def credential_status(path=None):
    """Report presence and separation only. Never contact a provider."""
    profile = credentials(path or ROOT / ".env")
    key = profile["MIAO_OPENAI_KEY"]
    generic = os.getenv("OPENAI_API_KEY", "").strip()
    try:
        local = strata_settings()["MIAO_STRATA_KEY"].strip()
    except OSError:
        local = None
    return {"dedicated_present": bool(key), "generic_present": bool(generic),
            "cloud_ready": all(profile.values()) and bool(local) and len({*profile.values(), local}) == 3,
            "strata_present": bool(local), "generic_matches_strata": bool(generic and generic == local),
            "dedicated_distinct": bool(key and local and key != local)}


@contextmanager
def local_worker(server, model):
    address = port()
    base = f"http://127.0.0.1:{address}"
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA"}}
    proc = subprocess.Popen([server, "--host", "127.0.0.1", "--port", str(address),
                             "-m", model, "-a", "local-worker", "-t", "4", "-c", "8192",
                             "-np", "1", "-ngl", "0", "--no-webui"], env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with httpx.Client(trust_env=False, timeout=1) as client:
            for _ in range(300):
                if proc.poll() is not None:
                    raise SystemExit("llama-server exited during startup")
                try:
                    if client.get(base + "/health").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(.1)
            else:
                raise SystemExit("llama-server startup timeout")
        os.environ.update(MIAO_SMALL_URL=base + "/v1/chat/completions", MIAO_SMALL_MODEL="local-worker")
        cfg = json.loads(STRATA.read_text(encoding="utf-8"))
        cfg.update(max_inflight=2, max_queue=6)
        cfg["models"]["qwen4"]["max_inflight"] = 1
        cfg["projects"]["strata"].append("small")
        cfg["models"]["small"] = dict(protocol="openai_chat", tools=False, token_counter="byte_estimate",
                                      url_env="MIAO_SMALL_URL", model_env="MIAO_SMALL_MODEL",
                                      temperature=0, max_inflight=1, window_tokens=8192,
                                      price={"input_micros_per_million": 0, "output_micros_per_million": 0})
        yield cfg
    finally:
        stop(proc)


@contextmanager
def cloud(mixed=False, kimi=False):
    source = CLOUD if mixed else ROOT / "gateway/config.hybrid.example.json"
    cfg = json.loads(source.read_text(encoding="utf-8"))
    if kimi:
        cfg["projects"]["cloud"] = ["qwen4", "k3.2-flash"]
        cfg["models"] = {k: cfg["models"][k] for k in cfg["projects"]["cloud"]}
    if cfg["project_budget_micros"][cfg["clients"]["agent"]["project"]] != 1_000_000:
        raise SystemExit("expected a 1 USD test cap")
    yield cfg


def cross_review(work, url, token, auditor):
    from coding_check import decide, require_edit
    from parallel_check import test_approval

    def api(path, body=None):
        return fetch(url + "/" + path, token, body, timeout=240)

    before = "def add(a, b):\n    return a - b\n"
    expected = before.replace("a - b", "a + b")
    (work / "maths.py").write_bytes(before.encode())
    (work / "test_maths.py").write_bytes(
        b"import unittest\nfrom maths import add\n\nclass Addition(unittest.TestCase):\n"
        b"    def test_add(self):\n        self.assertEqual(add(7, 3), 10)\n"
        b"        self.assertEqual(add(-4, -1), -5)\n")
    run = api("sessions/cross/messages", {
        "message_id": "cross", "mode": "isolated", "role_or_model": "model:qwen4",
        "max_reworks": 0, "review_model": "qwen4", "audit_model": auditor,
        "text": "Fix addition in maths.py. One edit only. Read maths.py and replace a - b with a + b. "
                "Keep formatting. Use edit_files with expected_sha256 set to read. Automatic tests follow."})
    branch = Path(run["isolation"]["workspace"])
    require_edit(run, branch, {"maths.py": expected})
    check = decide(api, run, True)
    test_approval(check)
    done = decide(api, check, True)
    assert done["state"] == "completed" and not done["published"], done.get("failure")
    assert (work / "maths.py").read_bytes() == before.encode()
    assert (branch / "maths.py").read_bytes() == expected.encode()
    review = done["review"]
    votes = review["votes"]
    assert [v["model"] for v in votes] == ["qwen4", auditor]
    assert len({v["packet_hash"] for v in votes}) == 1 and len({v["request_id"] for v in votes}) == 2
    assert (review["verdict"] == "pass") == all(v["verdict"] == "pass" for v in votes)
    row, = api("quality/history?limit=1")["runs"]
    assert row["run_id"] == done["id"] and row["full_passed"] and row["models"] == ["qwen4", auditor]
    assert row["workers"] == ["qwen4"]
    assert row["review_passed"] == (review["verdict"] == "pass")
    if not row["review_passed"]:
        print("Reviewer feedback", review["summary"][:480])
    return {"votes": {v["model"]: v["verdict"] for v in votes}, "verdict": review["verdict"],
            "same_input": True, "full_passed": True, "published": False, "tokens": row["total_tokens"]}


def exercise(work, api, token, cloud_test, dual=False, mixed=False, kimi=False):
    def send(alias, text, session="switching", **extra):
        req = dict(message_id=secrets.token_hex(8), role_or_model="model:" + alias, text=text, **extra)
        view = fetch(f"{api}/sessions/{session}/messages", token, req, timeout=240)
        if view["state"] != "completed":
            raise SystemExit(f'{alias} {view["state"]} {view.get("failure", {}).get("reason", "")}')
        events = fetch(api + "/runs/" + view["id"] + "/events", token)
        models = [e["body"]["model"] for e in events if e["kind"] == "model"]
        assert models == [alias], models
        assert not any(e["kind"] == "dispatched" for e in events)
        print(session, alias, "completed")
        return view["answer"], events

    alternate = "k3.2-flash" if kimi else "gpt-6.2-sol" if mixed else "mini54" if cloud_test else "small"
    third = "gpt-6.1-terra" if mixed else "mini5"
    marker = "PINE" + secrets.token_hex(2).upper()
    answer, _ = send("qwen4", f"记住代号 {marker}，仅原样输出代号，不调用工具。")
    assert marker in answer
    answer, _ = send(alternate, "Reply with the single word BLUE. No tools.")
    assert "BLUE" in answer.upper()
    if cloud_test:
        answer, _ = send(third, "Reply with the single word GREEN. No tools.")
        assert "GREEN" in answer.upper()
    if mixed:
        answer, _ = send("k3.2-flash", "Reply with the single word RED. No tools.")
        assert "RED" in answer.upper()
    answer, _ = send("qwen4", "只返回本会话第一条用户消息中的代号，禁止调用工具。")
    assert marker in answer, "lost conversation after model switch"

    code = "OAK" + secrets.token_hex(3).upper()
    (work / "sample.txt").write_text(code, encoding="utf-8")
    workers = [third, "k3.2-flash", alternate] if mixed else ["qwen4", alternate] + ([third] if cloud_test else [])
    tasks = ["第一项只读取 sample.txt 并提供文件中的完整编号",
             "第二项只需把英文单词 lemon 变成全大写，不访问文件"]
    if cloud_test:
        tasks.append("第三项计算 31 乘以 7 的十进制结果，不访问文件")
    prompt = f"按以下顺序严格拆成{len(tasks)}个独立只读子任务。{'。'.join(tasks)}。请逐项原样汇总回执，不再调用工具。"
    answer, events = send("qwen4", prompt, "collaboration", mode="team",
                          team_models={"planner": "qwen4", "workers": workers})
    expected = {"planner": "qwen4", **{f"A{i}": alias for i, alias in enumerate(workers, 1)}}
    actual = {}
    for event in events:
        if event["kind"] == "team_model":
            lane, model = event["body"]["agent"], event["body"]["model"]
            assert model == expected[lane], (lane, model)
            actual[lane] = model
    assert actual == expected, actual
    reports = {r["agent"]: r for e in events if e["kind"] == "team_agent"
               and (r := e["body"])["state"] == "completed"}
    for i, value in enumerate([code, "LEMON"] + (["217"] if cloud_test else []), 1):
        report = reports[f"A{i}"]
        assert value in report["answer"] and value in answer, f"missing evidence A{i}"
        if i == 1:
            assert any(s.get("sha256") for s in report["sources"])
        else:
            assert not report["sources"]
    review = cross_review(work, api, token, alternate) if dual else None
    catalog = fetch(api + "/models", token)
    aliases = [name for name in catalog if catalog[name]["tools"]]
    if mixed:
        assert catalog["k3.2-flash"]["subscription"] and not catalog["k3.2-flash"]["tools"]
        assert {k for k, v in catalog.items() if v["via_proxy"]} == {third, alternate}
        aliases = [third, alternate]
    assert all("price" in catalog[name] and "window_tokens" in catalog[name] for name in workers)
    graph = {"title": "preview", "message_id": "estimate", "routing": {"models": aliases},
             "tasks": [{"id": "A", "text": "left"}, {"id": "B", "text": "right"},
                       {"id": "sum", "text": "combine", "depends_on": ["A", "B"]}]}
    preview = fetch(api + "/parallel/route", token, graph)["allocation"]
    assert [a["complex"] for a in preview["assignments"]] == [False, False, True]
    assert all(a["model"] in aliases for a in preview["assignments"])
    if mixed:
        assert [x["model"] for x in preview["assignments"]] == [third, third, alternate]
        graph["routing"]["max_cost_micros"] = 3 * preview["models"][third]["estimated_cost_micros"]
        graph["routing"]["respect_balance"] = True
        economy = fetch(api + "/parallel/route", token, graph)["allocation"]
        preview["available_micros"] = economy["available_micros"]
        assert economy["max_cost_micros"] <= economy["available_micros"]
        assert all(a["model"] == third for a in economy["assignments"])
        preview["constrained_cost_micros"] = economy["estimated_cost_micros"]
    else:
        assert preview["models"]["qwen4"]["samples"] == int(dual)
    assert not fetch(api + "/parallel", token)
    usage = fetch(api + "/usage", token)
    assert {m["model"] for m in usage["models"] if m["completed"]} == {"qwen4", *workers}
    assert all(m["metered"] == m["completed"] > 0 for m in usage["models"])
    if cloud_test or kimi:
        assert usage["spent_micros"] + usage["reserved_micros"] <= usage["budget_micros"] == 1_000_000
    health = {k: v["reliability"] for k, v in fetch(api + "/models", token).items()}
    for model in usage["models"]:
        assert health[model["model"]]["completed"] == model["completed"]
    return {"reliability": health, "models": actual, "history": True, "evidence": len(reports), "usage": usage, "review": review,
            "allocation": preview, "via_proxy": sorted(k for k, v in catalog.items() if v.get("via_proxy"))}


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--check-credentials", action="store_true", help="local presence check only, no network")
    source.add_argument("--openai", action="store_true", help="explicit cloud opt-in, 1 USD per invocation")
    source.add_argument("--cloud", action="store_true", help="Kimi Coding + GPT Terra and Sol, 1 USD ledger")
    source.add_argument("--kimi", action="store_true", help="Strata + Kimi Coding only")
    source.add_argument("--llama-server", type=Path)
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--cross-review", action="store_true", help="approve a fixed isolated synthetic edit and test")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.check_credentials:
        print(json.dumps(credential_status()))
        return
    if bool(args.llama_server) != bool(args.gguf):
        parser.error("--llama-server and --gguf must be supplied together")
    hosted = args.kimi or args.cloud
    provider = cloud(hosted, args.kimi) if args.openai or hosted else local_worker(args.llama_server, args.gguf)
    with provider as cfg, tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        work, state = root / "workspace", root / "state"
        work.mkdir()
        if args.cross_review:
            subprocess.run(["git", "init", "--template=", "-q"], cwd=work, check=True,
                           env={k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR"}})
        state.mkdir()
        cfg["listen"] = f"127.0.0.1:{port()}"
        config = root / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        owner, address = secrets.token_urlsafe(32), port()
        with services(work, state, config, cfg, owner, address, strata=True, context_tokens=32768, cloud=hosted):
            report = exercise(work, f"http://127.0.0.1:{address}/v1", owner, args.openai or args.cloud,
                              args.cross_review, args.cloud, args.kimi)
        if args.output:
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report))


if __name__ == "__main__":
    main()
