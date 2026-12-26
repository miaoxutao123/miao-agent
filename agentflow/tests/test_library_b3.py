"""Small synthetic exports. No user profile, media or network access."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
with mock.patch.object(sys, "path", [str(ROOT/"library"), *sys.path]):
    import archive
    import conversations


class LocalLibrary(TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.db = str(self.work/"local.sqlite")
        self.item = dict(uuid="same", name="测试", chat_messages=[{"sender":"user","text":"post\0zero_%"}])

    def test_selected_zip_only_imports_known_json(self):
        path = self.work/"demo.zip"
        with ZipFile(path, "w") as z:
            z.writestr("a/conversations.json", json.dumps([self.item]))
            z.writestr("b/conversations.json", "[]")
            z.writestr("../not-written.txt", "not extracted")
        archive.import_data(self.db, conversations.read_export(path))
        self.assertEqual({f.name for f in self.work.iterdir()}, {"demo.zip","local.sqlite"})
        self.assertEqual(len(archive.search(self.db,"zero_%")),1)
        self.assertFalse(archive.search(self.db,"zero_a"))
        self.assertEqual(archive.detail(self.db, "claude","same"),"user: post\0zero_%")

    def test_restore_backup_and_original_not_overwritten(self):
        target=self.work/"copy.sqlite3"
        archive.import_data(self.db,[self.item])
        archive.set_favorite(self.db,"claude","same", True)
        archive.backup(self.db,target)
        archive.delete(self.db,"claude","same")
        with self.assertRaises(FileExistsError):
            archive.backup(self.db,target)
        self.assertFalse(archive.search(self.db))
        rows = archive.search(str(target),favorites=True,headings=True)
        self.assertEqual([r["title"] for r in rows],["测试"])
        self.assertNotIn("text",rows[0])

    def test_invalid_parent_or_cycle_does_not_commit_an_earlier_record(self):
        for node in ({},{"parent":{}},{"parent":"x"},{"parent":"other"}):
            broken={"id":"x","current_node":"x","mapping":{"x":node}}
            with self.assertRaises(ValueError):
                archive.import_data(self.db,[self.item,broken])
            self.assertFalse(archive.search(self.db))

    def test_empty_root_and_current_branch_as_text_only(self):
        data={"conversation_id":"same", "mapping":{"root":{"parent":None, "message":None},
              "s":{"parent":"root","message":{"author":{"role":"user"},"content":{"parts":["one","two"]}}},
              "z":{"parent":"root","message":{"author":{"role":"user"},"content":{"parts":["sibling"]}}}},
              "current_node":"s"}
        self.assertEqual(archive.import_data(self.db,[data,self.item]),2)
        self.assertFalse(archive.search(self.db,"sibling"))
        self.assertEqual(archive.detail(self.db,"chatgpt","same"),"user: one\ntwo")
