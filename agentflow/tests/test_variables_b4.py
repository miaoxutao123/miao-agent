"""No user state. Sentinels are checked at the request, model, storage and dispatch boundaries."""
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from miao import variables, variable_tools
from miao.server import build_app
from miao.store import Conflict, Store


def canary():
    return "as_sk_" + secrets.token_hex(16)


class Vault(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.base/"secure.sqlite"
        self.stores = []
        self.key = canary()
        self.addCleanup(lambda: [s.db.close() for s in self.stores])

    def project(self, name):
        root = self.base / name
        root.mkdir(exist_ok=True)
        store = Store(self.base/(name+".db"), root, "strata")
        self.stores.append(store)
        return store,variables.Variables(store,root,self.path)

    def test_common_tokens_and_deduplication(self):
        for prefix in ("sk-proj-","sk-ant-","github_pat_","as_sk_","ghp_","sk-","AIza","sk_live_"):
            token = prefix + secrets.token_hex(20)
            self.assertNotIn(token, variables.scrub("请保存 "+token))
        for prefix in ("apikey：", "TOKEN=", "Bearer ", 'password = "',"密钥是"):
            token = secrets.token_hex(16)
            self.assertNotIn(token, variables.scrub(prefix+token+'"'))
        self.assertEqual(len(variables.detect(f"{self.key} and {self.key}")),1)
        for ok in ("{{secret:project:ANYSEARCH_API_KEY}}", "API_KEY=${NAME}", "token budget exceeded"):
            self.assertFalse(variables.detect(ok))

    def test_labelled_values_with_punctuation_are_not_partially_stored(self):
        for value in ("alpha12#beta34", "abc12!&def?#", "abc###longkey", "$cost?=five", "hello_world+&"):
            for quote in ("", "'", '"', "`"):
                text = f"password={quote}{value}{quote}。结束"
                self.assertEqual([h.value for h in variables.detect(text)], [value])
                self.assertEqual(variables.scrub(text), f"password={quote}[已隐藏]{quote}。结束")

    def test_reference_or_known_key_ending_in_punctuation(self):
        self.assertFalse(variables.detect("API_KEY={{secret:project:ANYSEARCH_API_KEY}}, next"))
        hit, = variables.detect("API_KEY="+self.key+", next")
        self.assertEqual(hit.value,self.key)
        self.assertEqual(variables.scrub("API_KEY="+self.key+". end"),"API_KEY=[已隐藏]. end")

    def test_bound_value_cannot_change_between_approval_and_resolution(self):
        store,v = self.project("rotate")
        choice = [dict(index=0, scope="temporary", name="KEY",replace=True)]
        ref,save = v.prepare("s",self.key,choice)
        save(True)
        rev = v.lookup("s",ref)
        _,replace = v.prepare("s",canary(),choice)
        replace(True)
        self.assertIsNone(v.lookup("s",ref,reveal=True,revision=rev))

    @unittest.skipUnless(os.name=="nt","DPAPI")
    def test_agent_visibility_project_isolation_encryption_restart_and_forget(self):
        store, v = self.project("first")
        choices = [dict(index=0,scope="project",name="EXAMPLE"),dict(index=1,scope="agent",name="SHARED")]
        other = canary()
        text, fn = v.prepare("s", self.key+" "+other, choices)
        store.create("s","m",text,"role:main",save_secrets=fn)
        self.assertNotIn(self.key,text)
        self.assertNotIn(self.key.encode(),self.path.read_bytes())
        self.assertNotIn(self.key.encode(),(self.base/"first.db").read_bytes())
        _,v2 = self.project("second")
        self.assertEqual([i["name"] for i in v2.items("s")],["SHARED"])
        self.assertEqual(v2.lookup("s","{{secret:agent:SHARED}}",reveal=True),other)
        self.assertIsNone(v2.lookup("s","{{secret:project:EXAMPLE}}"))
        store.db.close()
        _,v3 = self.project("first")
        self.assertEqual(v3.lookup("s","{{secret:project:EXAMPLE}}",reveal=True),self.key)
        self.assertEqual(v3.forget("agent","SHARED","s"),1)
        self.assertFalse(v2.items("s"))

    def test_memory_only_session_expiry(self):
        store,v = self.project("temp")
        cleaned, fn = v.prepare("s",self.key,[dict(index=0,name="ONE",scope="temporary")])
        store.create("s","m",cleaned,"role:main",save_secrets=fn)
        self.assertEqual(v.lookup("s", cleaned, reveal=True),self.key)
        self.assertFalse(v.items("other"))
        store.db.close()
        _, again = self.project("temp")
        self.assertFalse(again.items("s"))

    def test_followup_only_in_the_same_chat_and_named_route(self):
        store,v = self.project("continue")
        choices=[dict(index=0,name="ANYSEARCH_API_KEY",scope="temporary")]
        ref,save=v.prepare("source",self.key,choices)
        rid,_=store.create("source","m",ref,"role:main",save_secrets=save)
        with store.db:
            store.state(rid,"completed")
        turn = {"session":"source","original":"继续使用刚才的搜索变量"}
        self.assertEqual(list(variable_tools.offered(v,turn)), [ref])
        self.assertEqual(variable_tools.offered(v,turn|{"session":"another"}),{})
        v.forget("temporary","ANYSEARCH_API_KEY","source")
        self.assertEqual(variable_tools.offered(v,turn),{})

    def test_atomic_overwrite_and_idempotent_replay(self):
        store,v = self.project("atomic")
        choice = dict(scope="temporary",index=0,name="KEY")
        def create(mid,text,choices):
            clean,fn = v.prepare("s",text,choices)
            return store.create("s",mid,clean,"role:main",save_secrets=fn)
        rid, _ = create("m1",self.key,[choice])
        self.assertEqual(create("m1",self.key,[choice]),(rid,False))
        with self.assertRaises(Conflict):
            create("m1",canary(),[choice|dict(replace=True)])
        with store.db:
            store.state(rid,"completed")
        with self.assertRaises(Conflict):
            create("m2",canary()+" "+canary(),[choice|dict(name="ADD"),choice|dict(index=1)])
        self.assertEqual(len(store.history("s",10,0)),1)
        self.assertEqual([i["name"] for i in v.items("s")],["KEY"])
        new = canary()
        create("m3",new,[choice | dict(replace=True)])
        self.assertEqual(v.lookup("s","{{secret:temporary:KEY}}",reveal=True),new)


class VariableAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,MIAO_VARIABLE_DB=str(folder/"vault.db")))
        root = folder/"repo"
        root.mkdir()
        app = build_app(root,folder/"flow.db",folder/"runner","http://127.0.0.1","strata","a"*32,"b"*32,context_tokens=0)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
            base_url="http://local/v1/",headers={"Authorization":"Bearer "+"b"*32}))
        self.engine = app.state.engine
        self.engine.gateway.generate = AsyncMock(return_value=({"role":"assistant","content":"ok"},"qwen4",{}))
        self.key = canary()
        self.payload = dict(text="Use ANYSEARCH_API_KEY="+self.key, message_id="one")
        self.choice = dict(index=0, name="ANYSEARCH_API_KEY",scope="temporary")

    async def test_no_decision_no_write_and_explicit_direct_only(self):
        check = await self.client.post("variables/inspect",json={"text":self.payload["text"]})
        self.assertEqual(check.json()["matches"][0]["name"],self.choice["name"])
        self.assertNotIn(self.key,check.text)
        direct = self.payload | {"secret_choices":[dict(index=0,scope="direct")]}
        for data in (self.payload,direct):
            r = await self.client.post("sessions/s/messages",json=data)
            self.assertEqual(r.status_code,409)
            self.assertNotIn(self.key,r.text)
        self.assertFalse(self.engine.store.history("s",10,0))
        self.engine.gateway.generate.assert_not_awaited()
        r=await self.client.post("sessions/s/messages",json=direct|dict(direct_confirmed=True))
        self.assertEqual(r.status_code,200)
        self.assertIn(self.key,r.json()["text"])
        self.assertEqual((await self.client.get("variables?session=s")).json()["items"],[])

    async def test_mixed_choices_and_missing_decision(self):
        other = canary()
        data = self.payload | dict(text=f"{self.key} {other} {self.key}",secret_choices=[
            self.choice,dict(index=1,scope="direct")],direct_confirmed=True)
        r = await self.client.post("sessions/s/messages",json=data)
        self.assertNotIn(self.key,r.text)
        self.assertIn(other,r.json()["text"])
        self.assertEqual(r.json()["text"].count("{{secret:"),2)
        self.assertNotIn(self.key,str(self.engine.gateway.generate.await_args_list))
        for endpoint in ("variables?session=s","sessions/s/export","sessions/s/runs"):
            self.assertNotIn(self.key,(await self.client.get(endpoint)).text)

    async def request_search(self):
        ref = "{{secret:temporary:ANYSEARCH_API_KEY}}"
        self.engine.gateway.generate.side_effect = [
            ({"role":"assistant","content":"","tool_calls":[{"id":"one","name":variable_tools.NAME,
              "arguments":{"ref":ref,"query":"docs"}}]}, "qwen4",{}),
            ({"role":"assistant","content":"ok"},"qwen4",{})]
        r = await self.client.post("sessions/s/messages",json=self.payload|dict(secret_choices=[self.choice]))
        self.assertEqual(r.status_code,200)
        self.assertNotIn(self.key,r.text)
        data = r.json()
        self.assertEqual(data["state"],"waiting",data.get("failure"))
        op = data["pending"]
        self.assertEqual(op["body"]["binding"]["origin"],"https://api.anysearch.com/mcp")
        return "runs/"+data["id"]+"/approvals/"+op["id"],dict(fingerprint=op["fingerprint"],allow=True)

    async def test_only_host_resolves_and_blocks_echo(self):
        with patch("miao.anysearch.call_search",new=AsyncMock(return_value={"status":"ok","result":self.key})) as call:
            url,vote = await self.request_search()
            call.assert_not_awaited()
            r = await self.client.post(url,json=vote)
            call.assert_awaited_once_with(self.key,"docs",3)
        events = await self.client.get("runs/"+r.json()["id"]+"/events")
        self.assertIn("credential_in_response",events.text)
        self.assertNotIn(self.key,events.text+r.text+str(self.engine.gateway.generate.await_args_list))

    async def test_escaped_echo_is_not_a_result(self):
        self.key = r"echo\test-fixture"
        self.payload["text"]="ANYSEARCH_API_KEY="+self.key
        with patch("miao.anysearch.call_search",new=AsyncMock(return_value={"status":"ok","result":[self.key]})):
            url,vote = await self.request_search()
            r = await self.client.post(url,json=vote)
        events = await self.client.get("runs/"+r.json()["id"]+"/events")
        self.assertIn("credential_in_response",events.text)

    async def test_forget_cancels_unspent_approval(self):
        with patch("miao.anysearch.call_search",new=AsyncMock()) as call:
            url,vote = await self.request_search()
            r=await self.client.post("variables/forget",json=self.choice|dict(session="s"))
            self.assertEqual(r.json(),{"deleted":1})
            await self.client.post(url,json=vote)
            call.assert_not_awaited()
