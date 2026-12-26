"""SDK authoring and actual stdio round trips with the existing owner approval engine."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from miao import plugin_sdk as sdk

CLI = Path(__file__).resolve().parents[2] / "scripts/plugin_sdk.py"


class PluginSDK(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.plugin = self.base / "示例 plugin"
        sdk.scaffold(self.plugin, CLI)
        self.manifest, _, self.pin = sdk.read_bundle(self.plugin)
        self.entry = self.plugin / "plugin.py"
        self.config = self.plugin / "mcp.json"

    def test_static_checks_never_execute_or_approve_changes(self):
        marker = self.plugin / "started"
        self.entry.write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf8")
        self.assertNotEqual(sdk.read_bundle(self.plugin)[2], self.pin)
        with self.assertRaises(ValueError):
            asyncio.run(sdk.serve(self.plugin, self.pin))
        self.assertFalse(marker.exists())
        original = self.config.read_bytes()
        with self.assertRaises(FileExistsError):
            sdk.write_config(self.plugin, CLI, ["uppercase"])
        self.assertEqual(self.config.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            sdk.scaffold(self.plugin, CLI)

    def test_manifest_and_scope(self):
        manifest = self.manifest
        tool = manifest["tools"][0]
        for patch in [
            dict(schema="other"), dict(name="alias/invalid"), dict(name="a"*60), dict(tools=[]),
            dict(version="latest"), dict(command="custom"), dict(tools=[tool,tool]),
            dict(tools=[tool | {"description":" "}]),
            dict(tools=[tool | {"inputSchema":sdk.SCHEMA | {"additionalProperties":True}}]),
            dict(tools=[tool | {"inputSchema":sdk.SCHEMA | {"required":["other"]}}]),
            dict(tools=[tool | {"inputSchema":sdk.SCHEMA | {"properties":{"text":{"$ref":"https://invalid/"}}}}]),
        ]:
            with self.assertRaises(ValueError):
                sdk.validate(manifest | patch)
        for allow in ([], ["unknown"], ["stats","stats"]):
            with self.assertRaises(ValueError):
                sdk.configuration(self.plugin, CLI, allow)
        sdk.write_config(self.plugin, CLI, ["uppercase"], replace=True)
        server = json.loads(self.config.read_bytes())["servers"]["words"]
        self.assertEqual(server["command"], "{python}")
        self.assertEqual(server["args"][-1], self.pin)
        self.assertEqual(server["tools"], ["uppercase"])

    def test_input_contract_changes_and_review(self):
        old = self.manifest
        with self.assertRaises(ValueError):
            sdk.compare_inputs(old, old | {"name":"other"})
        tool, other = old["tools"]
        self.assertEqual(sdk.compare_inputs(old, old | {"tools":[tool]})["removed_tools"], ["uppercase"])
        def compare(**changes):
            updated = tool | {"inputSchema":tool["inputSchema"] | changes}
            return sdk.compare_inputs(old, old | {"tools":[updated,other]})

        props = tool["inputSchema"]["properties"] | {"trim":{"type":"boolean"}}
        self.assertEqual(compare(properties=props)["inputs"], "compatible")
        self.assertEqual(compare(properties=props, required=["trim","text"])["inputs"], "breaking")
        self.assertEqual(compare(properties={}, required=[])["inputs"], "breaking")
        self.assertEqual(compare(properties={"text":{"type":"integer"}})["inputs"], "review")
        self.assertEqual(compare(minProperties=1)["inputs"], "review")
        def constrained(value):
            schema = tool["inputSchema"] | {"properties":{"text":{"const":value}}}
            return old | {"tools":[tool | {"inputSchema":schema}]}
        self.assertEqual(sdk.compare_inputs(constrained(True), constrained(1))["inputs"], "review")

    def test_handler_contracts_and_safe_errors(self):
        p = sdk.Plugin()
        with self.assertRaises(ValueError):
            p.check(self.manifest)

        @p.tool("uppercase")
        async def upper(text):
            return {"text":text.upper()}

        @p.tool("stats")
        def stats(text):
            raise RuntimeError("private host diagnostic")

        p.check(self.manifest)
        self.assertEqual(asyncio.run(p.invoke("uppercase", {"text":"ok"})), {"text":"OK"})
        with self.assertRaisesRegex(RuntimeError, "^plugin handler failed$"):
            asyncio.run(p.invoke("stats", {"text":"x"}))
        with self.assertRaises(ValueError):
            p.tool("stats")(upper)
        p.handlers["stats"] = lambda other: {}
        with self.assertRaises(TypeError):
            p.check(self.manifest)

    def test_rehearsal_detects_real_constraint_regressions_and_invalid_baselines(self):
        old = self.manifest
        changed = json.loads((self.plugin / "plugin.json").read_bytes())
        changed["tools"].pop()
        changed["tools"][0]["inputSchema"]["properties"]["text"]["maxLength"] = 2
        cases = [dict(tool="stats", arguments={"text":"ok"}),
                 dict(tool="stats", arguments={"text":"private input"}),
                 dict(tool="uppercase", arguments={"text":"private input"})]
        result = sdk.rehearse(old, changed, cases)
        self.assertFalse(result["passed"])
        self.assertNotIn("private input", str(result))
        self.assertEqual(result["rejected"], [
            dict(example=2, tool="stats", rule="maxLength"),
            dict(example=3, tool="uppercase", rule="removed_tool")])
        self.assertEqual(sdk.rehearse(old, old, cases[:1])["untested_tools"], ["uppercase"])
        for invalid in ([], {}, [dict(tool="stats",arguments={"text":1})], [dict(tool="unknown",arguments={})]):
            with self.assertRaises(ValueError):
                sdk.rehearse(old, changed, invalid)

    def test_rehearsal_cli_is_static_and_fails_ci_on_incompatible_input(self):
        marker = self.plugin / "started"
        self.entry.write_text(f"open({str(marker)!r}, 'w').close()\n",encoding="utf8")
        manifest = self.plugin / "plugin.json"
        saved = self.base / "previous.json"
        saved.write_bytes(manifest.read_bytes())
        def check(code):
            run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", CLI, "rehearse", self.plugin,
                                  "--against", saved, "--cases", self.plugin / "examples.json"],
                                 cwd=self.base, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, code, run.stderr.decode("utf8","replace"))
            self.assertFalse(marker.exists())
            return json.loads(run.stdout)
        self.assertTrue(check(0)["passed"])
        self.manifest["tools"][0]["inputSchema"]["properties"]["text"]["maxLength"] = 3
        manifest.write_text(json.dumps(self.manifest), encoding="utf8")
        result = check(1)
        self.assertEqual(result["comparison"]["inputs"], "review")
        self.assertEqual(result["rejected"], [dict(example=1, tool="stats", rule="maxLength")])
        self.assertEqual(result["tool_calls"], 0)

    def test_offline_knowledge_candidates_and_selection(self):
        asset = "media_" + "a"*64
        items = [dict(id="sample",text="approved text",metadata={"language":"en"}),
                 dict(id="second",asset_id=asset), dict(id="private",text="unselected text")]
        plan = sdk.knowledge(items)
        self.assertEqual(sdk.validate_knowledge(plan),plan)
        result = sdk.select_knowledge(plan,sha256=plan["sha256"],ids=["second","sample"],assets=[asset])
        self.assertEqual(result["action"],"upsert")
        self.assertEqual(result["items"][0]["asset_id"],asset)
        self.assertEqual(result["items"][1]["text"],"approved text")
        self.assertNotIn("unselected text",str(result))
        self.assertNotIn("model",result)
        self.assertNotIn("allow_cloud",result)
        for ids, allowed in [([],[]),(["missing"],[]),(["sample","sample"],[]),(["second"],[]),
                             (["sample"],[asset]),(["second"],[asset,asset])]:
            with self.assertRaises(ValueError):
                sdk.select_knowledge(plan,sha256=plan["sha256"],ids=ids,assets=allowed)
        newer = sdk.knowledge([dict(id="sample",text="changed")])
        with self.assertRaises(ValueError):
            sdk.select_knowledge(newer,sha256=plan["sha256"],ids=["sample"])
        with self.assertRaises(ValueError):
            sdk.validate_knowledge(plan | {"items":newer["items"]})

    def test_candidates_have_no_path_url_or_permission_fields(self):
        valid = dict(id="sample",text="approved")
        for bad in [dict(path="../local"), dict(text="token=FAKE-DEMO-KEY"), dict(image_url="https://outside"),
                    dict(allow_cloud=True), dict(owner="anything"), dict(model="other"),
                    dict(asset_id="media_other"), dict(text=""), dict(metadata={"token":"FICTIONAL-TEST"})]:
            with self.assertRaises(ValueError):
                sdk.knowledge([valid | bad])
        for items in [[],[valid]*2,[dict(id="a",text="山"*6000)]]:
            with self.assertRaises(ValueError):
                sdk.knowledge(items)

    def test_knowledge_cli_no_owner_or_plugin_required(self):
        def invoke(*args, raw=None, expected=0):
            run=subprocess.run([sys.executable,"-I","-B","-X","utf8",CLI,*args],cwd=self.base,
                               input=raw,capture_output=True,timeout=30)
            self.assertEqual(run.returncode,expected,run.stderr.decode("utf8","replace"))
            return run.stdout
        raw = invoke("knowledge-demo")
        plan = json.loads(invoke("knowledge-check",raw=raw))
        selected = json.loads(invoke("knowledge-select","--sha256",plan["sha256"],"--pick","guide",raw=raw))
        self.assertEqual(len(selected["items"]),1)
        self.assertNotIn("asset_id",str(selected))
        invoke("knowledge-select","--sha256",plan["sha256"],"--pick","panel",raw=raw,expected=2)

    def test_cli_selftest_exercises_owner_boundary(self):
        output = self.base / "receipt.json"
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", CLI,
                                 "selftest", "--output", output], cwd=self.base, capture_output=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf8","replace"))
        report = json.loads(output.read_bytes())
        self.assertEqual(report, json.loads(result.stdout))
        self.assertEqual(report["published"], ["mcp__words__stats"])
        self.assertTrue(report["knowledge"]["unapproved_media_rejected"])
        self.assertTrue(report["knowledge"]["stale_digest_rejected"])
        self.assertEqual(report["knowledge"]["indexed"],0)
        self.assertEqual((report["model_calls"], report["tool_calls"]), (0, 1))
        self.assertEqual(report["result"], {"characters":5, "lines":2})
        upgrade = report["upgrade"]
        self.assertTrue(upgrade["stale_config_rejected"] and upgrade["handshake"])
        self.assertEqual(upgrade["comparison"]["inputs"], "compatible")
        self.assertEqual(upgrade["published"], report["published"])
        self.assertNotEqual(upgrade["bundle_sha256"], report["bundle_sha256"])
        self.assertEqual(upgrade["tool_calls"], 0)
        self.assertTrue(report["rehearsal"]["compatible"]["passed"])
        self.assertFalse(report["rehearsal"]["negative_control"]["passed"])
        self.assertNotIn(str(self.base), str(report))
        for key in ("passed","handshake","invalid_arguments_rejected","wrong_fingerprint_rejected",
                    "denied_without_dispatch","stale_approval_rejected"):
            self.assertTrue(report[key])
