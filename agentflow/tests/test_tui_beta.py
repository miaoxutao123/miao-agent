import unittest

from miao.tui_views import approval_text, receipt_text, timeline
from miao.tui_workspace import review_text


class BetaViews(unittest.TestCase):
    def test_source_evidence_before_review_and_fallback(self):
        events = [
            {"kind":"source_selection","body":{"version":"a"*64, "names":["quote"], "sites":[2],
             "locations":[dict(path="pricing.py",name="quote",line=5,end=8)],
             "dependencies":[dict(path="cart.py",name="total",kind="caller",line=1,end=8,call_line=4),
                             dict(path="math.py",name="round_fee",kind="callee",line=2,end=3,call_line=7,via=2)]}},
            {"kind":"source_retry","body":dict(phase="source_draft",reason="unusable_draft",attempt=2,
                                              to="numbered", **{"from":"block"})},
            {"kind":"source_fallback","body":dict(phase="source_draft",reason="unusable_draft")}]
        op = dict(id="p", fingerprint="stamp", body=dict(name="edit_files", arguments=dict(
            edits=[dict(path="pricing.py", old="price",new="total")])))
        for text in (timeline(events).plain, approval_text(op,events).plain,
                     review_text({"state":"waiting","pending":op},events,None).plain):
            for word in ("定位函数", "pricing.py:5–8", "调用方  total", "调用点 cart.py:4", "被调函数  round_fee", "调用点 pricing.py:7",
                         "代码块 → 按行号编辑", "转常规编码"):
                self.assertIn(word, text)
            self.assertLess(text.index("定位函数"), text.index("转常规编码"))
        self.assertIn("指纹  stamp", approval_text(op, events).plain)
        legacy = [{"kind":"source_selection", "body":dict(version="b"*64, sites=[1], names=["legacy"])}]
        self.assertIn("legacy", timeline(legacy).plain)
        legacy.append({"kind":"prepared_proposal", "body":{"versions":{"demo.py":"f"*64}}})
        self.assertIn("已组装提案 · 1 个文件", timeline(legacy).plain)

    def test_plugin_identified_from_binding(self):
        pending = {"id":"p", "fingerprint":"stamp", "body":{
            "name":"mcp__words__stats", "arguments":{"target":{"scope":"argument data"}},
            "binding":{"server":"words", "tool":"stats", "version":"0.1.0",
                       "connection":"1234567890123", "schema_sha256":"abcdef1234567"}}}
        view = {"state":"waiting", "pending":pending}
        card = approval_text(pending).plain
        desk = review_text(view, [], None).plain
        for text in (card, desk):
            self.assertIn("words / stats", text)
            self.assertIn("123456789012", text)
            self.assertIn("abcdef123456", text)
            self.assertIn("单次授权", text)
        self.assertIn("argument data", card)
        self.assertNotIn("argument data", desk)

    def test_recovery_is_chronological_in_history_and_recent_first_in_review(self):
        events = [{"kind":"coding_recovery", "body":{"kind":kind, "path":"demo.py", "line":1, "end":12,
                    "count":2, "reason":"原因"+str(i), "sha256":"1234567890123"}}
                  for i, kind in enumerate(("read_repeated","edit_refocused","old_repaired",
                                           "version_changed","match_required"))]
        history = timeline(events).plain
        self.assertIn("重复读取 · demo.py:1–12 · 2 次 · 123456789012", history)
        self.assertLess(history.index("原因0"), history.index("原因4"))
        desk = review_text({"state":"running"}, events, None).plain
        self.assertIn("最近 4 / 5 条", desk)
        self.assertNotIn("原因0", desk)
        self.assertLess(desk.index("需重新定位"), desk.index("对齐原文"))

    def test_remote_target_and_query_only_from_correct_fields(self):
        binding = dict(server="anysearch", tool="search", origin="https://api.anysearch.com",
                       transport="streamable_http", url="https://example.org/?key=private-fixture")
        args = dict(query="正文\n[red]例子[/red]\u202e", target="wrong-target", origin="wrong-origin")
        op = dict(id="op", fingerprint="abc123", body=dict(name="mcp__anysearch__search", arguments=args, binding=binding))
        view = dict(state="waiting", pending=op)
        for text in (approval_text(op).plain, review_text(view, [], None).plain, receipt_text(view, [])):
            self.assertIn("https://api.anysearch.com", text)
            self.assertIn("正文", text)
            self.assertNotIn("\u202e", text)
            self.assertNotIn("private-fixture", text)
        desk = review_text(view, [], None).plain
        self.assertNotIn("wrong-target", desk)
        self.assertNotIn("wrong-origin", desk)
        self.assertIn("wrong-target", approval_text(op).plain)
        binding["origin"] = binding["url"]
        self.assertIn("网络目标未知", approval_text(op).plain)
        self.assertNotIn("private-fixture", receipt_text(view, []))
        self.assertNotIn("远程回执", timeline([dict(kind="message", body=dict(role="tool", content='{"mcp":'))]).plain)
