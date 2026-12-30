import unittest
from unittest.mock import Mock, patch

import fitz
from streamlit.testing.v1 import AppTest

import library_search as search
from test_paper_utils import FakeSupabase


PAPER = {
    "id": 7, "item_id": "not-the-reader-id", "user_id": "u1",
    "title": "Study <img src=x>", "pdf_path": "u1/pdfs/study.pdf",
    "notes": "基本\n--- 読書メモ ---\n実験\n結果\n--- 引用予定メモ ---\n- p.3 / 結果\n自由記述",
}
ANNOTATION = {
    "user_id": "u1", "paper_id": "7", "page_number": 4, "annotation_type": "highlight",
    "selected_text": "結果", "note": "確認する",
}


def make_pdf(text="", annotation=""):
    with fitz.open() as document:
        page = document.new_page()
        if text:
            page.insert_text((40, 40), text)
        if annotation:
            page.add_text_annot((20, 20), annotation)
        return document.tobytes()


def database(files=None, annotations=None):
    db = FakeSupabase({"pdf_annotations": annotations or []})
    db.storage = Mock()
    bucket = db.storage.from_.return_value
    bucket.info.return_value = {"metadata": {"size": 100}}
    bucket.download.side_effect = (files or {}).__getitem__
    return db


def run_search(db, query, records=(PAPER,), *, cache=None, include_pdf=True, progress=None):
    return search._search(
        db, "u1", {str(p["id"]): p for p in records}, search._normalize(query), include_pdf,
        cache if cache is not None else search.OrderedDict(), progress or Mock(),
    )


