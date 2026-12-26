"""Read-only client checks for a paused run inside the disposable checkpoint fixture."""
import asyncio
from pathlib import Path

from parallel_app_check import app_command


async def inspect_terminal(api, run, shots):
    from coding_clients_check import MiaoApp, picker
    from isolated_clients_check import wait_for
    from miao.tui_checkpoints import Checkpoint

    client = MiaoApp(api.owner, api.port, session=run["session"])
    async with client.run_test(size=(132, 42)) as pilot:
        await wait_for(lambda: client.run_view.get("id") == run["id"])
        await pilot.press("ctrl+p")
        commands = await picker(client, "命令与能力")
        commands.query_one("#search").value = "任务断点"
        await pilot.pause()
        await pilot.press("enter")
        await wait_for(lambda: client.screen is not commands and "任务断点" in getattr(client.screen, "heading", ""))
        listing = client.screen
        assert any(p["run_id"] == run["id"] for _, p in listing.rows)
        listing.query_one("#search").value = run["session"]
        await pilot.pause()
        await pilot.press("enter")
        await wait_for(lambda: isinstance(client.screen, Checkpoint) and len(client.screen.query("#checkpoint-info")))
        await pilot.pause()
        assert client.screen.item["run_id"] == run["id"] and client.screen.item["action"] == "resume"
        assert "阶段完成" in str(client.screen.query_one("#checkpoint-info").content)
        assert "继续任务" in str(client.screen.query_one("#checkpoint-action").label)
        if shots:
            (shots / "tui-checkpoint.svg").write_text(client.export_screenshot(title="Miao · 任务断点"), "utf-8")
        print("PASS TUI checkpoint list, progress and recovery cursor", flush=True)


def inspect_clients(api, run, app: bool, tui: bool, shots: Path | None):
    rid = run["id"]
    route = f"runs/{rid}/checkpoints"
    detail = api(route)
    current = detail["current"]
    assert current["state"] == "paused" and current["action"] == "resume"
    assert current["completed"] == 1 and current["total"] >= 2
    assert any(h["kind"] == "milestone" for h in detail["history"])
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    if app:
        app_command(api, shots, "--checkpoint", MIAO_CHECKPOINT_RUN=rid)
    if tui:
        asyncio.run(inspect_terminal(api, run, shots))
    assert api(route)["current"]["seq"] == current["seq"] and api("runs/" + rid)["state"] == "paused"
