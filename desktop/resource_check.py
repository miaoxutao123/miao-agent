"""Run the Beta 5 clients against a private loopback app and a synthetic, tool-free gateway."""
import asyncio
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import time
import wave

import uvicorn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agentflow"))
from miao.server import build_app


def samples():
    def node(parent, role, text):
        return {"parent": parent, "message": {"author": {"role": role}, "content": {"parts": [text]}}}
    return [
        {"title": "海岸观测站 · 野外记录", "id": "coast", "current_node": "a", "mapping": {
            "q": node(None, "user", "如何为海岸观测站安排巡检？"),
            "a": node("q", "assistant", "每周一检查太阳能板和雨量筒，记录供电电压。"),
            "b": node("q", "assistant", "大风过后应加查固定支架，清理传感器表面的盐雾。")}},
        {"name": "传感器校准流程", "uuid": "sensor", "chat_messages": [
            {"sender": "human", "text": "海岸观测站的温度传感器多久校准一次？"},
            {"sender": "assistant", "text": "每月与参考温度计对照，并填写校准记录。"}]}]


def choose_sample(pid, title, file):
    """Only target the hidden child created by this test, never keyboard or focus."""
    import ctypes as c
    from ctypes import wintypes as w
    user = c.WinDLL("user32", use_last_error=True)
    user.FindWindowW.restype = w.HWND
    user.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    end = time.monotonic() + 35
    while time.monotonic() < end:
        hwnd = w.HWND(user.FindWindowW("#32770", title))
        owner = w.DWORD()
        if hwnd and user.GetWindowThreadProcessId(hwnd, c.byref(owner)) and owner.value == pid:
            edits = []
            @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
            def fields(child, _):
                name = c.create_unicode_buffer(64)
                user.GetClassNameW(w.HWND(child), name, len(name))
                if name.value == "Edit" and user.IsWindowVisible(w.HWND(child)):
                    edits.append(w.HWND(child))
                return True
            user.EnumChildWindows(hwnd, fields, 0)
            if len(edits) == 1:
                edit = edits[0]
                sample = c.create_unicode_buffer(str(file))
                user.SendMessageW(edit, 0x000C, 0, sample)  # WM_SETTEXT
                seen = c.create_unicode_buffer(32768)
                user.SendMessageW(edit, 0x000D, len(seen), seen)  # WM_GETTEXT
                if seen.value == str(file):
                    user.PostMessageW(hwnd, 0x0111, 1, 0)  # IDOK
                    return
        time.sleep(.08)
    raise RuntimeError("native fixture window unavailable")


async def main():
    picker = "--picker" in sys.argv
    if picker and (os.name != "nt" or "--native" not in sys.argv):
        raise ValueError("use --native --picker on Windows")
    with tempfile.TemporaryDirectory(prefix="miao-client-") as base, socket.socket() as sock:
        root = Path(base) / "CoastalLab"
        root.mkdir()
        owner = secrets.token_hex(24)
        os.environ["MIAO_VARIABLE_DB"] = str(Path(base) / "vault.db")
        app = build_app(root, root.parent / "flow.db", root.parent / "runner",
                        "http://127.0.0.1:1", "strata", secrets.token_hex(24), owner, context_tokens=0)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, lifespan="on"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(20):
                while not server.started and not task.done():
                    await asyncio.sleep(.05)
            if not server.started:
                raise RuntimeError("loopback app failed")
            engine = app.state.engine
            async def info(key):
                if key == "models":
                    return {"qwen4": {"local_strata": True, "tools": True, "inflight": 0, "queued": 0, "max_inflight": 1}}
                return {"project": "strata", "models": [], "spent_micros": 0, "reserved_micros": 0}
            async def generate(_, selector, messages, *, tools):
                assert selector == "model:qwen4" and tools == []
                payload = json.loads(messages[-1]["content"])
                quotes = payload["excerpts"]
                assert len(quotes) == 2 and {q["source"] for q in quotes} == {"claude", "chatgpt"}
                assert "盐雾" in str(quotes) and "每月" in str(quotes)
                return ({"role": "assistant", "content": "大风后清理盐雾，每月核对温度传感器并填写校准记录。"}, "qwen4", {})
            engine.gateway.info, engine.gateway.generate = info, generate
            raw = json.dumps(samples()).encode()
            if picker:
                export = Path(base) / "conversations.json"
                export.write_bytes(raw)
                audio = Path(base) / "silence.wav"
                with wave.open(str(audio),"wb") as stream:
                    stream.setparams((1,2,8000,8000,"NONE",""))
                    stream.writeframes(bytes(16000))
            else:
                result = await app.state.library.handle({"action":"import","filename":"conversations.json",
                    "data":base64.b64encode(raw).decode()}, engine)
                assert result["imported"] == 2, result
            if os.name == "nt":
                _, save = engine.variables.prepare("sample", "API_KEY=" + secrets.token_hex(18),
                    [{"index":0, "name":"LAB_API_KEY", "scope":"project"}])
                with engine.store.db:
                    save(True)
            args = ["node", str(HERE/"test.mjs"), "--resource-fixture"]
            if "--native" in sys.argv:
                args.append("--native")
            if picker:
                args.append("--fixture-picker")
            proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,env={**os.environ,
                "MIAO_FIXTURE_OWNER":owner, "MIAO_FIXTURE_PORT":str(sock.getsockname()[1])})
            async for line in proc.stdout:
                if picker and line.startswith(b"MIAO_TEST_HOST "):
                    pid = int(line.split()[1])
                    await asyncio.to_thread(choose_sample,pid,"Miao · 导入媒体",audio)
                    await asyncio.to_thread(choose_sample,pid,"Miao · 导入会话知识库",export)
                else:
                    print(line.decode().rstrip())
            if await proc.wait():
                raise RuntimeError("client acceptance failed")
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    asyncio.run(main())