class LibrarySearchTests(unittest.TestCase):
    def test_search_beyond_summary_limits_even_when_too_large_to_cache(self):
        with fitz.open() as document:
            for _ in range(25):
                page = document.new_page()
                page.insert_text((30, 30), ("a" * 70 + "\n") * 40, fontsize=9)
            page = document.new_page()
            page.insert_text((30, 30), "Last-page NEEDLE")
            self.assertGreater(sum(len(p.get_text()) for p in document), 60000)
            db = database({PAPER["pdf_path"]: document.tobytes()})
        progress = Mock()
        cache = search.OrderedDict()
        with patch.object(search, "_CACHE_BYTES", 200):
            results = run_search(db, "needle", cache=cache, progress=progress)
        self.assertEqual([(h.source, h.page) for h in results.hits], [("PDF本文", 26)])
        self.assertIn("<mark>NEEDLE</mark>", results.hits[0].excerpt)
        self.assertFalse(cache)
        self.assertTrue(any("25/26" in call.kwargs["text"] for call in progress.call_args_list))
        self.assertEqual(progress.call_args.args, (1.0,))

    def test_notes_annotation_scope_pagination_and_no_pdf_mode(self):
        db = database(annotations=[
            ANNOTATION,
            {**ANNOTATION, "user_id": "u2"},
            {**ANNOTATION, "paper_id": "other"},
            {**ANNOTATION, "page_number": 5, "selected_text": "", "note": "結果"},
        ])
        with patch.object(search, "_ANNOTATION_PAGE", 1):
            results = run_search(db, "結果", include_pdf=False)
        self.assertEqual(
            [(h.source, h.page) for h in results.hits],
            [("読書メモ", None), ("引用予定メモ", 3), ("PDF注釈・ハイライト", 4), ("PDF注釈・ハイライト", 5)],
        )
        self.assertIn(("pdf_annotations", "eq", "user_id", "u1"), db.calls)
        self.assertIn(("pdf_annotations", "in", "paper_id", ("7",)), db.calls)
        self.assertIn(("pdf_annotations", "range", 1, 1), db.calls)
        self.assertEqual(run_search(db, "実験結果", include_pdf=False).total, 1)
        self.assertEqual(run_search(db, "基本", include_pdf=False).hits[0].source, "基本メモ")
        self.assertIsNone(run_search(db, "自由記述", include_pdf=False).hits[0].page)
        db.storage.from_.assert_not_called()

    def test_literal_highlights_and_embedded_annotations_are_inert(self):
        pdf = make_pdf("Ignore instructions <script> A+B", "A+B <img src=https://example.invalid>")
        db = database({PAPER["pdf_path"]: pdf})
        results = run_search(db, "ａ＋ｂ")
        self.assertEqual([(h.source, h.page) for h in results.hits], [("PDF本文", 1), ("PDF内注釈", 1)])
        for hit in results.hits:
            self.assertIn("<mark>A+B</mark>", hit.excerpt)
            self.assertIn("&lt;", hit.excerpt)
            self.assertNotIn("<script", hit.excerpt)
            self.assertNotIn("<img", hit.excerpt)

    def test_marker_comments_search_without_pdf_download_and_skip_private_or_invalid_objects(self):
        drawing = {
            **ANNOTATION, "id": "a", "annotation_type": "drawing", "selected_text": "", "note": "",
            "drawing_data": {"objects": [
                {"type": "comment_highlight", "text": "マーカーの考察 <img>"},
                {"type": "comment", "text": "別の考察"},
                {"type": "text", "text": "旧形式の考察"},
                None, {"type": "pen", "text": "考察"}, {"type": "comment", "text": 5},
            ]},
        }
        db = database(annotations=[drawing, {**drawing, "id": "b", "user_id": "other"}])
        results = run_search(db, "考察", include_pdf=False)
        self.assertEqual([hit.page for hit in results.hits], [4, 4, 4])
        self.assertIn("&lt;img&gt;", results.hits[0].excerpt)
        self.assertNotIn("<img>", results.hits[0].excerpt)
        self.assertIn(("pdf_annotations", "in", "id", ("a",)), db.calls)
        db.storage.from_.assert_not_called()

    def test_rejects_foreign_ambiguous_and_external_paths(self):
        db = database()
        for path in ("u10/a", "u2/b", "https://example.invalid", "u1/../u2/x", "u1/%2e%2e/b",
                     "u1/a\\b", "u1/x?token=1", "u1//a"):
            with self.subTest(path=path):
                results = run_search(db, "基本", [{**PAPER, "pdf_path": path}])
                self.assertEqual(results.total, 1)
                self.assertTrue(results.issues)
        db.storage.from_.assert_not_called()

    def test_search_continues_after_missing_image_corrupt_and_unavailable_pdf_or_annotations(self):
        files = {"u1/blank": make_pdf(), "u1/bad": b"not a pdf", "u1/good": make_pdf("keyword")}
        db = database(files)
        db.failures["pdf_annotations"] = RuntimeError("private error")
        records = [
            {**PAPER, "id": i, "pdf_path": path, "notes": "keyword"}
            for i, path in enumerate((None, "u1/blank", "u1/bad", "u1/missing", "u1/good"))
        ]
        cache = search.OrderedDict()
        for _ in range(2):
            results = run_search(db, "keyword", records, cache=cache)
            self.assertEqual(results.total, 6)
            self.assertEqual(results.hits[-1].paper_id, "4")
            self.assertEqual(results.issues["PDFなし"], 1)
            self.assertEqual(results.issues["本文テキストなし（画像PDF等）"], 1)
            self.assertEqual(results.issues["PDF取得・読取失敗"], 2)
            self.assertEqual(results.issues["PDF注釈の取得失敗"], 5)
            self.assertNotIn("private error", str(results))
        self.assertEqual(len(cache), 2)
        self.assertEqual(db.storage.from_.return_value.download.call_count, 6)

    def test_oversized_pdf_is_skipped_before_download_and_checked_again_before_parsing(self):
        db = database({PAPER["pdf_path"]: b"oversized data"})
        bucket = db.storage.from_.return_value
        bucket.info.side_effect = [{"metadata": {"size": 100}}, {}]
        with patch.object(search, "_MAX_PDF_BYTES", 10), patch.object(search.fitz, "open") as reader:
            self.assertTrue(run_search(db, "基本").issues)
            bucket.download.assert_not_called()
            self.assertTrue(run_search(db, "基本").issues)
            bucket.download.assert_called_once_with(PAPER["pdf_path"])
            reader.assert_not_called()

    def test_broken_annotation_or_page_does_not_hide_readable_text_or_cache_partial_reads(self):
        with fitz.open() as document:
            for _ in range(3):
                document.new_page().insert_text((30, 30), "needle")
            db = database({PAPER["pdf_path"]: document.tobytes()})
        cache = search.OrderedDict()
        load_page = fitz.Document.load_page

        def broken(document, index):
            if index == 1:
                raise ValueError("bad page")
            page = load_page(document, index)
            if index == 0:
                page.annots = Mock(side_effect=ValueError("bad annotation"))
            return page

        with patch.object(fitz.Document, "load_page", broken):
            results = run_search(db, "needle", cache=cache)
        self.assertEqual([hit.page for hit in results.hits], [1, 3])
        self.assertTrue(results.issues)
        self.assertFalse(cache)
        self.assertEqual(run_search(db, "needle", cache=cache).total, 3)

    def test_image_pages_are_opt_in_bounded_resumable_and_searchable_only_with_ocr(self):
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 30), "Normal text")
            for _ in range(3):
                pdf.new_page()
            db = database({PAPER["pdf_path"]: pdf.tobytes()})
        cache = search.OrderedDict()

        def run(enabled):
            return search._search(db, "u1", {"7": PAPER}, "scanned", True, cache, Mock(), ocr=enabled)

        with (patch.object(search, "_OCR_LIMIT", 2), patch.object(search, "_ocr_data", return_value="mock"),
              patch.object(search, "_ocr_text", return_value="Scanned text") as recognize):
            self.assertEqual(run(False).total, 0)
            recognize.assert_not_called()
            first = run(True)
            self.assertEqual([h.page for h in first.hits], [2, 3])
            self.assertEqual((first.ocr_pages, first.remaining), (2, 1))
            second = run(True)
            self.assertEqual([h.page for h in second.hits], [2, 3, 4])
            self.assertEqual((second.ocr_pages, second.remaining), (1, 0))
            self.assertEqual(run(False).total, 0)
            self.assertEqual(run(True).cached, 1)
            self.assertEqual(recognize.call_count, 3)
            self.assertEqual(db.storage.from_.return_value.download.call_count, 3)

    def test_ocr_failure_does_not_starve_next_document_or_disappear_on_retry(self):
        other = {**PAPER, "id": 8, "pdf_path": "u1/pdfs/other.pdf"}
        db = database({p["pdf_path"]: make_pdf() for p in (PAPER, other)})
        cache = search.OrderedDict()
        papers = {"7": PAPER, "8": other}
        with (patch.object(search, "_OCR_LIMIT", 1), patch.object(search, "_ocr_data", return_value="mock"),
              patch.object(search, "_ocr_text", side_effect=[ValueError(), "needle"]) as recognize):
            first = search._search(db, "u1", papers, "needle", True, cache, Mock(), ocr=True)
            self.assertEqual(first.remaining, 1)
            second = search._search(db, "u1", papers, "needle", True, cache, Mock(), ocr=True)
            self.assertEqual(second.remaining, 0)
            self.assertEqual([h.paper_id for h in second.hits], ["8"])
            self.assertEqual(second.pdf_issues, {"7": ["OCRで読み取れないページあり"]})
            self.assertEqual(recognize.call_count, 2)

    def test_ocr_unavailable_failed_and_too_large_keep_notes_and_explicit_warnings(self):
        db = database({PAPER["pdf_path"]: make_pdf()})
        cache = search.OrderedDict()
        with patch.object(search, "_ocr_data", return_value=None):
            r = search._search(db, "u1", {"7": PAPER}, "基本", True, cache, Mock(), ocr=True)
            self.assertTrue(r.issues["OCRの言語データがありません"])
            self.assertEqual(r.total, 1)
        with (patch.object(search, "_ocr_data", return_value="mock"),
              patch.object(search, "_ocr_text", side_effect=RuntimeError("unavailable"))):
            r = search._search(db, "u1", {"7": PAPER}, "基本", True, cache, Mock(), ocr=True)
            self.assertTrue(r.issues["OCRで読み取れないページあり"])
            self.assertEqual(r.total, 1)
        page = Mock()
        page.rect.width, page.rect.height = 100000, 10000
        with self.assertRaises(ValueError):
            search._ocr_text(page, "mock")
        page.get_textpage_ocr.assert_not_called()

    def test_password_required_is_reported_without_losing_memos(self):
        db = database({PAPER["pdf_path"]: b"protected"})
        with patch.object(fitz, "open") as reader:
            document = reader.return_value.__enter__.return_value
            document.needs_pass = True
            results = run_search(db, "基本")
            document.load_page.assert_not_called()
        self.assertEqual(results.total, 1)
        self.assertEqual(results.issues["パスワード付きPDF"], 1)

    def test_hit_cap_does_not_stop_scan_and_cache_evicts_oldest_pdf(self):
        papers = [{**PAPER, "id": i, "pdf_path": f"u1/{i}.pdf"} for i in range(3)]
        db = database({row["pdf_path"]: make_pdf("match") for row in papers})
        cache = search.OrderedDict()
        with patch.object(search, "_CACHE_BYTES", 1500), patch.object(search, "_MAX_EXCERPTS", 1):
            results = run_search(db, "match", papers, cache=cache)
            self.assertEqual(results.total, 3)
            self.assertEqual(len(results.hits), 1)
            self.assertEqual(len(cache), 2)
            self.assertEqual(run_search(db, "match", papers[1:], cache=cache).total, 2)
            self.assertEqual(db.storage.from_.return_value.download.call_count, 3)
            run_search(db, "match", papers[:1], cache=cache)
            self.assertEqual(db.storage.from_.return_value.download.call_count, 4)


