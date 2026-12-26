"""Exercise real MCP framing with synthetic HTTP responses only."""
import json
import os
import unittest
from unittest.mock import patch

import httpx

from miao import anysearch
from miao.extensions import Extensions
from miao.research import PROFILE, Plan, compare, page, research


KEY = "synthetic-direct-credential"
URLS = ("https://docs.python.org/3/library/pathlib.html", "https://realpython.com/python-pathlib/")
HOSTS = ("docs.python.org", "realpython.com")
PLAN = Plan(("Python pathlib",), HOSTS, 4, URLS, "Path.cwd")


class ResearchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, ANYSEARCH_API_KEY="other-credential"))
        self.methods, self.calls = [], []
        self.public = False
        self.search_reply = "See [Python](" + URLS[0] + ") or " + URLS[1] + "\nhttps://evil.org/do-more"
        self.page_reply = None
        self.fail_call = False
        self.advertised = {"search": ("query", "max_results"), "batch_search": ("queries",), "extract": ("url",)}
        original = httpx.AsyncClient

        def client(**options):
            self.assertFalse(options["follow_redirects"])
            self.assertFalse(options["trust_env"])
            return original(transport=httpx.MockTransport(self.respond), **options)
        self.enterContext(patch("httpx.AsyncClient", client))

    def respond(self, request):
        self.assertEqual(str(request.url), anysearch.URL)
        self.assertEqual(request.headers.get("Authorization"), None if self.public else "Bearer " + KEY)
        self.assertNotIn(KEY.encode(), request.content)
        data = json.loads(request.content)
        method = data["method"]
        self.methods.append(method)
        if method == "initialize":
            result = {"serverInfo": {"name": "mock", "version": "1.0"},
                      "protocolVersion": data["params"]["protocolVersion"], "capabilities": {"tools": {}}}
        elif method == "notifications/initialized":
            return httpx.Response(202)
        elif method == "tools/list":
            result = {"tools": [{"name": name, "inputSchema": {"type": "object", "required": [props[0]],
                                "properties": {k: {} for k in props}}} for name, props in self.advertised.items()]}
        elif method == "tools/call":
            name, args = data["params"]["name"], data["params"]["arguments"]
            self.calls.append((name, args))
            if self.fail_call:
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": data["id"],
                                               "error": {"code": -32000, "message": KEY}})
            if name == "extract":
                url = args["url"]
                result = {"content": [], "structuredContent": self.page_reply or
                          {"url": url, "title": "sample", "content": "Path.cwd test " + url}}
            else:
                result = {"content": [{"type": "text", "text": self.search_reply}]}
        else:
            self.fail("unexpected method")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": result})

    async def test_preview_denials_and_legacy_boundary(self):
        r = await research(PLAN)
        self.assertEqual((r["status"], r["spent"]), ("preview", 0))
        with self.assertRaises(ValueError):
            await research(PLAN, approve_extract=True)
        with self.assertRaises(ValueError):
            await research(PLAN, approve_search=True, approve_extract="yes", key=KEY)
        with self.assertRaises(ValueError):
            await Extensions(mcp=PROFILE).reload()
        self.assertEqual(self.methods, [])

    async def test_budget_and_scope_checked_before_connecting(self):
        for plan in (Plan(("a", "b", "c"), HOSTS, 10), Plan(("public",), HOSTS, 3, URLS),
                     Plan(("public",), HOSTS, 11), Plan((KEY,), HOSTS, 4), Plan(("as_sk_demo",), HOSTS, 4),
                     Plan(("a@b.com",), HOSTS, 4), Plan((r"C:\users\private",), HOSTS, 4),
                     Plan(("a",), ("127.0.0.1",), 4), Plan(("a",), ("file.internal",), 4),
                     Plan(("a",), ("localhost",), 4)):
            with self.assertRaises(ValueError):
                await research(plan, approve_search=True, key=KEY)
        for url in ("http://docs.python.org/", "https://docs.python.org.evil.org/", "https://docs.python.org:443/",
                    "https://docs.python.org/a?key=x", "https://docs.python.org/a#part",
                    "https://docs.python.org/../x", "https://evil.org@docs.python.org/"):
            with self.assertRaises(ValueError):
                await research(Plan(("a",), HOSTS, 4, (url,)), approve_search=True, approve_extract=True, key=KEY)
        self.assertEqual(self.methods, [])

    async def test_anonymous_search_only_ignores_remote_instructions(self):
        self.public = True
        r = await research(PLAN, approve_search=True, public=True)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["spent"], 2)
        self.assertEqual(r["links"], list(URLS))
        self.assertEqual(self.calls, [("batch_search", {"queries": [
            {"query": "site:" + d + " Python pathlib", "max_results": 3} for d in HOSTS]})])
        self.assertEqual(r["calls"][1]["status"], "withheld")
        self.assertEqual(r["comparison"]["status"], "insufficient_evidence")

    async def test_comparison_requires_distinct_text_and_sites(self):
        r = await research(PLAN, approve_search=True, approve_extract=True, key=KEY)
        self.assertEqual((r["status"], r["spent"]), ("ok", 4))
        self.assertEqual(self.calls[1:], [("extract", {"url": url}) for url in URLS])
        self.assertEqual(r["comparison"]["sources"], list(URLS))
        self.assertEqual(r["comparison"]["status"], "multiple_text_matches")
        self.assertNotIn(KEY, json.dumps(r))
        first, second = r["pages"]
        for duplicate in (second | {"host": "www.python.org"}, second | {"sha256": first["sha256"]},
                          page({"url": URLS[1], "content": "unrelated"}, URLS[1], PLAN)):
            self.assertEqual(compare([first, duplicate], PLAN.check)["status"], "insufficient_evidence")

    async def test_discovery_drift_prevents_spending(self):
        self.advertised.pop("extract")
        r = await research(PLAN, approve_search=True, approve_extract=True, key=KEY)
        self.assertEqual((r["status"], r["spent"], self.calls), ("stopped", 0, []))

    async def test_no_replay_or_sensitive_errors(self):
        self.fail_call = True
        r = await research(PLAN, approve_search=True, approve_extract=True, key=KEY)
        self.assertEqual((r["status"], r["spent"], len(self.calls)), ("stopped", 2, 1))
        self.assertNotIn(KEY, json.dumps(r))
        self.assertEqual(r["calls"][0]["status"], "unknown")

    async def test_timeout_debits_one_query_without_retry(self):
        plan = Plan(("python docs",), HOSTS[:1], 1)
        with patch("mcp.ClientSession.call_tool", side_effect=TimeoutError) as call:
            r = await research(plan, approve_search=True, key=KEY)
            call.assert_awaited_once_with("search", arguments={"query": "site:docs.python.org python docs",
                                                               "max_results": 3})
        self.assertEqual((r["status"], r["spent"]), ("stopped", 1))
        self.assertEqual(r["calls"][0]["status"], "unknown")

    async def test_reject_redirect_and_credential_echo(self):
        for reply in ({"url": URLS[1], "content": "wrong page"}, {"url": URLS[0], "content": KEY}):
            self.page_reply = reply
            r = await research(PLAN, approve_search=True, approve_extract=True, key=KEY)
            self.assertEqual((r["status"], r["spent"], r["pages"]), ("stopped", 3, []))
            self.assertNotIn(KEY, json.dumps(r))

    async def test_one_time_search_uses_supplied_credential_only(self):
        for key, query, limit in ((None, "demo", 1), ("", "demo", 2), (KEY, KEY, 2),
                                  (KEY, "demo", 11), (KEY, "demo", True)):
            with self.assertRaises(ValueError):
                await anysearch.call_search(key, query, limit)
        self.assertFalse(self.methods)
        result = await anysearch.call_search(KEY, "python docs", 2)
        self.assertEqual(self.calls, [("search", {"query": "python docs", "max_results": 2})])
        self.assertEqual(result, {"status": "ok", "result": [self.search_reply]})
        self.assertEqual(os.environ["ANYSEARCH_API_KEY"], "other-credential")
        self.search_reply = KEY
        result = await anysearch.call_search(KEY, "python docs", 2)
        self.assertEqual(result, {"status": "failed", "error": "search_failed"})
