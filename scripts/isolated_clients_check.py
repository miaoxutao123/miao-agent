"""Exercise the TUI against a temporary Git project with local Strata and a real test."""
import argparse
import asyncio
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from coding_clients_check import MiaoApp, TEST, approve, kind, picker, project, require_edit, until_view
from miao.tui_views import Details
from miao.tui_project import Symbols


def sample(repo):
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q", "--template="], cwd=repo, env=env, check=True)
    n = 100 + secrets.randbelow(800)
    before = "# preserve this line\ndef price(x):\n    return x + 1\n"
    correct = before.replace("x + 1", f"x + {n}")
    test = ("import unittest\nfrom calc import price\n\nclass Prices(unittest.TestCase):\n"
            f"    def test_total(self):\n        self.assertEqual(price(7), {n+7})\n")
    (repo / "calc.py").write_bytes(before.encode())
    (repo / "test_calc.py").write_bytes(test.encode())
    prompt = (f"只做一个交付项。先用 read_file 读取 calc.py。仅用 edit_files 将 price 函数中 x + 1 改为 x + {n}，"
              "expected_sha256 填 read。保持注释及其他内容不变。等系统自动安排测试后报告结果。")

    def check(folder, expected):
        assert {f.name for f in folder.iterdir() if f.name != ".git"} == {"calc.py", "test_calc.py"}
        assert (folder / "calc.py").read_bytes() == expected.encode()
        assert (folder / "test_calc.py").read_bytes() == test.encode()

    return prompt, before, correct, check


async def wait_for(condition):
    async with asyncio.timeout(12):
        while not condition():
            await asyncio.sleep(.05)


async def exercise(app, repo, data, shots=None):
    prompt, before, correct, check = data
    async with app.run_test(size=(128, 40)) as pilot:
        async def mounted(screen, selector):
            # Textual pushes the screen before it has composed its children.
            await wait_for(lambda: isinstance(app.screen, screen) and len(app.screen.query(selector)))
            await pilot.pause()

        async def choose(text):
            await pilot.press("ctrl+p")
            menu = await picker(app, "命令与能力")
            menu.query_one("#search").value = text
            await pilot.pause()
            await pilot.press("enter")

        async def capture(name):
            await pilot.pause()
            if shots:
                (shots / f"tui-{name}.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"),
                                                        encoding="utf-8")

        await wait_for(lambda: app.connected and app.active_session)
        await choose("查询项目符号")
        await mounted(Symbols, "#symbol-query")
        app.screen.query_one("#symbol-query").value = "calc.py#price"
        await pilot.press("enter")
        await wait_for(lambda: "test_calc.py" in str(app.screen.query_one("#symbols").content))
        await capture("symbols")
        await pilot.press("escape")
        await choose("选择测试预设")
        profiles = await picker(app, "选择测试预设")
        profiles.query_one("#search").value = "python_unittest"
        await pilot.pause()
        assert profiles.matches[0][1]["available"]
        await pilot.press("enter", "f6", "f6", "f6")
        app.prompt.text = prompt
        await pilot.press("f10")
        await wait_for(lambda: app.run_view.get("id"))
        await pilot.press("f11")
        paused = await until_view(app, "paused")
        rid, session = paused["id"], paused["session"]
        assert paused["mode"] == "isolated" and paused["test_profile"] == "python_unittest"
        check(repo, before)
        await pilot.press("f9")
        edit = await until_view(app, "waiting")
        assert edit["id"] == rid
        work = Path(edit["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(repo.parent.resolve() / "isolations" / rid) and work != repo
        check(work, before)
        require_edit(edit, work, {"calc.py": correct})
        await approve(app, pilot, edit, shots, "isolated-edit")
        test = await until_view(app, "waiting", after_op=edit["pending"]["id"])
        assert test["id"] == rid and kind(test, "bg_start") == TEST["arguments"]
        assert test["pending"]["body"]["binding"] == TEST["binding"]
        check(work, correct)
        check(repo, before)
        await approve(app, pilot, test, shots, "isolated-test")
        done = await until_view(app, "completed", after_op=test["pending"]["id"])
        assert done["id"] == rid and done["review"]["verdict"] == "pass", done
        assert done["plan"] and all(step["state"] == "completed" for step in done["plan"])
        events = await app.request(f"runs/{rid}/events")
        assert any(e["kind"] == "project_context" and e["body"]["items"] for e in events)
        result, = [e["body"] for e in events if e["kind"] == "test_result"]
        assert result["exit_code"] == 0 and not result.get("error") and "Ran 1 test" in result["stderr_tail"]
        await capture("isolated-review")
        print("PASS TUI symbols, test profile, pause/resume, isolated edit, test and review", flush=True)

        await choose("申请回写")
        await mounted(Details, "#confirm")
        assert "calc.py" in str(app.screen.query_one("#details").content)
        await capture("publish-preview")
        await pilot.click("#confirm")
        publish = await until_view(app, "waiting", skip_run=rid)
        assert publish["pending"]["body"]["binding"] == {"source_run": rid}
        check(repo, before)
        require_edit(publish, repo, {"calc.py": correct})
        await approve(app, pilot, publish, shots, "publish")
        result = await until_view(app, "completed", after_op=publish["pending"]["id"])
        assert result["id"] == publish["id"]
        check(repo, correct)

        await pilot.press("f2")
        menu = await picker(app, "会话")
        menu.query_one("#search").value = session
        await pilot.pause()
        assert menu.matches[0][1]["session"] == session
        await pilot.press("enter")
        await wait_for(lambda: app.run_view.get("id") == rid and app.run_view.get("published"))
        await choose("丢弃隔离副本")
        await mounted(Details, "#confirm")
        await pilot.click("#confirm")
        await wait_for(lambda: app.run_view.get("discarded"))
        assert not work.exists()
        check(repo, correct)
        print("PASS TUI publication approval, original bytes and isolated workspace cleanup", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="Miao TUI ") as folder:
        base = Path(folder)
        data = sample(base / "repo")
        with project(base) as api:
            asyncio.run(exercise(MiaoApp(api.owner, api.port), base / "repo", data, args.shots))