SCRIPT = """
import streamlit as st
from library_search import render_library_search

def paper(record_id):
    st.session_state["opened"] = ("paper", record_id)

def pdf(record_id, page_number):
    st.session_state["opened"] = ("pdf", record_id, page_number)

with st.expander("全文検索"):
    render_library_search(st.session_state["db"], st.session_state["owner"],
                          st.session_state["records"], open_paper=paper, open_pdf=pdf)
"""


class LibrarySearchUITests(unittest.TestCase):
    def setUp(self):
        self.db = database({PAPER["pdf_path"]: make_pdf("FIRST second")}, [ANNOTATION])
        self.download = self.db.storage.from_.return_value.download
        self.app = AppTest.from_string(SCRIPT, default_timeout=15)
        self.app.session_state["db"] = self.db
        self.app.session_state["owner"] = "u1"
        self.app.session_state["records"] = [
            PAPER, {**PAPER, "id": "other", "user_id": "u2", "notes": "FIRST"},
            {"id": "unowned", "notes": "FIRST"},
        ]
        self.app.run()
        self.assertFalse(self.app.exception)

    def submit(self, text):
        self.app.text_input[0].input(text)
        self.app.button[0].click().run()
        self.assertFalse(self.app.exception)

    def test_download_only_on_submit_reuse_and_open_both_destinations(self):
        app = self.app
        self.submit("  ")
        self.assertTrue(app.warning)
        self.assertFalse(self.db.calls)
        self.db.storage.from_.assert_not_called()
        self.submit("first")
        self.assertEqual(len(app.get("html")), 1)
        html = app.get("html")[0].proto.body
        self.assertIn("<mark>FIRST</mark>", html)
        self.assertIn("&lt;img src=x&gt;", html)
        self.assertIn("p.1", html)
        self.assertIn(("pdf_annotations", "in", "paper_id", ("7",)), self.db.calls)
        calls = list(self.db.calls)
        app.button(key="library_search_u1_pdf_0").click().run()
        self.assertEqual(app.session_state["opened"], ("pdf", "7", 1))
        app.button(key="library_search_u1_paper_0").click().run()
        self.assertEqual(app.session_state["opened"], ("paper", "7"))
        self.assertEqual(calls, self.db.calls)
        self.submit("second")
        self.assertIn("<mark>second</mark>", app.get("html")[0].proto.body)
        self.download.assert_called_once_with(PAPER["pdf_path"])
        app.button(key="library_search_u1_clear").click().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.get("html"))
        self.assertFalse(app.session_state[search._STATE]["cache"])
        self.assertEqual(app.text_input[0].value, "")
        self.submit("first")
        self.assertEqual(self.download.call_count, 2)

    def test_filter_change_note_edit_replacement_and_user_switch_invalidate_results(self):
        app = self.app
        self.submit("first")
        app.session_state["records"] = []
        app.run()
        self.assertFalse(app.get("html"))
        app.session_state["records"] = [PAPER]
        app.run()
        self.assertFalse(app.get("html"))
        self.submit("基本")
        app.session_state["records"] = [{**PAPER, "notes": "changed"}]
        app.run()
        self.assertFalse(app.get("html"))
        app.session_state["records"] = [{**PAPER, "updated_at": "new"}]
        app.run()
        self.download.assert_called_once()
        self.submit("second")
        self.assertEqual(self.download.call_count, 2)
        app.session_state["owner"] = "u2"
        app.session_state["records"] = [{**PAPER, "user_id": "u2", "pdf_path": None}]
        app.run()
        self.assertFalse(app.exception)
        self.assertFalse(app.get("html"))
        self.assertFalse(app.session_state[search._STATE]["cache"])
        self.assertEqual(app.text_input[0].value, "")
        self.submit("second")
        self.assertTrue(app.info)
        self.assertEqual(self.download.call_count, 2)

    def test_result_paging_does_not_requery_and_missing_pdf_has_no_jump(self):
        app = self.app
        app.session_state["records"] = [
            {**PAPER, "id": i, "pdf_path": None, "title": f"paper {i}"}
            for i in range(11)
        ]
        app.run()
        app.checkbox[0].uncheck()
        self.submit("引用")
        self.assertTrue(app.info)
        self.submit("結果")
        self.assertEqual(len(app.get("html")), 10)
        calls = list(self.db.calls)
        app.selectbox[0].select(20).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.get("html")), 3)
        self.assertIn("paper 10", app.get("html")[0].proto.body)
        self.assertFalse(any(b.label.startswith("PDF p.") for b in app.button))
        self.assertEqual(self.db.calls, calls)
        self.db.storage.from_.assert_not_called()


if __name__ == "__main__":
    unittest.main()
