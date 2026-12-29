import unittest

from library_collections import CollectionTree, load_memberships, scoped_papers, visible_counts
from paper_utils import create_collection, delete_collection, update_collection
from test_paper_utils import FakeSupabase


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"id": key, "user_id": "u", "name": name, "parent_id": parent}
            for key, name, parent in [
                ("b", "第2章", "a"), ("a", "原稿", None), ("c", "文献", "b"),
                ("d", "学会", None), ("e", "文献", "d"),
            ]
        ]
        self.db = FakeSupabase({"collections": self.rows + [
            {"id": "private", "user_id": "other", "name": "private"},
        ]})

    def test_paths_preserve_same_name_and_reject_cycles_and_missing_parents(self):
        tree = CollectionTree(self.rows)
        self.assertEqual(tree.paths["c"], "原稿 / 第2章 / 文献")
        self.assertEqual(tree.paths["e"], "学会 / 文献")
        self.assertEqual(tree.parent_options("a"), [None, "d", "e"])
        self.assertEqual(list(tree.paths), ["a", "b", "c", "d", "e"])
        for parent in ("missing", "a", "c"):
            with self.assertRaises(ValueError):
                CollectionTree([{**r, "parent_id": parent} if r["id"] == "a" else r for r in self.rows])

    def test_shared_item_and_migrated_paper_count_once_without_hidden_rows(self):
        self.db.tables.update({
            "collection_items": [{"collection_id": key, "item_id": item} for key, item in
                                 (("a", "i1"), ("a", "trash"), ("c", "i1"), ("c", "i2"))],
            "collection_papers": [{"collection_id": "a", "paper_id": 1}],
        })
        papers = [{"id": "1", "item_id": "i1"}, {"id": "2", "item_id": "i2"}]
        tree = CollectionTree(self.rows)
        links = load_memberships(self.db, tuple(tree.rows))
        self.assertEqual(visible_counts(papers, links)["a"], 1)
        self.assertEqual(scoped_papers(papers, tree.members("a", links)), papers[:1])
        self.assertEqual(scoped_papers(papers, tree.members("a", links, recursive=True)), papers)

    def test_cannot_move_into_children_or_foreign_folder_delete_parent_or_duplicate_sibling(self):
        for parent in ("a", "b", "c", "private"):
            with self.assertRaises(ValueError):
                update_collection(self.db, "u", "a", "原稿", parent_id=parent)
        for key in ("a", "b", "private"):
            with self.assertRaises(ValueError):
                delete_collection(self.db, "u", key)
        for name, parent in (("原稿", None), ("文献", "b"), ("新規", "private")):
            with self.assertRaises(ValueError):
                create_collection(self.db, "u", name, parent)
        self.assertFalse(any(call[1] in ("update", "insert", "delete") for call in self.db.calls))

    def test_create_and_move_use_the_owned_parent(self):
        create_collection(self.db, "u", "文献", "a")
        update_collection(self.db, "u", "b", "メモ", parent_id="d")
        self.assertIn(("collections", "insert", {"user_id": "u", "name": "文献", "parent_id": "a", "sort_order": 1}),
                      self.db.calls)
        self.assertIn(("collections", "update", {"name": "メモ", "parent_id": "d"}), self.db.calls)
