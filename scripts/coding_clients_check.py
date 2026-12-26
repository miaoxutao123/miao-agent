"""Cross-client coding acceptance in a temporary Git repository, using local Strata."""
import argparse
import asyncio
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from clients_check import MiaoApp, ROOT
from coding_check import kind, project, require_edit
from miao.test_profiles import action
from miao.tui_views import Details, Picker

TEST = action("python_unittest")


def fixture(repo):
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    n = 100 + secrets.randbelow(700)
    before = {"maths.py": "# keep local\n\ndef add(a, b):\n    return a - b\n",
              "api.py": "from maths import add\n\ndef price(x):\n    return add(x, 0)\n"}
    correct = {"maths.py": before["maths.py"].replace("a - b", "a + b"),
               "api.py": before["api.py"].replace("x, 0", f"x, {n}")}
    test = ("import unittest\nfrom api import price\n\nclass Prices(unittest.TestCase):\n"
            f"    def test_price(self):\n        self.assertEqual(price(11), {n + 11})\n")
    for name, content in (before | {"test_price.py": test}).items():
        (repo / name).write_bytes(content.encode())
    prompt = ("先分别用 read_file 读取 maths.py 和 api.py，然后用一次 edit_files 提交两处修改。"
              f"maths.py 中 a - b 改为 a + b。api.py 中 add(x, 0) 改为 add(x, {n})。"
              "保留注释及所有其他内容。两个 expected_sha256 都填 read。完成后报告实际测试结果。")

    def verify(expected):
        files = expected | {"test_price.py": test}
        assert {p.name for p in repo.iterdir() if p.name != ".git"} == files.keys()
        for name, text in files.items():
            assert (repo / name).read_bytes() == text.encode(), name

    return prompt, before, correct, verify


async def until_view(app, state, *, after_op=None, skip_run=None):
    async with asyncio.timeout(160):
        while True:
            view = app.run_view
            op = (view.get("pending") or {}).get("id")
            if view.get("id") and view["id"] != skip_run and (after_op is None or op != after_op):
                if view.get("state") == state:
                    return view
                if view.get("state") in ("completed", "waiting", "cancelled", "unknown", "blocked"):
                    raise AssertionError((state, view))
            await asyncio.sleep(.1)


async def approve(app, pilot, view, shots, name):
    await pilot.press("f7")
    await pilot.pause()
    # Bind the UI keystroke to the exact proposal inspected by this test.
    assert isinstance(app.screen, Details) and app.screen.op == view["pending"]
    assert not app.screen.query_one("#allow").disabled
    if shots:
        (shots / f"tui-{name}.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), encoding="utf-8")
    await pilot.press("y")


async def picker(app, heading):
    async with asyncio.timeout(10):
        while (not isinstance(app.screen, Picker) or not app.screen.heading.startswith(heading)
               or not len(app.screen.query("#search"))):
            await asyncio.sleep(.05)
        return app.screen


async def workflow(app, repo, sample, desktop=None, shots=None):
    prompt, before, correct, verify = sample
    if desktop:
        while line := await desktop.stdout.readline():
            if line.strip() == b"READY coding waiting":
                break
        else:
            raise RuntimeError("App did not reach edit approval")
    async with app.run_test(size=(128, 40)) as pilot:
        if not desktop:
            async with asyncio.timeout(10):
                while not app.active_session:
                    await asyncio.sleep(.05)
            app.prompt.text = prompt
            await pilot.press("f6", "f6", "f10")
        edit = await until_view(app, "waiting")
        rid = edit["id"]
        assert edit["text"] == prompt and edit["mode"] == "code", (
            "unexpected synthetic turn", edit["mode"], repr(edit["text"]), repr(prompt))
        verify(before)
        require_edit(edit, repo, correct)
        await approve(app, pilot, edit, shots, "edit")
        test = await until_view(app, "waiting", after_op=edit["pending"]["id"])
        assert test["id"] == rid and kind(test, "bg_start") == TEST["arguments"]
        assert test["pending"]["body"]["binding"] == TEST["binding"]
        verify(correct)
        await approve(app, pilot, test, shots, "test")
        done = await until_view(app, "completed", after_op=test["pending"]["id"])
        assert done["id"] == rid
        events = await app.request(f"runs/{rid}/events")
        result, = [e["body"] for e in events if e["kind"] == "test_result"]
        assert result["state"] == "succeeded" and result["exit_code"] == 0
        assert not result.get("error") and "Ran 1 test" in result["stderr_tail"]
        verify(correct)
        if desktop:
            out, _ = await desktop.communicate()
            print(out.decode().strip(), flush=True)
            assert desktop.returncode == 0, desktop.returncode
        print("PASS TUI exact two-file edit and separate unittest approvals", flush=True)

        change, = await app.request("changes")
        assert change["run_id"] == rid and not change["rolled_back"]
        await pilot.press("ctrl+p")
        palette = await picker(app, "命令与能力")
        palette.query_one("#search").value = "回滚变更"
        await pilot.pause()
        await pilot.press("enter")
        choices = await picker(app, "可回滚的变更")
        assert choices.matches[0][1] == change
        await pilot.press("enter")
        undo = await until_view(app, "waiting", skip_run=rid)
        assert kind(undo, "rollback_changes") == {"change_id": change["change_id"]}
        assert undo["pending"]["body"]["binding"]["files"] == change["files"]
        await approve(app, pilot, undo, shots, "rollback")
        restored = await until_view(app, "completed", after_op=undo["pending"]["id"])
        assert restored["id"] == undo["id"] and (await app.request("changes"))[0]["rolled_back"]
        verify(before)
        print("PASS TUI palette rollback and byte-for-byte restoration", flush=True)


async def main(args):
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="Miao 编码联测 ") as folder:
        base = Path(folder)
        sample = fixture(base / "repo")
        with project(base) as api:
            desktop = None
            if args.desktop:
                env = {k: v for k, v in os.environ.items()
                       if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))}
                env.update(MIAO_DAEMON_TOKEN=api.owner, MIAO_PORT=str(api.port),
                           MIAO_APP_EXE=str(ROOT / "bin/miao-app.exe"), MIAO_CODING_PROMPT=sample[0])
                if args.shots:
                    env["MIAO_APP_SHOTS"] = str(args.shots.resolve())
                desktop = await asyncio.create_subprocess_exec(
                    "node", str(args.desktop.resolve()), "--native", "--coding",
                    env=env, stdout=asyncio.subprocess.PIPE)
            try:
                async with asyncio.timeout(340):
                    await workflow(MiaoApp(api.owner, api.port), base / "repo", sample, desktop, args.shots)
            finally:
                if desktop and desktop.returncode is None:
                    desktop.kill()
                    await desktop.wait()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", type=Path, nargs="?", const=ROOT / "desktop/test.mjs")
    parser.add_argument("--shots", type=Path)
    asyncio.run(main(parser.parse_args()))
