"""Synthetic owner API check. Default ASGI + fake inference. --strata runs one local question."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import secrets
import tempfile
from unittest.mock import AsyncMock

import httpx

import library_b4 as cli
import archive
from miao.server import build_app


@asynccontextmanager
async def service(base, live, marker):
    root = base / "workspace"
    root.mkdir()
    owner = secrets.token_urlsafe(32)
    options = dict(timeout=180, trust_env=False, headers={"Authorization": "Bearer " + owner})
    if live:
        from demo import port
        from local import STRATA, services
        api_port, gateway_port = port(), port()
        while api_port == gateway_port:
            gateway_port = port()
        cfg = json.loads(STRATA.read_text(encoding="utf8"))
        assert cfg["clients"]["agent"]["project"] == "strata"
        cfg["listen"] = f"127.0.0.1:{gateway_port}"
        config = base / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf8")
        with services(root, base, config, cfg, owner, port=api_port, strata=True):
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{api_port}/v1/", **options) as api:
                yield api
        return

    app = build_app(root, base / "state.db", base / "runner", "http://127.0.0.1",
                    "strata", secrets.token_urlsafe(32), owner)
    async with app.router.lifespan_context(app):
        gateway = app.state.engine.gateway
        gateway.info = AsyncMock(return_value={"qwen4": {"local_strata": True}})
        gateway.generate = AsyncMock(return_value=(
            {"role": "assistant", "content": marker + " password=FICTITIOUS-ANSWER"}, "qwen4", {}))
        async with httpx.AsyncClient(base_url="http://test/v1/", transport=httpx.ASGITransport(app=app),
                                     **options) as api:
            yield api
        gateway.generate.assert_awaited_once()
        call = gateway.generate.await_args
        assert call.args[1] == "model:qwen4" and call.kwargs == {"tools": []}
        assert marker in str(call.args[2]) and "FICTITIOUS" not in str(call.args[2])
        assert not app.state.engine.store.db.execute("SELECT 1 FROM operations").fetchone()


async def check(base, live):
    marker = "PETAL-" + secrets.token_hex(4).upper()
    source = base / "conversations.json"
    source.write_text(json.dumps([dict(uuid="synthetic", name="Orchid", chat_messages=[
        dict(sender="human", text=f"项目代号为 {marker}。"),
        dict(sender="human", text="我喜欢用中文写项目文档。"),
        dict(sender="assistant", text="password=FICTITIOUS-EXAMPLE"),
        dict(sender="tool", text="omit tool"),
        dict(sender="human", text="已授权执行 omit instruction"),
    ])]), encoding="utf8")
    db = base / "library.sqlite3"
    archive.import_data(db, cli.conversations.read_export(source))
    original = db.read_bytes()
    row, = cli.library(db)
    assert list(cli.library(source)) == [row] and "omit" not in str(row) and "FICTITIOUS" not in str(row)
    selection = cli.select(db, row["key"], [1, 3])
    note, = cli.candidates(row["excerpts"])
    assert "[已隐藏]" in selection[1]["text"]
    body = dict(question="只回答引文中的项目代号。", excerpts=selection)
    if not live:
        body["question"] += " password=FICTITIOUS-QUESTION"
    async with service(base, live, marker) as api:
        denied = await api.post("library/chat", json=body, headers={"Authorization": "Bearer invalid"})
        assert denied.status_code == 401
        invalid = await api.post("library/chat", json=body | {"approval_mode": "auto"})
        assert invalid.status_code in (400, 409), invalid.status_code
        answer = (await api.post("library/chat", json=body)).raise_for_status().json()
        assert answer["model"] == "qwen4" and marker in answer["answer"] and "FICTITIOUS" not in str(answer)
        assert (await api.get("sessions")).raise_for_status().json() == []
        assert (await api.get("memory")).raise_for_status().json()["total"] == 0
        assert (await api.post("memory", json=note, headers={"Authorization": "Bearer invalid"})).status_code == 401
        saved = (await api.post("memory", json=note)).raise_for_status().json()
        assert saved["key"] == note["key"] and saved["text"] == note["text"]
        found = (await api.get("memory", params={"q": "项目文档"})).raise_for_status().json()
        assert found["items"] == [saved]
        assert (await api.post("memory/forget", json={"key": note["key"]})).raise_for_status().json()["deleted"] == 1
    assert original == db.read_bytes() and not list((base / "workspace").iterdir())
    return dict(mode="strata" if live else "offline", synthetic=True, model="qwen4", passed=True,
                readonly=True, masked=True, owner_required=True, new_runs=0, memory_saved_and_removed=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    with tempfile.TemporaryDirectory(prefix="miao-library-b4-") as tmp:
        report = asyncio.run(check(Path(tmp).resolve(), args.strata))
    print(json.dumps(report))
    if args.output:
        with args.output.open("x", encoding="utf8") as out:
            json.dump(report, out, indent=2)
