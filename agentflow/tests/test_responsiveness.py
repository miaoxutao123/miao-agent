"""Busy dashboards must not re-read unchanged execution transcripts."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from miao.rc_flow import Workflows
from miao.rc_files import atomic_json


class HistoryCache(IsolatedAsyncioTestCase):
    async def test_list_is_bounded_invalidates_and_never_caches_a_download(self):
        base=Path(self.enterContext(TemporaryDirectory()))
        service=Workflows(base,SimpleNamespace(gateway=SimpleNamespace(project='strata')))
        key="2"*32
        folder=base/key
        folder.mkdir()
        stub={"id":key,"goal":"test","status":"completed","plan":[],"steps":[
            {"tool":"read","status":"ok","model":"fixture","observation":"never expose this"}]}
        atomic_json(folder/"run.json",stub)
        with patch.object(service,"load",wraps=service.load) as reads:
            responses=await asyncio.gather(*(service.handle({"action":"list"}) for _ in range(6)))
            self.assertEqual(reads.call_count,1)
            self.assertNotIn("never expose",json.dumps(responses))
            atomic_json(folder/"run.json",stub|{"goal":"another version"})
            state=await service.handle({"action":"list"})
            self.assertEqual(state["runs"][0]["goal"],"another version")
            self.assertEqual(reads.call_count,2)
            (folder/"run.json").unlink()
            self.assertEqual((await service.handle({"action":"list"}))["runs"],[])
            with self.assertRaises(ValueError):
                await service.handle({"action":"get","id":key})

    async def test_incomplete_new_folder_is_skipped(self):
        base=Path(self.enterContext(TemporaryDirectory()))
        service=Workflows(base,SimpleNamespace(gateway=SimpleNamespace(project='strata')))
        (base/("a"*32)).mkdir()
        self.assertFalse((await service.handle({"action":"list"}))["runs"])
