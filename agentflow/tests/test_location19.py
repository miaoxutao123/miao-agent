from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from miao.project_index import ProjectIndex


class Localization(unittest.TestCase):
    def test_named_site_in_long_function_keeps_only_unique_original_text(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = "def walk(doc):\n" + "    # detail\n"*20
            call = "    visit(doc, parent=doc)\n"
            path = root/"tree.py"
            path.write_text(source+call)
            index = ProjectIndex(root)
            task = "tree.py 的 walk 函数修复 parent 参数"
            hit = index.context(task)["items"][0]
            self.assertEqual(hit["edit_sites"],[dict(line=22,function="walk",old=call.strip())])
            self.assertEqual(hit["match_line"],22)
            path.write_text(source+call*2)
            self.assertNotIn("edit_sites",index.context(task)["items"][0])

    def test_prefers_implementation_and_focus_over_public_wrapper(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root/"public.py").write_text("from inner import add\ndef insert(c, n):\n    return add(c,n)\n",encoding="utf8")
            (root/"inner.py").write_text("def add(cache, key):\n" + "    # Insert\n"*20 +
                                          "    if len(cache) >= cache.capacity:\n        cache.evict()\n",encoding="utf8")
            (root/"test_cache.py").write_text("def test_add():\n    assert len(cache) >= 2\n",encoding="utf8")
            actual = ProjectIndex(root).context("缓存容量为2时插入第二条不该提前淘汰")["items"]
            self.assertEqual(actual[0]["path"],"inner.py")
            self.assertEqual(actual[0]["match_line"],22)
            self.assertIn("cache.evict()",actual[0]["snippet"])
            self.assertNotIn("test_cache.py", {r["path"] for r in actual})
