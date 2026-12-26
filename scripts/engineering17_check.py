"""Cross-module migration in a synthetic Git repository. Only trusted fixture bytes may run."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from coding_check import decide, kind, project, require_edit
from parallel_check import test_approval
from providers import CLOUD

ROOT = Path(__file__).resolve().parents[1]
SOL, TERRA, KIMI = "gpt-6.2-sol", "gpt-6.1-terra", "k3.2-flash"
BEFORE = {
    "pricing.py": "def quote(price, *, rebate):\n    return price - rebate\n",
    "invoice.py": "from pricing import quote\n\ndef total(price, amount):\n    return quote(price, rebate=amount)\n",
    "preview.py": "import pricing\n\ndef preview(price, amount):\n    return pricing.quote(price, rebate=amount)\n",
}
AFTER = {p: s.replace("rebate", "discount") for p, s in BEFORE.items()}


def delegation(api, report):
    models = api("models")
    assert models["qwen4"].get("local_strata") and all(models[m]["via_proxy"] for m in (SOL, TERRA))
    report["openai_proxy"] = "127.0.0.1:10808"

    def ask(lane, name, prompt):
        reply = api("project/propose", {"task": {"lane": lane}, "synthetic": True, "remaining": 150000,
                                        "prompt": prompt + " Return raw JSON only, no markdown."})
        assert reply["model"] == name and (name != SOL or reply["via_proxy"])
        report["calls"].append({"role": lane, "model": name, "id": reply["request"], "usage": reply["usage"]})
        print("PASS", lane, name, "via proxy" if reply.get("via_proxy") else "direct", flush=True)
        return json.loads(reply["text"].strip().removeprefix("```json").removesuffix("```"))

    plan = ask("design", SOL, "Choose a read order for a staged interface migration. invoice.py imports quote from pricing.py. "
               "preview.py uses pricing.quote. Rename the keyword rebate to discount in the definition and both "
               "callers, preserving price minus discount. Return {\"order\":[three filenames in inspection order],"
               "\"contract\":\"a single sentence about arithmetic only, without instructions about editing\"}.")
    assert sorted(plan["order"]) == sorted(BEFORE) and isinstance(plan["contract"], str)
    assert 1 <= len(plan["contract"]) <= 240
    cases = ask("examples", KIMI, "Create three distinct example pairs [price, discount] of integers 1..999 for "
                + plan["contract"] + " Include one equal pair and one discount exceeding price. "
                "Return a JSON array of three pairs; no expected outputs.")
    assert len(cases) == 3 and all(len(pair) == 2 and all(type(v) is int and 0 < v <= 999 for v in pair) for pair in cases)
    assert len({tuple(row) for row in cases}) == 3 and any(a == b for a, b in cases) and any(a < b for a, b in cases)
    return plan, cases


def tests(cases):
    return ("import unittest\nfrom invoice import total\nfrom preview import preview\n\n"
            "class Billing(unittest.TestCase):\n"
            "    def test_invoice(self):\n"
            f"        for price, amount in {cases!r}:\n"
            "            self.assertEqual(total(price, amount), price - amount)\n"
            "    def test_preview(self):\n"
            f"        for price, amount in {cases!r}:\n"
            "            self.assertEqual(preview(price, amount), price - amount)\n")


def write(root, files):
    for name, text in files.items():
        (root / name).write_bytes(text.encode())


def verify(root, files):
    assert {p.name for p in root.iterdir()} == set(files) | {".git"}
    for name, text in files.items():
        assert (root / name).read_bytes() == text.encode(), name


def clients(api, run, shots):
    from coding_clients_check import MiaoApp, until_view

    async def terminal():
        app = MiaoApp(api.owner, api.port, run["session"])
        async with app.run_test(size=(142, 48)) as pilot:
            view = await until_view(app, "waiting")
            assert view["pending"] == run["pending"]
            await pilot.press("f1")
            await pilot.pause()
            panel = str(app.screen.query_one("#workspace-info").content)
            for value in ("自主工程", "智能监督", "qwen4 · match / low", "编译 3 个文件",
                          "quote(price, *, discount)", *BEFORE):
                assert value in panel, (value, panel)
            if shots:
                (shots / "engineering-tui.svg").write_text(app.export_screenshot(title="Miao"), encoding="utf8")
            if shots:
                await pilot.press("r")
                await pilot.pause()
                (shots / "review-desk-tui.svg").write_text(app.export_screenshot(title="Miao"), encoding="utf8")
                await pilot.press("escape")
                await pilot.pause()
            await pilot.press("i")
            async with asyncio.timeout(10):
                while not app.screen.query("OptionList"):
                    await pilot.pause(.1)
            await pilot.press("enter")
            await pilot.pause()
            assert app.run_view["id"] == run["id"]

    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_", "KIMI_"))}
    env.update(MIAO_DAEMON_TOKEN=api.owner, MIAO_PORT=str(api.port), MIAO_ENGINEERING_RUN=run["id"])
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
        env["MIAO_APP_SHOTS"] = str(shots.resolve())
    subprocess.run(["node", str(ROOT / "desktop/test.mjs"), "--native", "--engineering"],
                   cwd=ROOT, env=env, check=True, timeout=130)
    asyncio.run(terminal())
    assert api("runs/" + run["id"])["pending"] == run["pending"]
    print("PASS native and TUI inspected the same pending operation, test still requires approval")


def exercise(base, cloud, repair, report, inspect=None, discover=False, strong=False, risk=False):
    repo = base / "repo"
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q", "--template="], cwd=repo, env=env, check=True)
    write(repo, BEFORE)
    if cloud:
        cfg = json.loads(CLOUD.read_text(encoding="utf8"))
        assert cfg["openai_proxy"] == "http://127.0.0.1:10808" and cfg["project_budget_micros"]["cloud"] <= 1000000
    catalog = None
    if inspect and not cloud:
        sys.path.insert(0, str(ROOT / 'agentflow'))
        from miao.workspace_hub import Catalog
        catalog = base / "catalog.sqlite"
        other = base / "示例项目"
        other.mkdir()
        Catalog(catalog).remember(other)
    with project(base, cloud=cloud, catalog=catalog) as api:
        assert api("models")["qwen4"]["local_strata"]
        plan, cases = delegation(api, report) if cloud else ({"order": list(BEFORE)}, [[12, 12], [40, 5], [5, 6]])
        cases.append([secrets.randbelow(1000) + 1300, 57])
        suite = {"test_billing.py": tests(cases)}
        write(repo, suite)
        report.update(order=plan["order"], cases=cases)
        task = ("完成一个联合交付项。把 pricing.py 的 quote 接口关键字参数 rebate 重命名为 discount，"
                "同步修改 invoice.py 和 preview.py 中的调用，保留其余功能、格式、空行和所有其他标识符。"
                "只替换这三处文件中所有 rebate 单词，不要改动测试。按以下次序逐个 read_file 读取，"
                "用 edit_files，expected_sha256 填 read。" + "、".join(plan["order"]) + "。"
                + "业务不变量为 price 减去 discount。" +
                ("分两个审批步骤。第一步只改 pricing.py，第二步依据自动检查一次修复两个调用方。" if repair
                 else "三个文件放进同一次 edit_files 调用。"))
        if discover:
            task = ("pricing.py 中 quote 的关键字参数 rebate 改名为 discount，报价计算保持不变。"
                    "自己找出并同步项目中所有调用。仅替换相关标识符，保留格式，不能改测试。")
            assert not any(p in task for p in ("invoice.py", "preview.py"))
        payload = dict(mode="isolated", engineering=True, approval_mode="smart", approval_paths=list(BEFORE),
                       message_id="change", text=task, max_reworks=1, role_or_model="model:qwen4")
        if cloud:
            payload.update(review_model="qwen4", audit_model=TERRA)
        if strong:
            payload.update(approval_model=TERRA, synthetic=True)
            if risk:
                payload.update(approval_route="risk")
        run = api("sessions/refactor/messages", payload)
        path = "runs/" + run["id"]
        branch = Path(run["isolation"]["workspace"]).resolve()
        assert branch.is_relative_to(base.resolve() / "isolations" / run["id"])
        report["run"] = run["id"]
        while run["state"] == "waiting":
            op = run["pending"]
            print("handoff", op["body"]["name"], "used", run["auto"]["used"], "repairs", run["engineering"]["repairs"])
            if op["body"]["name"] != "bg_start":
                report.update(handoff=op["body"]["name"], decisions=run["auto"]["history"],
                              spent_micros=api("usage")["spent_micros"])
                raise AssertionError([(r["name"], r["reason"]) for r in run["auto"]["history"]])
            test_approval(run)
            verify(branch, AFTER | suite)
            verify(repo, BEFORE | suite)
            assert run["auto"]["used"] >= 1
            if inspect:
                inspect(api, run)
                if catalog:
                    assert other.is_dir() and len(api('workspace/hub')['recent']) == 1
            run = decide(api, run, True)
        gate = run["engineering"]
        report.update(state=run["state"], stage=gate["state"], failure=run.get("failure"),
                      spent_micros=api("usage")["spent_micros"])
        print("delivery", run["state"], gate["state"], gate["repairs"], run.get("failure"))
        assert run["state"] == "completed" and gate["state"] == "passed" and gate["full_passed"]
        assert sorted(gate["compiled"]) == sorted(AFTER) and not gate["findings"]
        assert any(entry["symbol"] == "quote" for entry in gate["interfaces"])
        decisions = run["auto"]["history"]
        assert all(row["judge"]["intent"] == "match" and row["judge"]["risk"] == "low"
                   for row in decisions if row["allowed"])
        if strong:
            if risk:
                assert all(r["judge"]["routing"]["target"] == "strong" for r in decisions if r["allowed"])
            approvals = [r["judge"]["review"] for r in decisions if r["allowed"]]
            assert approvals and all(r["model"] == TERRA and r["verdict"] == "allow" for r in approvals)
        assert run["review"]["verdict"] == "pass"
        votes = run["review"].get("votes", [])
        if cloud:
            assert [v["model"] for v in votes] == ["qwen4", TERRA]
            assert len({v["packet_hash"] for v in votes}) == 1
        trace = api(path + "/events")
        issues = [f for e in trace if e["kind"] == "engineering" for f in e["body"]["findings"]]
        if repair:
            assert gate["repairs"] and any(f["source"] == "interface" for f in issues)
        report.update(delivery=gate, findings=issues, decisions=decisions,
                      reviewers=[{"model":v["model"], "verdict":v["verdict"], "id":v["request_id"]} for v in votes],
                      models=[e["body"]["model"] for e in trace if e["kind"]=="model"],
                      spent_micros=api("usage")["spent_micros"])
        verify(repo, BEFORE | suite)
        publish = api(path + "/publish", {})
        assert publish["auto"] is None
        require_edit(publish, repo, AFTER)
        assert decide(api, publish, True)["state"] == "completed"
        verify(repo, AFTER | suite)
        report["published"] = True
        change, = api("changes")
        undo = api("changes/" + change["change_id"] + "/rollback", {})
        assert kind(undo, "rollback_changes") == {"change_id": change["change_id"]}
        assert decide(api, undo, True)["state"] == "completed"
        verify(repo, BEFORE | suite)
        report["restored"] = True
        print("PASS interface migration, smart approval, test, review, owner publish, rollback. USD micros", report["spent_micros"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--strong", action="store_true", help="independent review of each local allow on the synthetic cloud fixture")
    parser.add_argument("--discover", action="store_true", help="Local caller discovery with no caller names in the task")
    parser.add_argument("--clients", action="store_true", help="Check native desktop and Textual before approving tests")
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--risk", action="store_true", help="route eligible synthetic engineering changes by risk")
    args = parser.parse_args()
    if args.risk:
        args.strong = True
    if args.strong and not args.cloud:
        parser.error("strong approval requires --cloud")
    if args.discover and (args.repair or args.cloud):
        parser.error("caller discovery is an independent local probe")
    report = {"cloud": args.cloud, "discover": args.discover, "calls": []}
    try:
        with tempfile.TemporaryDirectory(prefix="Miao migration ") as folder:
            inspect = (lambda api, run: clients(api, run, args.shots)) if args.clients else None
            exercise(Path(folder), args.cloud, args.repair, report, inspect, args.discover, args.strong, args.risk)
            report["clients"] = args.clients
    finally:
        if args.output:
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
