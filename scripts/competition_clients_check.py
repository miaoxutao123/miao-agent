"""Run the native and terminal comparison screens against a synthetic project."""
import asyncio
from pathlib import Path

from parallel_app_check import app_command


async def inspect_terminal(api, run_ids, result, shots):
    from coding_clients_check import MiaoApp
    from isolated_clients_check import wait_for
    from miao.tui_adaptive import Contest, QualityHistory
    from miao.tui_comparison import PatchPair
    from miao.tui_views import Details, Picker

    client = MiaoApp(api.owner, api.port)
    async with client.run_test(size=(132, 42)) as pilot:
        await pilot.press("ctrl+p")
        await wait_for(lambda: isinstance(client.screen, Picker))
        client.screen.query_one("#search").value = "项目质量趋势"
        await pilot.pause()
        await pilot.press("enter")
        await wait_for(lambda: isinstance(client.screen, QualityHistory) and len(client.screen.query("#compare")))
        await pilot.pause()
        await pilot.click("#compare")
        await wait_for(lambda: isinstance(client.screen, Contest) and len(client.screen.query("#candidates")))
        await pilot.pause()
        choices = client.screen.query_one("#candidates")
        for rid in run_ids:
            choices.select(rid)
        await pilot.pause()
        assert choices.selected == run_ids
        await pilot.click("#rank")
        await wait_for(lambda: isinstance(client.screen, Details) and len(client.screen.query("#details")))
        await pilot.pause()
        text = str(client.screen.query_one("#details").content)
        winner = result["selected"]
        assert ("建议查看 " + winner[:10] if winner else "没有符合条件的方案") in text
        assert all(rid[:10] in text for rid in run_ids)
        assert str(result["duplicates"]) + " 份重复" in text
        if shots:
            (shots / "tui-competition.svg").write_text(client.export_screenshot(title="Miao · 对比隔离方案"), "utf-8")
        assert "已用" in text and "建议停止" in text
        await pilot.press("p")
        await wait_for(lambda: isinstance(client.screen, PatchPair) and len(client.screen.query("#diff-1"))
                       and "只读预览" in str(client.screen.query_one("#pair-status").content))
        await pilot.pause()
        assert all("+" in str(client.screen.query_one(f"#diff-{i}").content) for i in (0, 1))
        if shots:
            (shots / "tui-competition-pair.svg").write_text(client.export_screenshot(title="Miao · 并排审查"), "utf-8")
        print("PASS TUI compared isolated candidates", flush=True)


def inspect_clients(api, run_ids: list[str], result: dict, app: bool, tui: bool, shots: Path | None):
    assert 2 <= len(run_ids) <= 6 and {row["id"] for row in result["ranked"]} == set(run_ids)
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    if app:
        app_command(api, shots, "--competition", MIAO_CANDIDATES=",".join(run_ids), MIAO_SELECTED=result["selected"] or "")
    if tui:
        asyncio.run(inspect_terminal(api, run_ids, result, shots))
