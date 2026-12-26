"""Read-only Textual verification for scripts/parallel_check.py --tui."""
import asyncio

from coding_clients_check import MiaoApp, picker
from isolated_clients_check import wait_for
from miao.tui_parallel import MergePreview, NewParallel, ParallelBoard, tasks_from_lines
from miao.tui_views import Details, Picker


async def inspect(app, group, shots):
    async with app.run_test(size=(132, 42)) as pilot:
        async def shot(name):
            await pilot.pause()
            if shots:
                (shots / f"tui-{name}.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), "utf-8")

        async def opened(cls, selector):
            await wait_for(lambda: isinstance(app.screen, cls) and len(app.screen.query(selector)))
            await pilot.pause()

        await wait_for(lambda: app.run_view.get("state") == "completed")
        await pilot.press("ctrl+g")
        await opened(ParallelBoard, "#group-tasks")
        assert app.screen.group["id"] == group["id"]
        assert app.screen.group["quality"]["review_passed"] == len(group["tasks"])
        assert "复核通过" in str(app.screen.query_one("#group-quality").content)
        await shot("parallel")
        await pilot.press("t")
        await opened(Picker, "#choices")
        assert any("复核通过" in name for name, row in app.screen.rows)
        await shot("parallel-activity")
        await pilot.press("escape")
        await pilot.press("d")
        await opened(MergePreview, "#merge-diff")
        diffs = str(app.screen.query_one("#merge-diff").content)
        assert all(p in diffs for p in ("north.py", "south.py", "total.py"))
        assert not app.screen.query("#integrate")
        await shot("parallel-diff")
        await pilot.press("escape")
        board = app.screen
        for index, member in enumerate((group["tasks"][0], group["integration"])):
            listing = board.query_one("#group-tasks")
            listing.focus()
            listing.highlighted = len(group["tasks"]) if index else 0
            await pilot.press("enter")
            await wait_for(lambda: app.run_view.get("id") == member["run_id"]
                           and app.run_view.get("parallel") and app.run_view.get("state") == "completed")
            assert app.run_view["parallel"]["id"] == group["id"]
            assert app.run_view["review"]["verdict"] == "pass"
            await shot("parallel-integration" if index else "parallel-member")
            if index == 0:
                await pilot.press("ctrl+g")
                await opened(ParallelBoard, "#group-tasks")
                board = app.screen
        await pilot.press("ctrl+p")
        menu = await picker(app, "命令与能力")
        menu.query_one("#search").value = "项目质量指标"
        await pilot.pause()
        await pilot.press("enter")
        await opened(Details, "#details")
        assert "首次通过" in str(app.screen.query_one("#details").content)
        await shot("parallel-quality")
        print("PASS TUI parallel board, reviewed diffs, agent and integration navigation, project quality", flush=True)


async def preview(app, goal, shots):
    async with app.run_test(size=(132, 42)) as pilot:
        await wait_for(lambda: app.connected)
        await pilot.press("ctrl+p")
        menu = await picker(app, "命令与能力")
        menu.query_one("#search").value = "新建并行编码组"
        await pilot.pause()
        await pilot.press("enter")
        await wait_for(lambda: isinstance(app.screen, NewParallel))
        panel = app.screen
        panel.query_one("#group-title").value = goal
        await pilot.click("#plan-group")
        async with asyncio.timeout(190):
            while not panel.preview:
                await asyncio.sleep(.1)
        assert panel.preview["model"] == "qwen4"
        field = panel.query_one("#group-spec")
        assert all(p in field.text for p in ("north.py", "south.py"))
        field.text += " 保持文件结尾换行。"
        assert len(tasks_from_lines(field.text)) == len(panel.preview["tasks"])
        assert not panel.query_one("#create-group").disabled
        await pilot.pause()
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            (shots / "tui-live-plan.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), "utf-8")
        await pilot.press("escape")
        print("PASS TUI planning preview, edited tasks without starting a group", flush=True)


def inspect_plan(api, goal, shots=None):
    asyncio.run(preview(MiaoApp(api.owner, api.port), goal, shots))


def inspect_tui(api, group, shots=None):
    assert group["state"] == "reviewed" and group["integration"]
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    app = MiaoApp(api.owner, api.port, session=group["integration"]["session"])
    asyncio.run(inspect(app, group, shots))
