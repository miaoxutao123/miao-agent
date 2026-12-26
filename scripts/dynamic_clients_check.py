"""Inspect an already verified synthetic DAG through both real clients without submitting actions."""
import asyncio
from pathlib import Path

from parallel_app_check import app_command


async def inspect_terminal(api, group, shots):
    from coding_clients_check import MiaoApp, picker
    from isolated_clients_check import wait_for
    from miao.tui_adaptive import TaskGraph
    from miao.tui_parallel import ParallelBoard
    from miao.tui_views import Details

    client = MiaoApp(api.owner, api.port, session=group["tasks"][0]["session"])
    async with client.run_test(size=(132, 42)) as pilot:
        async def opened(cls, selector, name):
            await wait_for(lambda: isinstance(client.screen, cls) and len(client.screen.query(selector)))
            await pilot.pause()
            if shots:
                (shots / f"tui-dynamic-{name}.svg").write_text(client.export_screenshot(title="Miao"), "utf-8")
            return str(client.screen.query_one(selector).content)

        await wait_for(lambda: client.run_view.get("state") == "completed")
        await pilot.press("ctrl+g")
        await opened(ParallelBoard, "#group-info", "board")
        assert client.screen.group["id"] == group["id"]
        await pilot.press("g")
        assert "north + south → total" in await opened(TaskGraph, "#dag", "graph")
        await pilot.click("#group-log")
        log = await opened(Details, "#details", "changes")
        assert "新增 south" in log and "south · 修复建议 · qwen4" in log and "south.py" in log
        await pilot.press("escape", "escape", "escape", "ctrl+p")
        menu = await picker(client, "命令与能力")
        menu.query_one("#search").value = "项目质量趋势"
        await pilot.pause()
        await pilot.press("enter")
        assert "qwen4" in await opened(Details, "#details", "quality")
        print("PASS TUI dynamic dependencies, repair evidence and quality history", flush=True)


def inspect_clients(api, group, app: bool, tui: bool, shots: Path | None):
    assert group["revision"] == 2 and group["state"] == "ready_to_merge"
    amendment, = group["amendments"]
    assert amendment["add"][0]["id"] == "south"
    assert amendment["dependencies"]["total"] == ["north", "south"]
    south = next(row for row in group["tasks"] if row["id"] == "south")
    trial, = south["history"]
    preview = group["repairs"][0]
    assert trial["repair_id"] == preview["repair_id"] and trial["analysis"]["kind"] == "test"
    assert preview["planner_model"] == "qwen4" and preview["reason"] and "south.py" in preview["text"]
    assert isinstance(preview["depends_on"], list)
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    if app:
        app_command(api, shots, "--dynamic", MIAO_PARALLEL_GROUP=group["id"])
    if tui:
        asyncio.run(inspect_terminal(api, group, shots))
    after = api("parallel/" + group["id"])
    assert after["state"] == "ready_to_merge" and not after["integration"] and not api("changes")
