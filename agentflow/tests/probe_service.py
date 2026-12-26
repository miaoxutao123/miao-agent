"""Offline synthetic performance probe. Run via the project's Python interpreter."""
import asyncio
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
import threading
from time import perf_counter, sleep
from unittest.mock import patch

import httpx

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from miao.media import png_rgb, RECIPE
from miao.media_service import MediaService
from miao.tui import MiaoApp
from miao.tui_views import timeline
from miao.store import Store
from miao.workspace_hub import WorkspaceHub


async def measure_media(base):
    media=MediaService(base)
    async def probe():
        await asyncio.sleep(.05)
        return {"available": False}
    try:
        with patch("miao.media_service.gpu_status",side_effect=probe) as mock, patch("miao.media_service.blender_path",return_value=None):
            start=perf_counter()
            await asyncio.gather(*(media.handle({}) for _ in range(8)))
            result={"poll_ms":round((perf_counter()-start)*1000,1),"poll_probes":mock.await_count}
        store=media.store
        with store.db:
            for slot in range(600):
                pix=b"\0"+slot.to_bytes(3,"big")
                out=store._add(png_rgb(1,1,pix))
                source=store._add(json.dumps({"seed":slot,"prompt":"test"}).encode(),RECIPE)
                store.db.execute("INSERT INTO jobs (id,adapter,input,vram_mib,state,output) VALUES(?,?,?,0,'completed',?)",
                                 (str(slot),"pattern.v1",source,out))
        calls=0
        def trace(sql):
            nonlocal calls
            if sql.upper().lstrip().startswith(("SELECT","WITH")):
                calls+=1
        store.db.set_trace_callback(trace)
        snap=media._snapshot({},[])
        store.db.set_trace_callback(None)
        assert len(snap["assets"])==len(snap["jobs"])==600
        assert snap["assets"][0]["sources"][0]["id"]=="599" and snap["jobs"][0]["seed"]==599
        times=[]
        for _ in range(7):
            t0=perf_counter()
            media._snapshot({},[])
            times.append((perf_counter()-t0)*1000)
        return result | {"selects":calls,"snapshot_median_ms":round(median(times),1)}
    finally:
        await media.close()


async def measure_stream():
    stream="".join("data: "+json.dumps(dict(run_id="r",seq=i+1,kind="text_delta",body="A"))+"\n\n" for i in range(512))
    async def serve(req):
        return httpx.Response(200,content=stream.encode())
    app=MiaoApp("synthetic",transport=httpx.MockTransport(serve))
    draws=0
    app.run_view={"id":"r"}
    app.events=[dict(kind="message",body={"role":"user","content":"seed "*32}) for _ in range(40)]
    def draw():
        nonlocal draws
        draws+=1
        timeline(app.events)
    app.paint=draw
    try:
        start=perf_counter()
        await app.stream("r")
        assert app.cursor==512 and app.partial=="A"*512
        return {"draws":draws,"ms":round((perf_counter()-start)*1000,1)}
    finally:
        await app.http.aclose()


def measure_hub(base):
    catalog=base/"shared.db"
    def hold_lock(mode,ready):
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("BEGIN "+mode)
            db.execute("UPDATE projects SET favorite=1 WHERE path=?", (str(base/"b"),))
            ready.set()
            sleep(.25)
    with ExitStack() as stack:
        hubs=[]
        for name in ("a","b"):
            root=base/name
            root.mkdir()
            store=Store(base/(name+".db"),root,"local")
            stack.callback(store.db.close)
            hubs.append(WorkspaceHub(store,root,catalog))
        samples={"IMMEDIATE":[], "EXCLUSIVE":[]}
        for mode,durations in samples.items():
            for _ in range(4):
                ready=threading.Event()
                worker=threading.Thread(target=hold_lock,args=(mode,ready))
                worker.start()
                try:
                    assert ready.wait(5)
                    start=perf_counter()
                    hubs[0].view()
                    durations.append(round((perf_counter()-start)*1000,1))
                finally:
                    worker.join()
        return samples


async def main():
    with TemporaryDirectory() as root:
        print(json.dumps({"media":await measure_media(Path(root)), "stream":await measure_stream(),
                          "catalog_ms":measure_hub(Path(root).resolve())}))


if __name__=="__main__":
    asyncio.run(main())
