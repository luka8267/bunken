import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from library_files import stage_files, storage_report
from library_protection import write_item, LibraryConflict


class FileTests(unittest.TestCase):
    @patch("paper_utils.delete_pdf_from_storage")
    def test_partial_upload_cleans_only_the_new_file(self, remove):
        with patch("paper_utils.upload_pdf_to_storage", return_value="u/pdfs/new"), \
                patch("paper_utils.upload_supporting_file_to_storage", side_effect=OSError):
            with self.assertRaises(OSError):
                stage_files("db", "u", {"pdf_path": "u/pdfs/old"}, object(), object())
        remove.assert_called_once_with("db", "u/pdfs/new")

    @patch("paper_utils.delete_pdf_from_storage")
    def test_unknown_commit_preserves_objects_and_conflict_discards_only_staged(self, remove):
        db = Mock()
        item = {"id": "i", "user_id": "u", "updated_at": "v1"}
        files = {"pdf": {"previous": "u/pdfs/old", "path": "u/pdfs/new"}}
        db.rpc.return_value.execute.side_effect = TimeoutError()
        with self.assertRaises(LibraryConflict):
            write_item(db, item, {}, files=files)
        remove.assert_not_called()
        error = RuntimeError()
        error.code = "PT409"
        db.rpc.return_value.execute.side_effect = error
        with self.assertRaises(LibraryConflict):
            write_item(db, item, {}, files=files)
        remove.assert_called_once_with(db, "u/pdfs/new")

    def test_file_list_checks_count_and_owner(self):
        db = Mock()
        query = db.rpc.return_value.order.return_value.range.return_value
        query.execute.side_effect = [SimpleNamespace(count=2, data=[{"path": "u/1"}]),
                                     SimpleNamespace(count=2, data=[{"path": "u/2"}]),
                                     SimpleNamespace(count=1, data=[{"path": "other/1"}])]
        self.assertEqual(len(storage_report(db, "u")), 2)
        with self.assertRaises(RuntimeError):
            storage_report(db, "u")
