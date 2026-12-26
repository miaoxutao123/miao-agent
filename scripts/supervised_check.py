"""A real WebView hands one local Qwen4 edit to a Textual owner for test approval."""
import argparse
import asyncio
import os
from pathlib import Path
import subprocess
import tempfile

from coding_clients_check import MiaoApp, ROOT, TEST, approve, until_view
from coding_check import decide, kind, project, require_edit
from isolated_clients_check import sample


async def handoff(api, task, shots):
    app = MiaoApp(api.owner, api.port, task["session"])
    async with app.run_test(size=(134, 42)) as pilot:
        view = await until_view(app, "waiting")
        assert view["id"] == task["id"] and view["pending"] == task["pending"]
        assert view["auto"] == task["auto"]
        await pilot.press("f1")
        await pilot.pause()
        panel = str(app.screen.query_one("#workspace-info").content)
        assert "自动批准" in panel and "calc.py" in panel and "转为人工" in panel and "已停止" in panel
        if shots:
            (shots / "workspace-tui.svg").write_text(app.export_screenshot(title="Miao"), encoding="utf8")
        await pilot.press("escape")
        await approve(app, pilot, view, shots, "owner-test")
        done = await until_view(app, "completed", after_op=view["pending"]["id"])
        assert done["review"]["verdict"] == "pass" and done["auto"]["used"] == 1
        trace = await app.request("runs/" + done["id"] + "/events")
        test, = [e["body"] for e in trace if e["kind"] == "test_result"]
        assert test["exit_code"] == 0 and "Ran 1 test" in test["stderr_tail"]


def check(base, shots):
    repo = base / "repo"
    prompt, before, correct, verify = sample(repo)
    with project(base) as api:
        assert "qwen4" in api("models") and api("sessions") == []
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))}
        env.update(MIAO_DAEMON_TOKEN=api.owner, MIAO_PORT=str(api.port), MIAO_AUTO_TASK=prompt)
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            env["MIAO_APP_SHOTS"] = str(shots.resolve())
        subprocess.run(["node", str(ROOT / "desktop/test.mjs"), "--native", "--supervised"],
                       cwd=ROOT, env=env, check=True, timeout=235)
        session, = api("sessions")
        path = "runs/" + session["run_id"]
        task = api(path)
        grant = task["auto"]
        assert grant["used"] == 1 and grant["state"] == "stopped"
        auto, manual = grant["history"]
        assert auto["allowed"] and auto["paths"] == ["calc.py"]
        assert not manual["allowed"] and manual["operation_id"] == task["pending"]["id"]
        assert manual["fingerprint"] == task["pending"]["fingerprint"]
        assert kind(task, "bg_start") == TEST["arguments"] and task["pending"]["body"]["binding"] == TEST["binding"]
        work = Path(task["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / task["id"])
        verify(work, correct)
        verify(repo, before)
        print("PASS local Qwen4, exact isolated edit and test still awaiting owner approval")
        asyncio.run(handoff(api, task, shots))
        proposal = api(path + "/publish", {})
        assert not proposal.get("auto")
        require_edit(proposal, repo, {"calc.py": correct})
        decide(api, proposal, False)
        assert not api(path)["published"] and not api("changes")
        verify(repo, before)
        print("PASS TUI confirmed matching test, passed review, denied publication, original bytes intact")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    with tempfile.TemporaryDirectory(prefix="Miao Auto ") as folder:
        check(Path(folder), parser.parse_args().shots)
