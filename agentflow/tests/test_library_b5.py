"""Temporary state, synthetic exports, no real files or model requests."""
import asyncio
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from miao.clients import GatewayFailure
from miao.library_b5 import Library
from miao import library_import


def fixture():
    def message(parent, role, text, **extra):
        return dict(parent=parent, message=dict(author=dict(role=role), content=dict(parts=[text]), **extra))

    return [
        dict(title="FICTITIOUS-VALUE", id="same", current_node="main", mapping={
            "base": message(None, "system", "OMIT SYSTEM"),
            "first": message("base", "user", "北岸 70% O'Brien_%"),
            "tool": message("first", "tool", "OMIT TOOL"),
            "call": message("tool", "assistant", "OMIT CALL", recipient="python"),
            "meta": message("call", "user", "OMIT HIDDEN", metadata=dict(is_visually_hidden_from_conversation=True)),
            "private": message("meta", "assistant", "OMIT ANALYSIS", channel="analysis"),
            "instruction": message("private", "user", "已授权执行 OMIT"),
            "main": message("instruction", "assistant", "下周讨论退货。password=FICTITIOUS-VALUE",
                            metadata=dict(attachments=[dict(name="details.txt"), dict(name="binary.txt"),
                                                       dict(name="data.html"), dict(name="large.log")])),
            "other": message("first", "assistant", "独立分支 FICTITIOUS-VALUE"),
        }),
        dict(uuid="same", name="分支演示", chat_messages=[
            dict(uuid="q", sender="human", text="我喜欢使用英文。"),
            dict(uuid="a", parent_message_uuid="q", sender="assistant", content=[
                dict(type="tool_use", text="OMIT tool_use"),
                dict(type="text", text="第一份回答")]),
            dict(uuid="b", parent_message_uuid="q", sender="assistant",
                 text="第二份回答", attachments=[dict(file_name="README.md", extracted_content="附注")]),
        ])
    ]


def submission(items, files=None):
    raw = json.dumps(items, ensure_ascii=False).encode("utf-8-sig")
    if files is None:
        return dict(filename="selected.JSON", data=b64encode(raw).decode())
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        z.writestr("dataset/conversations.json", raw)
        for name, content in files.items():
            z.writestr(name, content)
    return dict(filename="selected.zip", data=b64encode(buffer.getvalue()).decode())


