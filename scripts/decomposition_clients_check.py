"""Read-only inspection of the verified synthetic group created by decompose_check.py."""
import asyncio
from pathlib import Path

from parallel_app_check import app_command


async def inspect_terminal(api, group, shots):
    from coding_clients_check import MiaoApp
    from isolated_clients_check import wait_for
    from miao.tui_adaptive import TaskGraph
    from miao.tui_parallel import ParallelBoard
    from miao.tui_views import Details

    seed = next(t for t in group["tasks"] if t["id"] == "seed")
    client = MiaoApp(api.owner, api.port, session=seed["session"])
    async with client.run_test(size=(132, 42)) as pilot:
        async def capture(cls, selector, name):
            await wait_for(lambda: isinstance(client.screen, cls) and len(client.screen.query(selector)))
            await pilot.pause()
            if shots:
                (shots / f"tui-decompose-{name}.svg").write_text(client.export_screenshot(title="Miao · 拆解记录"), "utf-8")

        await wait_for(lambda: client.run_view.get("id") == seed["run_id"])
        await pilot.press("ctrl+g")
        await capture(ParallelBoard, "#group-tasks", "board")
        assert client.screen.group["id"] == group["id"]
        await pilot.press("g")
        await capture(TaskGraph, "#dag", "graph")
        graph = str(client.screen.query_one("#dag").content)
        assert " → total" in graph and graph.count("seed → ") == 2
        await pilot.click("#group-log")
        await capture(Details, "#details", "log")
        content = str(client.screen.query_one("#details").content)
        assert all(term in content for term in ["regions · 已拆解", "north.py", "south.py", "total"])
        print("PASS TUI replacement graph, inherited dependencies and decomposition history", flush=True)


def inspect_clients(api, group, app: bool, tui: bool, shots: Path | None):
    assert group["state"] == "ready_to_merge" and group["revision"] == 1 and group["retries_left"] == 0
    split, = group["decompositions"]
    assert split["original"]["id"] == "regions" and split["original"]["analysis"]["kind"] == "test"
    assert split["downstream"] == ["total"] and len(split["tasks"]) == 2
    members = {m["id"]: m for m in group["tasks"]}
    assert members["total"]["depends_on"] == split["leaves"]
    for child in split["tasks"]:
        member = members[child["id"]]
        assert member["depends_on"] == ["seed"] and member["decomposed_from"] == "regions"
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    if app:
        app_command(api, shots, "--decompose", MIAO_PARALLEL_GROUP=group["id"])
    if tui:
        asyncio.run(inspect_terminal(api, group, shots))
    after = api("parallel/" + group["id"])
    assert after["revision"] == 1 and after["state"] == "ready_to_merge" and not after["integration"]
