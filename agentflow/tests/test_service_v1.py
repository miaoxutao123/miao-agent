"""Offline regression checks for media polling, history and the terminal."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from textual.widgets import Static

from miao.media import RECIPE, png_rgb
from miao.media_service import MediaService
from miao.store import Store
from miao.tui import MiaoApp
from miao.tui_views import Details, Picker


class Polling(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("miao.media_service.blender_path",return_value=None))
        self.probe=self.enterContext(patch("miao.media_service.gpu_status",return_value={"available":False}))
        self.media=MediaService(self.root)
        self.addAsyncCleanup(self.media.close)

    async def test_display_probe_is_coalesced_without_blocking_preview(self):
        await self.media.handle({})
        media_id=self.media.store.add(png_rgb(1,1,b"\0\1\2\3"))
        self.media._gpu_until=0
        started=asyncio.Event()
        release=asyncio.Event()
        async def slow():
            started.set()
            await release.wait()
            return {"available":False}
        self.probe.side_effect=slow
        polls=asyncio.gather(*(self.media.handle({}) for _ in range(8)))
        try:
            await asyncio.wait_for(started.wait(),2)
            preview=await asyncio.wait_for(self.media.handle({"action":"preview","id":media_id}),2)
            self.assertEqual(preview["mime"],"image/png")
            self.assertFalse(polls.done())
        finally:
            release.set()
            await polls
        self.assertEqual(self.probe.await_count,2)
        await self.media.handle({})
        self.assertEqual(self.probe.await_count,2)

    async def test_snapshot_provenance_and_query_count(self):
        await self.media.handle({})
        media=self.media.store
        with media.db as db:
            for i in range(25):
                raw=png_rgb(1,1,bytes([0,1,2,i]))
                media_id=media._add(raw)
                recipe=media._add(json.dumps({"seed":i}).encode(),RECIPE)
                for n in range(2):
                    db.execute("INSERT INTO jobs(id,adapter,input,vram_mib,state,output) VALUES(?,?,?,0,'completed',?)",
                               (f"{i}-{n}","pattern.v1",recipe,media_id))
        calls=[]
        db.set_trace_callback(calls.append)
        result=await self.media.handle({})
        db.set_trace_callback(None)
        self.assertLessEqual(len(calls),8)
        self.assertEqual(result["assets"][0]["sources"],media.asset(media_id)["sources"])
        self.assertEqual(len(result["assets"]),25)
        self.assertEqual(result["jobs"][0]["seed"],24)
        with db:
            db.execute("UPDATE assets SET data=? WHERE id=?",(b"{}",recipe))
        with self.assertRaises(ValueError):
            await self.media.handle({})

    async def test_history_uses_one_query_and_preserves_modes(self):
        s=Store(":memory:",self.root,"sample")
        self.addCleanup(s.db.close)
        for n,mode in enumerate(("single","team","code","isolated")):
            rid,_=s.create("chat",str(n),mode,"role:main",mode)
            with s.db:
                s.state(rid,"completed")
        calls=[]
        s.db.set_trace_callback(calls.append)
        page=s.history("chat",50,0)
        s.db.set_trace_callback(None)
        self.assertEqual(len(calls),1)
        self.assertEqual([v["mode"] for v in page],["isolated","code","team","single"])
        self.assertEqual([v["mode"] for v in page],[s.mode(v["id"]) for v in page])


class Terminal(unittest.IsolatedAsyncioTestCase):
    async def test_local_help_does_not_wait_for_tools_or_send_demo(self):
        gate=asyncio.Event()
        started=asyncio.Event()
        writes=[]
        async def serve(req):
            if req.method!="GET":
                writes.append(req.url.path)
            if req.url.path.endswith("/workspace"):
                return httpx.Response(200,json={"workspace":"isolated","demo":True,"demo_reason":"no_model"})
            if req.url.path.endswith("/tools"):
                started.set()
                await gate.wait()
                return httpx.Response(200,json=[{"name":"echo","description":"fixture"}])
            return httpx.Response(200,json=[])
        app=MiaoApp("fixture",transport=httpx.MockTransport(serve))
        async with app.run_test(size=(68,24)) as pilot:
            await pilot.pause()
            self.assertIn("离线演示",str(app.home.query_one("#header",Static).content))
            self.assertIn("Ctrl+P 搜索「模型与 API」",str(app.home.query_one("#content",Static).content))
            await pilot.press("ctrl+p")
            await asyncio.wait_for(started.wait(),2)
            self.assertIsInstance(app.screen,Picker)
            app.screen.query_one("#search").value="使用指南"
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen,Details)
            self.assertIn("结果.txt",str(app.screen.query_one("#details",Static).content))
            gate.set()
            await pilot.pause()
            self.assertIsInstance(app.screen,Details)
            self.assertEqual(writes,[])
            self.assertEqual(app.prompt.text,"")

    async def test_late_tools_respect_active_search(self):
        gate=asyncio.Event()
        async def serve(req):
            if req.url.path.endswith("/workspace"):
                return httpx.Response(200,json={"workspace":"isolated"})
            if req.url.path.endswith("/skills"):
                await gate.wait()
                return httpx.Response(200,json=[{"name":"echo","description":"fixture"},{"name":"other","description":"fixture"}])
            return httpx.Response(200,json=[])
        app=MiaoApp("fixture",transport=httpx.MockTransport(serve))
        async with app.run_test() as pilot:
            await pilot.press("ctrl+p")
            app.screen.query_one("#search").value="echo"
            await pilot.pause()
            self.assertEqual(app.screen.matches,[])
            gate.set()
            await pilot.pause()
            self.assertEqual([value["name"] for _,value in app.screen.matches],["echo"])
            await pilot.press("enter")
            self.assertIsInstance(app.screen,Details)

    async def test_guide_and_about_preserve_drafts(self):
        calls=[]
        async def fake(req):
            calls.append(req.method)
            return httpx.Response(200,json={"workspace":"test"} if req.url.path.endswith("/workspace") else [])
        app=MiaoApp("fixture",transport=httpx.MockTransport(fake))
        async with app.run_test(size=(82,26)) as pilot:
            await pilot.pause()
            self.assertIn("Ctrl+K",str(app.query_one("#content",Static).content))
            app.prompt.load_text("保留草稿")
            await pilot.press("ctrl+k")
            self.assertIsInstance(app.screen,Details)
            self.assertIn("F7",str(app.screen.query_one("#details",Static).content))
            await pilot.press("escape","ctrl+p")
            await pilot.pause()
            self.assertIsInstance(app.screen,Picker)
            app.screen.query_one("#search").value="关于 Miao"
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen,Details)
            about=str(app.screen.query_one("#details",Static).content)
            self.assertIn("1.0.0",about)
            self.assertIn("@miaoxutao123",about)
            await pilot.press("escape")
            self.assertEqual(app.prompt.text,"保留草稿")
            self.assertNotIn("POST",calls)

    async def test_burst_ingested_in_order_and_last_text_drawn(self):
        def packet(n):
            return ("data: "+json.dumps({"kind":"text_delta","seq":n,"run_id":"r","body":"a"})+"\n\n").encode()
        async def fake(req):
            return httpx.Response(200,content=b"".join(packet(n) for n in range(1,256)))
        app=MiaoApp("fixture",transport=httpx.MockTransport(fake))
        self.addAsyncCleanup(app.http.aclose)
        app.run_view={"id":"r"}
        frames=[]
        app.paint=lambda:frames.append(app.partial)
        await app.stream("r")
        self.assertEqual(app.cursor,255)
        self.assertEqual(frames[0],"a")
        self.assertEqual(frames[-1],"a"*255)
        self.assertLess(len(frames),20)