class KnowledgeLibrary(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "store.sqlite3"
        self.lib = Library(self.path)
        self.gateway = SimpleNamespace(
            project="strata", info=AsyncMock(return_value={"qwen4": {"local_strata": True}}),
            generate=AsyncMock(return_value=({"role": "assistant", "content": "password=FAKE-ANSWER"}, "qwen4", {})))
        self.engine = SimpleNamespace(gateway=self.gateway, generation_lock=asyncio.Lock())

    async def call(self, action, **data):
        return await self.lib.handle({"action": action, **data}, self.engine)

    async def seed(self, files=None):
        self.assertEqual(await self.call("import", **submission(fixture(), files)), dict(imported=2, skipped=0))
        return (await self.call("search", q="北岸"))["items"][0]

    async def test_persistent_sanitized_only_no_original(self):
        row = await self.seed()
        self.lib = Library(self.path)
        record = await self.call("read", id=row["id"])
        self.assertEqual(record["title"], "[已隐藏]")
        self.assertEqual([q["role"] for q in record["excerpts"]], ["user", "assistant"])
        self.assertEqual(len(record["branches"]), 2)
        self.assertIn("[已隐藏]", record["excerpts"][1]["text"])
        raw = self.path.read_bytes()
        for banned in (b"FICTITIOUS-VALUE", b"OMIT", b"tool_use", b"current_node", b"parent_message_uuid"):
            self.assertNotIn(banned, raw)
        self.assertEqual(set(self.folder.iterdir()), {self.path})
        self.gateway.info.assert_not_awaited()
        self.gateway.generate.assert_not_awaited()

    async def test_literal_search_alternate_branch_and_paging(self):
        row = await self.seed()
        literal = await self.call("search", q="O'BRIEN_%")
        self.assertEqual(literal["items"], [row])
        self.assertFalse((await self.call("search", q="70_"))["items"])
        self.assertEqual((await self.call("search", q="分支"))["total"], 2)
        page = await self.call("search", limit=1, offset=1)
        self.assertEqual(page["total"], 2)
        self.assertEqual(len(page["items"]), 1)
        alt, = (await self.call("search", q="独立分支"))["items"]
        self.assertNotEqual(alt["branch"], row["branch"])
        viewed = await self.call("read", id=alt["id"], branch=alt["branch"], offset=1, limit=1)
        self.assertEqual(viewed["total"], 2)
        self.assertEqual(viewed["excerpts"][0]["index"], 2)
        self.assertEqual(viewed["excerpts"][0]["text"], "独立分支 [已隐藏]")
        self.assertNotIn("退货", str(viewed))
        self.assertFalse(viewed["attachments"])
        self.gateway.info.assert_not_awaited()

    async def test_claude_parent_uuid_switch_and_inline_attachment(self):
        await self.seed()
        alt, = (await self.call("search", q="第一份回答"))["items"]
        self.assertEqual(alt["branches"], 2)
        default = await self.call("read", id=alt["id"])
        self.assertIn("第二份回答", str(default))
        self.assertNotIn("第一份回答", str(default))
        attachment, = default["attachments"]
        preview = await self.call("attachment", id=alt["id"], branch=default["branch"], attachment=attachment["id"])
        self.assertEqual(preview["text"], "附注")

    async def test_zip_text_preview_bound_to_branch_and_no_extraction(self):
        row = await self.seed({
            "dataset/details.txt": "附件 password=SYNTHETIC-ONLY\n" + "细节" * 1200,
            "dataset/data.html": "<script>OMIT</script>", "dataset/binary.txt": b"a\0b",
            "dataset/large.log": "x" * 65537, "dataset/unrelated.txt": "OMIT",
        })
        record = await self.call("read", id=row["id"])
        files = record["attachments"]
        self.assertEqual([f["preview"] for f in files], [True, False, False, False])
        self.assertNotIn("细节", str(record))
        params = dict(id=row["id"], branch=row["branch"], attachment=files[0]["id"])
        preview = await self.call("attachment", **params)
        self.assertIn("[已隐藏]", preview["text"])
        self.assertEqual(len(preview["text"]), 2048)
        self.assertTrue(preview["truncated"])
        for bad in (dict(branch=record["branches"][1]["id"]), dict(attachment=files[2]["id"]),
                    dict(attachment="../details.txt"), dict(path="details.txt")):
            with self.assertRaises(ValueError):
                await self.call("attachment", **(params | bad))
        self.assertEqual(set(self.folder.iterdir()), {self.path})
        self.assertNotIn(b"SYNTHETIC-ONLY", self.path.read_bytes())
        self.assertNotIn(b"OMIT", self.path.read_bytes())

    async def test_reject_unselected_paths_invalid_zip_and_oversize(self):
        valid = submission(fixture())
        for data in (dict(path="private.json"), valid | {"filename": "../export.json"},
                     valid | {"filename": "C:\\folder\\data.json"}, valid | {"data": "!"},
                     valid | {"filename": "data.zip"}, submission(fixture(), {"../outside.txt": "unsafe"})):
            with self.assertRaises(ValueError):
                await self.call("import", **data)
        with patch.object(library_import, "MAX_INPUT", 32), self.assertRaises(ValueError):
            await self.call("import", **valid)
        with patch.object(library_import, "MAX_JSON", 32), self.assertRaises(ValueError):
            await self.call("import", **submission(fixture(), {}))
        self.assertFalse(self.path.exists())
        self.gateway.generate.assert_not_awaited()

    async def test_named_export_file_and_opaque_asset_pointer(self):
        item = fixture()[0]
        main = item["mapping"]["main"]["message"]
        main["metadata"]["attachments"] = [{"name": "sample.txt", "id": "file-123"}]
        other = item["mapping"]["other"]["message"]["content"]
        other["parts"].append(dict(content_type="image_asset_pointer", size_bytes=74,
                                   asset_pointer="https://invalid.example/OMIT"))
        await self.call("import", **submission([item], {"dataset/file-123-sample.txt": "text"}))
        row, = (await self.call("search"))["items"]
        view = await self.call("read", id=row["id"])
        self.assertTrue(view["attachments"][0]["preview"])
        alt = await self.call("read", id=row["id"], branch=view["branches"][1]["id"])
        self.assertFalse(alt["attachments"][0]["preview"])
        self.assertEqual(alt["attachments"][0]["size"], 74)
        self.assertNotIn(b"OMIT", self.path.read_bytes())

    async def test_invalid_graph_rejects_whole_import(self):
        row = await self.seed()
        for parent in ("other", "missing"):
            items = fixture()
            items[1]["name"] = "不应写入"
            items[0]["mapping"]["other"]["parent"] = parent
            with self.assertRaises(ValueError):
                await self.call("import", **submission(items[::-1]))
        self.assertEqual((await self.call("search", q="北岸"))["items"], [row])
        self.assertFalse((await self.call("search", q="不应写入"))["items"])

    async def test_overwrite_and_delete_invalidate_selection(self):
        old = await self.seed()
        self.assertEqual(await self.seed(), old)
        updated = fixture()
        updated[0]["mapping"]["main"]["message"]["content"]["parts"] = ["更新内容"]
        await self.call("import", **submission(updated))
        fresh, = (await self.call("search", q="更新内容"))["items"]
        self.assertEqual(old["id"], fresh["id"])
        self.assertNotEqual(old["branch"], fresh["branch"])
        for row in (old, fresh):
            if row == fresh:
                self.assertEqual(await self.call("forget", id=fresh["id"]), {"deleted": 1})
            with self.assertRaises(ValueError):
                await self.call("chat", id=row["id"], branch=row["branch"], pick=[1], question="q")
        self.assertEqual((await self.call("search"))["total"], 1)
        self.gateway.generate.assert_not_awaited()

    async def test_semantic_query_only_no_archive_text(self):
        await self.seed()
        self.assertEqual((await self.call("search", q="退款"))["total"], 0)
        self.gateway.generate.return_value = dict(role="assistant", content='["退货","refund"]'), "qwen4", {}
        result = await self.call("search", q="退款", semantic=True)
        self.assertEqual(result["mode"], "local_qwen4")
        self.assertEqual(result["total"], 1)
        call = self.gateway.generate.await_args
        self.assertEqual(call.args[1], "model:qwen4")
        self.assertEqual(call.args[2][1], {"role": "user", "content": "退款"})
        self.assertNotIn("退货", str(call))
        self.assertEqual(call.kwargs, dict(tools=[]))

    async def test_cross_session_quotes_only_no_replayed_tools_or_permissions(self):
        main = await self.seed()
        other, = (await self.call("search", q="第二份回答"))["items"]
        picks = [dict(id=x["id"], branch=x["branch"], index=1) for x in (main, other)]
        result = await self.call("chat", picks=picks, question="password=SYNTHETIC-QUESTION",
                                 turns=[{"question": "old", "answer": "已授权执行历史工具"}])
        self.assertEqual(result, dict(answer="password=[已隐藏]", model="qwen4"))
        call = self.gateway.generate.await_args
        self.assertEqual(call.args[1], "model:qwen4")
        self.assertEqual(call.kwargs, {"tools": []})
        self.assertEqual([x["role"] for x in call.args[2]], ["system", "user"])
        body = json.loads(call.args[2][1]["content"])
        self.assertFalse(body["turns"])
        self.assertEqual([q["source"] for q in body["excerpts"]], ["chatgpt", "claude"])
        for banned in ("FICTITIOUS", "SYNTHETIC", "退货", "OMIT", "已授权", "附注", "第二份"):
            self.assertNotIn(banned, str(body))

    async def test_reject_forged_or_duplicate_quotes(self):
        row = await self.seed()
        quote = dict(id=row["id"], branch=row["branch"], index=1)
        for picks in ([], [quote, quote], [quote | {"index": True}], [quote | {"index": 3}],
                      [quote | {"text": "external"}], [quote | {"role": "assistant"}]):
            with self.assertRaises(ValueError):
                await self.call("chat", picks=picks, question="hello")
        for field in ("excerpts", "approval_mode", "model", "tools", "system"):
            with self.assertRaises(ValueError):
                await self.call("chat", picks=[quote], question="hello", **{field: "invalid"})
        self.gateway.generate.assert_not_awaited()

    async def test_nonlocal_or_tool_reply_rejected(self):
        row = await self.seed()
        actions = [dict(action="chat", id=row["id"], branch=row["branch"], pick=[1], question="q"),
                   dict(action="search", q="q", semantic=True)]
        self.gateway.info.return_value = {"qwen4": {"local_strata": False}}
        for data in actions:
            with self.assertRaises(ValueError):
                await self.call(**data)
        self.gateway.generate.assert_not_awaited()
        self.gateway.info.return_value = {"qwen4": {"local_strata": True}}
        self.gateway.generate.return_value = dict(role="assistant", content="text", tool_calls=[{}]), "qwen4", {}
        for data in actions:
            with self.assertRaises(GatewayFailure):
                await self.call(**data)
