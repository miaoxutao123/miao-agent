"""Exercise Pyright and a two-round isolated review with Textual and local Qwen4."""
import argparse
import asyncio
from pathlib import Path
import tempfile

from coding_clients_check import TEST, MiaoApp, approve, kind, picker, project, require_edit, until_view
from isolated_clients_check import wait_for
from miao.test_profiles import targeted
from miao.tui_project import Symbols
from reviewer_check import fixture


async def exercise(app, repo, data, shots):
    task, first, fixed = data
    before = {p.name: p.read_bytes() for p in repo.glob("*.py")}

    def verify(root, quota):
        assert {p.name for p in root.iterdir() if p.name not in {".git", "__pycache__"}} == before.keys()
        for name, content in before.items():
            assert (root / name).read_bytes() == (quota if name == "quota.py" else content)

    async with app.run_test(size=(132, 44)) as pilot:
        async def shot(name):
            await pilot.pause()
            if shots:
                (shots / f"tui-{name}.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), "utf-8")

        async def inspect(location, phrase, name):
            await pilot.press("ctrl+p")
            menu = await picker(app, "命令与能力")
            menu.query_one("#search").value = "LSP"
            await pilot.pause()
            await pilot.press("enter")
            await wait_for(lambda: isinstance(app.screen, Symbols) and len(app.screen.query("#symbol-query")))
            app.screen.query_one("#symbol-query").value = location
            await pilot.press("enter")
            panel = app.screen.query_one("#symbols")
            await wait_for(lambda: "pyright" in str(panel.content))
            text = str(panel.content)
            assert "类型与说明" in text and phrase in text and "-> int" in text, text
            await shot(name)
            await pilot.press("escape")

        await wait_for(lambda: app.connected and app.active_session)
        await inspect("test_quota.py:6:32", "quota.py:1:5", "lsp")
        app.prompt.text = task
        await pilot.press("f6", "f6", "f6", "f10")
        view = await until_view(app, "waiting")
        rid = view["id"]
        assert view["mode"] == "isolated" and view["text"] == task
        work = Path(view["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(repo.parent.resolve() / "isolations" / rid) and work != repo
        print("PASS TUI LSP cross-module navigation, type hover and isolated task", flush=True)

        async def approve_and_wait(state, name):
            assert view["id"] == rid
            await approve(app, pilot, view, shots, name)
            return await until_view(app, state, after_op=view["pending"]["id"])

        for number, expected in enumerate((first, fixed), start=1):
            verify(work, before["quota.py"] if number == 1 else first.encode())
            require_edit(view, work, {"quota.py": expected})
            if number == 2:
                review, = view["reviews"]
                assert review["verdict"] == "changes_requested" and review["round"] == 1
                assert any(d["path"] == "quota.py" and d["line"] == 2 and d["source"] != "reviewer"
                           for d in review["findings"]), review
                await inspect("quota.py:1:6", "quota.py:2:", "lsp-diagnostic")
            view = await approve_and_wait("waiting", f"review-edit-{number}")
            for scope, op in (("targeted", targeted("python_unittest", ["test_quota.py"])), ("full", TEST)):
                assert kind(view, "bg_start") == op["arguments"]
                assert view["pending"]["body"]["binding"] == op["binding"]
                verify(work, expected.encode())
                state = "completed" if number == 2 and scope == "full" else "waiting"
                view = await approve_and_wait(state, f"review-{scope}-{number}")

        assert [r["verdict"] for r in view["reviews"]] == ["changes_requested", "pass"], view
        assert "quota.py" in view["review"]["checked"] and not view["review"]["findings"]
        content = app.home.query_one("#content")
        await wait_for(lambda: "第 2 轮" in str(content.content))
        for phrase in ("第 1 轮", "quota.py:2", "定向测试通过", "全量测试通过", "审查通过"):
            assert phrase in str(content.content), phrase
        app.home.query_one("#transcript").scroll_home(animate=False)
        await shot("review-history")
        verify(repo, before["quota.py"])
        verify(work, fixed.encode())
        print("PASS TUI six approvals, Pyright diagnostic, two review rounds, original workspace intact", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="Miao TUI Review ") as tmp:
        root = Path(tmp)
        data = fixture(root / "repo")
        with project(root) as api:
            asyncio.run(exercise(MiaoApp(api.owner, api.port), root / "repo", data, args.shots))
