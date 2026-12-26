"""Declarative front-end page lifecycle. No WebView, dynamic import or network."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from miao import plugin_pages as pages
from miao import plugin_sdk


class PageTests(unittest.TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(TemporaryDirectory())) / "pages.json"
        self.page = pages.EXAMPLE

    def call(self, action, **payload):
        return pages.manage(self.file, {"action":action, **payload})

    def test_plugin_manifest_and_sidebar(self):
        package = dict(schema=plugin_sdk.FORMAT, name="sample", version="1.0.0",
                       tools=[dict(name="check",description="User request",inputSchema=plugin_sdk.SCHEMA)],
                       pages=[self.page, self.page | {"id":"second","title":"Checklist"}])
        plugin_sdk.validate(package)
        value = json.dumps(package)
        self.assertEqual(len(self.call("preview", json=value)["preview"]),2)
        self.assertFalse(self.file.exists())
        r = self.call("save", json=value)
        self.assertEqual([p["id"] for p in r["pages"]],["review-brief","second"])
        self.assertTrue(self.call("list")["pages"][0]["enabled"])
        self.assertEqual(self.call("get", name="review-brief")["page"],self.page)
        self.call("toggle",name="second",enabled=False)
        with self.assertRaises(ValueError):
            self.call("get",name="second")
        self.assertEqual(len(self.call("delete",name="second")["pages"]),1)
        with self.assertRaises(ValueError):
            self.call("save", json=value)
        self.assertEqual(len(self.call("save",json=value,replace=True)["pages"]),2)

    def test_untrusted_manifest_never_runs_or_persists(self):
        for change in ({"script":"do-not-run"}, {"id":"../path"}, {"blocks":[]},
                       {"blocks":[{"type":"template","label":"field","text":"{{missing}}"}]},
                       {"blocks":[{"type":"iframe","src":"https://example.invalid/"}]},
                       {"blocks":[{"type":"table","columns":["A"],"rows":[[]]}]}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.call("save",json=json.dumps(self.page|change))
        self.assertFalse(self.file.exists())

    def test_table_and_metrics(self):
        summary=self.page|{"blocks":[{"type":"table","columns":["A","B"],"rows":[["ok","ok"]]},
                                     {"type":"metrics","items":[{"label":"Examples","value":"3"}]}]}
        self.assertEqual(pages.pages(summary),[summary])
