"""Real Strata client checks. Only approves a single exact write in a temporary workspace."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile

from demo import ROOT, port
from local import STRATA, services

sys.path.insert(0, str(ROOT / "agentflow"))
from miao.tui import MiaoApp


async def wait_state(app, target):
    async with asyncio.timeout(160):
        while app.run_view.get("state") != target:
            if app.run_view.get("state") in ("blocked", "unknown", "completed"):
                raise AssertionError((target, app.run_view))
            await asyncio.sleep(.1)


async def team(work, token, ag, shots):
    codes = {name: secrets.token_hex(4).upper() for name in ("left.txt", "right.txt")}
    for name, code in codes.items():
        (work / name).write_text("项目编号 " + code, encoding="utf-8")
    app = MiaoApp(token, ag, session="review")
    async with app.run_test(size=(124, 36)) as pilot:
        app.prompt.text = ("请严格分成两个子任务。一个读取 left.txt 的项目编号，另一个读取 right.txt 的项目编号。"
                           "最后直接使用子任务回执汇总两个编号，不重复查询。")
        await pilot.press("f6", "ctrl+enter")
        await wait_state(app, "completed")
        view = app.run_view
        assert view["mode"] == "team" and all(v in view["answer"] for v in codes.values()), view
        path = "runs/" + view["id"]
        events = await app.request(path + "/events")
        receipts = [e["body"] for e in events if e["kind"] == "team_agent" and e["body"]["state"] == "completed"]
        assert {r["agent"] for r in receipts} == {"A1", "A2"}, receipts
        assert {s["arguments"]["path"] for r in receipts for s in r["sources"] if s.get("sha256")} == set(codes)
        assert any(e["kind"] == "text_delta" for e in events)
        cursor = next(e["seq"] for e in events if e["kind"] == "team_plan")
        stream = await app.http.get(path + "/stream?after=0", headers={"Last-Event-ID": str(cursor)})
        stream.raise_for_status()
        seen = [json.loads(line[5:]) for line in stream.text.splitlines() if line.startswith("data:")]
        assert seen == [e for e in events if e["seq"] > cursor]
        await pilot.pause()
        assert app.cursor == events[-1]["seq"]
        if shots:
            (shots / "tui.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), encoding="utf-8")
    print("PASS TUI submit, two Qwen4 workers, evidence, synthesis and SSE resume", flush=True)


async def desktop(harness, work, token, ag, shots, handoff):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))}
    env.update(MIAO_DAEMON_TOKEN=token, MIAO_PORT=str(ag), MIAO_APP_EXE=str(ROOT / "bin/miao-app.exe"))
    if shots:
        env["MIAO_APP_SHOTS"] = str(shots.resolve())
    proc = await asyncio.create_subprocess_exec("node", str(harness.resolve()), "--native",
                                                "--handoff" if handoff else "--live", env=env,
                                                stdout=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(200):
            if handoff:
                while line := await proc.stdout.readline():
                    if line.strip() == b"READY handoff waiting":
                        break
                else:
                    raise RuntimeError("App did not reach approval")
                app = MiaoApp(token, ag)
                async with app.run_test(size=(120, 32)) as pilot:
                    await wait_state(app, "waiting")
                    op = app.run_view["pending"]["body"]
                    output = work / "handoff.txt"
                    if (op["name"] != "write_file" or op["arguments"] != {"path": output.name, "content": "miao-42"}
                            or output.exists()):
                        raise AssertionError(op)
                    await pilot.press("f7")
                    await pilot.pause()
                    if shots:
                        (shots / "review.svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), encoding="utf-8")
                    await pilot.press("y")
                    await wait_state(app, "completed")
                    assert output.read_bytes() == b"miao-42"
                    events = await app.request("runs/" + app.run_view["id"] + "/events")
                    assert sum(e["kind"] == "dispatched" for e in events) == 1
            stdout, _ = await proc.communicate()
            print(stdout.decode("utf-8").strip(), flush=True)
            if proc.returncode:
                raise RuntimeError("desktop acceptance failed")
    finally:
        if proc.returncode is None:
            proc.terminate()
            await proc.wait()


async def check(args):
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        work = state / "示例工程"
        work.mkdir()
        cfg = json.loads(STRATA.read_text(encoding="utf-8"))
        gw, ag = port(), port()
        while gw == ag:
            ag = port()
        cfg["listen"] = "127.0.0.1:" + str(gw)
        config = state / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        token = secrets.token_hex(32)
        with services(work, state, config, cfg, token, port=ag, strata=True):
            if args.desktop:
                await desktop(args.desktop, work, token, ag, args.shots, True)
                await desktop(args.desktop, work, token, ag, args.shots, False)
            await team(work, token, ag, args.shots)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--desktop", type=Path, nargs="?", const=ROOT / "desktop/test.mjs",
                     help="also drive native WebView2 using the desktop Node test harness")
    cli.add_argument("--shots", type=Path)
    asyncio.run(check(cli.parse_args()))
