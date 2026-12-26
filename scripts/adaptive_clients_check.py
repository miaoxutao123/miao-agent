"""Read-only App and TUI checks after adaptive_check's synthetic test failures."""
import asyncio
from pathlib import Path

from parallel_app_check import app_command


async def inspect_terminal(api, group, shots, mode):
    from coding_clients_check import MiaoApp
    from isolated_clients_check import wait_for
    from miao.tui_inspect import Trail
    from miao.tui_monitor import WatchPanel
    from miao.tui_overview import Overview
    from miao.tui_parallel import ParallelBoard
    from miao.tui_views import Details

    first = group["tasks"][0]
    client = MiaoApp(api.owner, api.port, session=first["session"])
    async with client.run_test(size=(132, 42)) as pilot:
        async def capture(cls, selector, name):
            await wait_for(lambda: isinstance(client.screen, cls) and len(client.screen.query(selector)))
            await pilot.pause()
            if shots:
                (shots / f"tui-{mode}-{name}.svg").write_text(client.export_screenshot(title="Miao · 并行监控"), "utf-8")

        await wait_for(lambda: client.run_view.get("id") == first["run_id"])
        if mode in ("watch", "autonomy"):
            await pilot.press("ctrl+o")
            await wait_for(lambda: isinstance(client.screen, Overview) and len(client.screen.query("#fleet-search")))
            client.screen.query_one("#fleet-search").value = group["id"]
            await wait_for(lambda: len(client.screen.items) == 1 and client.screen.current == group["id"])
            await capture(Overview, "#fleet-view", "topology")
            await pilot.press("n")
            await wait_for(lambda: isinstance(client.screen, Trail) and len(client.screen.query("#trail-rows")))
            await pilot.pause()
            await pilot.press("end")
            await capture(Trail, "#trail-content", "trace")
            assert "全部上游" in str(client.screen.query_one("#trail-content").content)
            await pilot.press("escape", "r")
            await wait_for(lambda: isinstance(client.screen, Trail) and client.screen.replay)
            await pilot.pause()
            await pilot.press("up")
            await capture(Trail, "#trail-content", "replay")
            seq = group["watch"]["receipts"][1]["seq"]
            assert f"#{seq} " in str(client.screen.query_one("#trail-content").content)
            await pilot.press("escape")
            if mode == "autonomy":
                await pilot.press("h")
                await capture(Details, "#details", "changes")
                content = str(client.screen.query_one("#details").content)
                if any(v["status"] == "verified" for v in group["verifications"]):
                    assert "根因已核验" in content
                takeover = group["automations"][0]["model"]
                assert all(t in content for t in ("独立启动 → seed", "qwen4 → " + takeover, "回执纠偏", "追踪调用链", "停止自动重试"))
                await pilot.press("escape")
            await pilot.press("m")
            await capture(Overview, "#fleet-view", "usage")
            assert "qwen4" in str(client.screen.query_one("#fleet-view").content)
            if mode == "autonomy":
                print("PASS TUI inspected autonomous deployment and usage", flush=True)
                return
            await pilot.press("g")
            client.screen.query_one("#fleet-search").value = group["id"]
            await wait_for(lambda: len(client.screen.items) == 1 and client.screen.current == group["id"])
            await pilot.press("enter")
        else:
            await pilot.press("ctrl+g")
        await capture(ParallelBoard, "#group-tasks", "board")
        assert client.screen.group["id"] == group["id"]
        if mode == "adaptive":
            client.screen.query_one("#group-tasks").highlighted = next(
                i for i, t in enumerate(group["tasks"]) if t["id"] == "south")
            await pilot.press("a")
            await capture(Details, "#details", "strategy")
            content = str(client.screen.query_one("#details").content)
            assert all(word in content for word in ("断言失败", "回执纠偏", "追踪调用链", "停止自动重试", "连续 3 次"))
        else:
            await pilot.press("w")
            await capture(WatchPanel, "#watch-details", "history")
            label = str(client.screen.query_one("#watch-label").content)
            assert "值守结束" in label and "6 / 6" in label
            text = str(client.screen.query_one("#watch-details").content)
            assert text.count("edit_files") == text.count("bg_start") == 3
            assert all(row["operation_id"][:10] in text for row in group["watch"]["history"])
            assert client.screen.query_one("#start-watch").disabled and client.screen.query_one("#stop-watch").disabled
        print("PASS TUI", mode, "read-only inspection", flush=True)


def inspect(api, group, app, tui, shots, mode):
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    if app:
        extra = {"MIAO_TAKEOVER": group["automations"][0]["model"]} if mode == "autonomy" else {}
        app_command(api, shots, "--" + mode, MIAO_PARALLEL_GROUP=group["id"], **extra)
    if tui:
        asyncio.run(inspect_terminal(api, group, shots, mode))
    after = api("parallel/" + group["id"])
    assert after["revision"] == group["revision"] and after["state"] == group["state"]
    assert not after["integration"] and after.get("watch") == group.get("watch")


def inspect_clients(api, group, app: bool, tui: bool, shots: Path | None):
    south = next(t for t in group["tasks"] if t["id"] == "south")
    assert group["state"] == "blocked" and group["retries_left"] >= 1
    assert [trial["strategy"]["mode"] for trial in [*south["history"], south]] == ["correct", "trace", "stop"]
    assert south["strategy"]["streak"] == 3 and south["can_decompose"]
    inspect(api, group, app, tui, shots, "adaptive")
