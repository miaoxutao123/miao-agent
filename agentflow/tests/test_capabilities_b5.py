"""Owner policy, discovery, stale tickets and fixed HTTPS variable destinations."""
from pathlib import Path
import json
import os
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from miao import capabilities, variable_tools
from miao.server import build_app
from miao.scene_model import parameters
from test_coding import BINARY,reply

ART = capabilities.ART
OPEN = (capabilities.ACTIVATE, {"id":ART})
DRAW = (capabilities.DRAW, {"prompt":"橘色天空"})
MCP = ("mcp__lab__lookup",{"code":"A17"})


class Registry(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work=work
        repo=work/"repo"
        repo.mkdir()
        skill=work/"skills"/"unit"
        (skill/"scripts").mkdir(parents=True)
        (skill/"scripts"/"check.py").write_text("print('fixture')", encoding="utf8")
        (skill/"SKILL.md").write_text("---\nname: unit\ndescription: Review widget\n---\nUse widgets.",encoding="utf8")
        self.enterContext(patch.dict(os.environ,MIAO_VARIABLE_DB=str(work/"vault.db")))
        app=build_app(repo,work/"flow.db",BINARY,"http://127.0.0.1","strata","a"*32,"b"*32,
                      mcp=Path(__file__).resolve().parents[1]/"mcp.example.json",
                      skills=work/"skills",context_tokens=0)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.engine=app.state.engine
        self.model=self.engine.gateway.generate=AsyncMock()
        self.api=await self.enterAsyncContext(httpx.AsyncClient(base_url="http://local/v1/",
                            transport=httpx.ASGITransport(app=app),headers={"Authorization":"Bearer "+"b"*32}))

    async def change(self,action,ident):
        resp=await self.api.post("capabilities",json={"action":action,"id":ident})
        self.assertEqual(resp.status_code,200)
        item, = [i for i in resp.json()["items"] if i["id"]==ident]
        self.assertEqual(item["enabled"],action=="enable")

    async def submit(self,*responses,mid="m1",text="make one",**kwargs):
        self.model.side_effect=[*responses,reply()]
        res=await self.api.post("sessions/session/messages",json={"message_id":mid,"text":text,**kwargs})
        res.raise_for_status()
        return res.json()

    async def vote(self,run):
        op=run["pending"]
        result=await self.api.post(f"runs/{run['id']}/approvals/{op['id']}",
                                  json={"allow":True,"fingerprint":op["fingerprint"]})
        result.raise_for_status()
        return result.json()

    async def test_on_demand_does_not_grant_permission(self):
        await self.change("enable", ART)
        run=await self.submit(reply(OPEN),reply(DRAW))
        self.assertEqual(run["state"],"waiting")
        before,after=[{x["name"] for x in call.kwargs["tools"]} for call in self.model.await_args_list]
        self.assertNotIn(capabilities.DRAW,before)
        self.assertIn(capabilities.DRAW,after)
        self.assertEqual(run["pending"]["body"]["name"],capabilities.DRAW)
        with patch.object(self.engine.capabilities,"draw",new_callable=AsyncMock) as draw:
            await self.change("disable",ART)
            await self.change("enable",ART)
            final=await self.vote(run)
            self.assertEqual(final["state"],"completed")
            draw.assert_not_awaited()
        self.assertEqual(self.engine.store.records(run["id"],"dispatched"),[])

    async def test_mcp_enable_then_use_and_scope(self):
        key="mcp:"+MCP[0]
        await self.change("enable",key)
        run=await self.submit(reply(("activate_capability",{"id":key})),reply(MCP))
        self.assertEqual(run["pending"]["body"]["binding"]["capability"]["id"],key)
        final=await self.vote(run)
        self.assertIn("RACK-283",json.dumps(self.engine.store.events(final["id"])))
        run=await self.submit(reply(MCP),mid="m2")
        self.assertFalse(self.engine.store.records(run["id"],"dispatched"))

    async def test_skill_script_disabled_and_pending_approval_invalidated(self):
        grant="skill:installed:unit"
        run=await self.submit(reply(("bg_start",{"profile":"skill_unit"})))
        self.assertEqual(run["state"],"waiting")
        await self.change("disable",grant)
        self.assertNotIn("skill_unit", (await self.api.get("tools")).text)
        await self.change("enable",grant)
        await self.vote(run)
        self.assertFalse(self.engine.store.records(run["id"],"dispatched"))

    async def test_issued_catalog_does_not_accept_new_grant_mid_turn(self):
        await self.change("enable","skill:source-review")
        async def answer(*args,**kwargs):
            await self.change("enable",ART)
            self.model.side_effect=[reply()]
            return reply(OPEN)
        self.model.side_effect=answer
        result=await self.api.post("sessions/s/messages",json={"message_id":"m","text":"hello"})
        self.assertFalse(self.engine.store.records(result.json()["id"],"capability_activated"))

    async def test_builtin_can_supply_instructions_without_installing_anything(self):
        key="skill:source-review"
        await self.change("enable",key)
        run=await self.submit(reply(("activate_capability",{"id":key})))
        self.assertIn("网页",json.dumps(self.engine.store.events(run["id"]),ensure_ascii=False))
        self.assertEqual(run["state"],"completed")
        self.assertEqual((await self.api.post("capabilities",json={"action":"enable","id":"arbitrary"})).status_code,400)

    async def test_bound_variable_cannot_redirect_or_resurrect_old_site(self):
        v=self.engine.variables
        with patch("miao.variables.protected", side_effect=lambda b,save:b), patch("miao.variables.os.name","nt"):
            clean, save=v.prepare("s","TOKEN=synthetic-pass",[{"index":0,"scope":"project","name":"DOCS"}])
            with v.db:
                save(True)
        clean=clean.split("=",1)[1]
        run={"session":"s","original":clean}
        (self.work/"variable-services.json").write_text(json.dumps({"DOCS":"https://legacy.example.org/v1"}))
        body={"action":"bind","name":"DOCS","origin":"https://docs.example.org/v1"}
        for url in ("http://example.org","https://user@example.org","https://example.org/v1?leak=value"):
            result=await self.api.post("capabilities",json=body|{"origin":url})
            self.assertEqual(result.status_code,400)
        self.assertEqual((await self.api.post("capabilities",json=body)).status_code,200)
        bound=variable_tools.offered(v,run)[clean]
        self.assertEqual(bound["origin"],body["origin"])
        self.assertEqual((await self.api.post("capabilities",json=body)).status_code,409)
        await self.api.post("capabilities",json={"action":"unbind","name":"DOCS"})
        self.assertEqual(variable_tools.offered(v,run),{})
        await self.api.post("capabilities",json=body)
        self.assertNotEqual(variable_tools.offered(v,run)[clean],bound)

    def test_bounded_scene(self):
        valid=dict(palette="alpine",sun_x=.4,sun_y=.3,sun_radius=.1,layers=4,stars=2,trees=1)
        self.assertEqual(parameters(json.dumps(valid),3),valid|{"seed":3})
        for bad in [dict(stars=2.5),dict(trees=500),dict(layers=True),dict(sun_y=float("nan"))]:
            with self.assertRaises(ValueError):
                parameters(json.dumps(valid|bad),1)
