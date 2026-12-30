import csv
import io
import unittest

from library_protection import TRASH_STATUS
from paper_utils import build_document_citation_export_rows, spreadsheet_csv
from paper_utils import document_check_rows, fetch_document_citations, fetch_user_documents
from test_paper_utils import FakeSupabase
from word_sync import CONTEXT, EMPTY, MISSING, ORDER, UNKNOWN, checked_citations, paper_index, repeated_count


class SyncChecks(unittest.TestCase):
    def test_legacy_and_normalized_ids_ownership_ambiguous_or_missing(self):
        library = [{"id": "1", "item_id": "one", "user_id": "u"},
                   {"id": "2", "item_id": "conflict", "user_id": "u"},
                   {"id": "3", "item_id": "conflict", "user_id": "u"},
                   {"id": "4", "item_id": "four", "user_id": "v"},
                   {"id": "5", "item_id": "five", "user_id": "u", "status": TRASH_STATUS}]
        papers = paper_index(library, "u")
        self.assertEqual(set(papers), {"1", "one", "2", "3"})
        rows = [{"sort_order": n, "citation_items": [{"paperId": key}], "context_text": "passage"}
                for n, key in enumerate((1, "one", "conflict", "4", "five"), 1)]
        results = checked_citations(rows, papers)
        self.assertEqual([row["issues"] for row in results], [[], [], [MISSING], [MISSING], [MISSING]])
        self.assertEqual(repeated_count(results, papers), 1)
        self.assertEqual(checked_citations(rows, None)[0]["issues"], [UNKNOWN])

    def test_malformed_citations_are_flagged_without_hiding_readable_items(self):
        valid = {"paperId": "1"}
        rows = [
            {"sort_order": 1, "citation_items": [valid, None], "context_text": " "},
            {"sort_order": 1, "citation_items": [valid], "context_text": "ok"},
            {"sort_order": -3, "citation_items": 3, "context_text": ""},
            {"sort_order": 3, "citation_items": [valid, {"paperId": "bad"}], "context_text": "ok"},
        ]
        results = checked_citations(rows, {"1": {"id": "1"}})
        self.assertEqual(results[0]["citation_items"], [valid])
        self.assertEqual([set(row["issues"]) for row in results],
                         [{ORDER, EMPTY, CONTEXT}, {ORDER}, {ORDER, EMPTY, CONTEXT}, {MISSING}])
        self.assertEqual(len(rows[0]["citation_items"]), 2)

    def test_filtered_csv_keeps_issue_reasons_and_context_as_plain_text(self):
        paper = {"id": "1", "title": "=1+1", "year": 2025}
        rows = checked_citations([{"sort_order": 1, "context_text": "note\ntext",
                                   "citation_items": [{"paperId": "1"}, {"paperId": "missing"}]}], {"1": paper})
        data = spreadsheet_csv(build_document_citation_export_rows(rows, {"1": paper})).decode("utf-8-sig")
        records = list(csv.DictReader(io.StringIO(data)))
        self.assertEqual([r["要確認"] for r in records], [MISSING, MISSING])
        self.assertEqual(records[0]["文献タイトル"], "'=1+1")
        self.assertEqual(records[0]["年"], "2025")
        self.assertEqual(records[0]["引用に使った文"], "note\ntext")
        self.assertNotIn("missing", data)

    def test_large_library_and_citations_read_all_pages_for_owned_documents(self):
        docs = [{"id": str(i), "user_id": "u"} for i in range(501)] + [{"id": "other", "user_id": "v"}]
        citations = [{"id": str(i), "document_id": "500"} for i in range(501)] + [{"document_id": "other"}]
        db = FakeSupabase({"documents": docs, "document_citations": citations})
        owned = fetch_user_documents(db, "u")
        self.assertEqual(owned.count, 501)
        self.assertEqual(len(fetch_document_citations(db, "500").data), 501)
        self.assertEqual(len(list(document_check_rows(db, [d["id"] for d in owned.data]))), 501)
        for table in ("documents", "document_citations"):
            self.assertIn((table, "range", 500, 999), db.calls)
        self.assertTrue(all(len(call[-1]) <= 60 for call in db.calls if call[1] == "in"))
        self.assertEqual(fetch_user_documents(db, "empty").data, [])
