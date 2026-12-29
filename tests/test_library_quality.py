import copy
import io
import unittest
from unittest.mock import patch

import pandas as pd
from docx import Document
from streamlit.testing.v1 import AppTest

import library_quality as quality
import paper_utils
from test_bibliography_utils import MemoryDB


PAPER = {
    "id": 7, "item_id": "i7", "user_id": "u1", "item_type": "journalArticle",
    "title": "材料の研究", "authors": "田中太郎", "year": 2024, "journal": "材料誌",
    "doi": "https://doi.org/10.1021/jp953141%2B", "pages": "e25338", "publisher": "学会",
}


class DiagnosisTests(unittest.TestCase):
    def test_single_person_and_compound_family_are_not_split_on_export_reimport(self):
        for authors in ([{"family": "Riley", "given": "Kevin E."}],
                        [{"family": "Lo Presti", "given": "Leonardo"}, {"family": "Roux", "given": "Benoît"}]):
            row = dict(PAPER, author_list=authors)
            for fmt, parse in (("RIS", paper_utils.parse_ris_entries), ("BibTeX", paper_utils.parse_bibtex_entries)):
                with self.subTest(fmt=fmt, authors=authors):
                    imported = parse(quality._export_data(fmt, [row]).decode())[0]
                    creators = paper_utils.author_rows_for_input(imported["import_author_names"])
                    self.assertEqual(creators, [{"last_name": a["family"], "first_name": a["given"]} for a in authors])

    def test_normalization_uses_creator_boundaries_and_only_updates_previewed_fields(self):
        structured = [{"family": "Riley", "given": "Kevin E."}, {"literal": "Study Group"},
                      {"literal": "Gabriella Cavallo"}, {"literal": "Leonardo Lo Presti"}]
        record = dict(PAPER, item_id="i1", updated_at="t1", author_list=structured, journal="J. Am. Chem. Soc.")
        proposal = quality.normalization_proposal(record)
        self.assertEqual(proposal["authors"], [
            *structured[:2], {"family": "Cavallo", "given": "Gabriella"}, structured[3],
        ])
        self.assertFalse(quality.normalization_proposal(dict(record, author_list=structured[:2], journal="Test")))
        for missing in (None, float("nan"), pd.NA, ["Unstructured"]):
            self.assertFalse(quality.normalization_proposal(dict(record, author_list=missing, journal="Test")))
        db = MemoryDB()
        quality.apply_normalization(db, "u1", record)
        item = db.tables["items"][0]
        self.assertEqual(item["abstract_note"], "keep my note")
        self.assertEqual(item["publication_title"], "Journal of the American Chemical Society")
        self.assertEqual(set(item["extra"]["bunken_revisions"][0]["changes"]), {"publication_title", "authors"})
        rows = [row for row in db.tables["creators"] if row["creator_type"] == "author"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["first_name"], "Kevin E.")
        self.assertEqual(rows[1]["literal_name"], "Study Group")
        self.assertEqual(rows[2]["last_name"], "Cavallo")

    def test_browser_suffixes_and_doi_syntax_are_checked_offline(self):
        for suffix in (" | ACS Publications", " - Smith - 2024 - Wiley Online Library",
                       " | 材料誌", " - Google Chrome", " - ScienceDirect"):
            with self.subTest(suffix=suffix):
                self.assertIn("タイトル末尾", quality.diagnose_paper(dict(PAPER, title="Title" + suffix)))
        for doi in ("garbage", "10.1/test", "10.1234/", "10.1234/one two"):
            self.assertIn("DOI形式", quality.diagnose_paper(dict(PAPER, doi=doi)))
        for doi in ("", None, "doi: 10.1000/example", "https://pubs.acs.org/doi/10.1021/jacs.5b08424"):
            self.assertEqual(quality.diagnose_paper(dict(PAPER, doi=doi, title="A | B")), {})

    def test_names_are_review_suggestions_not_automatic_corrections(self):
        for authors in ("J., Smith", "J. P., Smith", "Smith J.", "Smith J., Brown A.", [{"literal": "Smith J."}],
                        [{"family": "J.", "given": "Smith"}]):
            self.assertIn("著者の姓名順", quality.diagnose_paper(dict(PAPER, authors=authors)))
        for authors in ("Smith", "Jane Smith; García", "Smith and Brown", [{"family": "Lopez", "given": ""}]):
            self.assertIn("著者の省略", quality.diagnose_paper(dict(PAPER, authors=authors)))
        row = dict(PAPER, authors="Smith", author_list=[{"family": "Smith", "given": "Jane"}])
        self.assertEqual(quality.diagnose_paper(row), {})
        for authors in ("山田 太郎; 佐藤花子", "日本化学会", "WHO", "OpenAI", "LEE, Jane", "J. Smith", "Lo Presti, Leonardo",
                        "Centers for Disease Control and Prevention", [{"literal": "Unicef"}],
                        [{"family": "山田"}], [{"family": "Roux", "given": "Benoît"}]):
            with self.subTest(authors=authors):
                self.assertEqual(quality.diagnose_paper(dict(PAPER, authors=authors)), {})

    def test_pagination_and_publisher_depend_on_material_type(self):
        for value in ("00123", "S10-S18", "10–18", "123-9", "e25338", 125108.0, "iv", "iv–ix"):
            self.assertEqual(quality.diagnose_paper(dict(PAPER, pages=value)), {})
        for value in (None, "", "10-", "250-201", "unknown", "nan"):
            self.assertIn("ページ / 論文番号", quality.diagnose_paper(dict(PAPER, pages=value)))
        for kind in ("webpage", "thesis"):
            row = dict(PAPER, item_type=kind, journal="", pages=None, publisher="")
            self.assertEqual(quality.diagnose_paper(row), {})
        book = dict(PAPER, item_type="book", pages="", publisher="")
        self.assertEqual(set(quality.diagnose_paper(book)), {"出版社"})

    def test_placeholder_fields_are_identified_without_mutating_the_record(self):
        row = dict(PAPER, pages=pd.NA, publisher=" NaN ", year=float("nan"), volume="<NA>", doi=None)
        issues = quality.diagnose_paper(row)
        for label in ("ページ", "出版社", "出版年", "巻"):
            self.assertIn(label, issues["欠損値"])
        self.assertNotIn("DOI", issues["欠損値"])
        self.assertIs(row["pages"], pd.NA)
        self.assertEqual(row["publisher"], " NaN ")

    def test_structured_author_placeholders_are_safe_and_reported(self):
        row = dict(PAPER, authors="", author_list=[
            {"family": pd.NA}, {"literal": pd.NA}, {"family": "Smith", "given": "nan"},
        ])
        issues = quality.diagnose_paper(row)
        self.assertIn("著者", issues["欠損値"])
        self.assertIn("著者の省略", issues)
        for name in ("RIS", "BibTeX"):
            text = quality._export_data(name, [row]).decode()
            self.assertIn("Smith", text)
            self.assertNotIn("nan", text)
            self.assertNotIn("<NA>", text)
        self.assertIs(row["author_list"][0]["family"], pd.NA)


def app_for(script, records):
    app = AppTest.from_string("import streamlit as st\nimport library_quality as q\n" + script)
    app.session_state["rows"] = records
    return app.run()


EXPORT = """
with st.popover("エクスポート"):
    q.render_checked_exports(st.session_state.rows, key_prefix="u1:list")
"""


class QualityUITests(unittest.TestCase):
    def test_report_filters_pages_and_opens_the_correct_paper_id(self):
        rows = [dict(PAPER, id=i, title=f"文献{i}", publisher="") for i in range(7)]
        rows[-1]["doi"] = "bad-doi"
        app = app_for("""
def open_paper(record_id):
    st.session_state.opened = record_id
q.render_quality_report(st.session_state.rows, open_paper=open_paper, key_prefix="u1:review")
""", rows)
        self.assertFalse(app.exception)
        self.assertEqual(len(app.button), 5)
        app.selectbox[1].select(5).run()
        self.assertEqual(len(app.button), 2)
        app.selectbox[0].select("DOI形式").run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.button), 1)
        self.assertIn("bad-doi", " ".join(app.text.values))
        app.button[0].click().run()
        self.assertEqual(app.session_state["opened"], "6")

    def test_empty_or_mixed_user_records_cannot_be_exported(self):
        for records in ([], [PAPER, dict(PAPER, user_id="u2")]):
            app = app_for(EXPORT, records)
            self.assertFalse(app.exception)
            self.assertFalse(app.get("download_button"))
            self.assertFalse(app.checkbox)
            self.assertEqual(bool(app.error), bool(records))

    def test_single_clean_paper_registers_a_deferred_download_without_confirmation(self):
        app = app_for(EXPORT, PAPER)
        self.assertFalse(app.exception)
        self.assertFalse(app.checkbox)
        button = app.get("download_button")[0].proto
        self.assertTrue(button.deferred_file_id)
        self.assertFalse(button.url)
        self.assertTrue(button.ignore_rerun)

    def test_confirmation_is_bound_to_scope_content_order_and_format(self):
        rows = [dict(PAPER, doi="bad"), dict(PAPER, id=8)]
        app = app_for(EXPORT + """
q.render_checked_exports(st.session_state.rows, key_prefix="u1:selected")
q.render_checked_exports(st.session_state.rows, key_prefix="u2:list")
""", rows)
        self.assertFalse(app.exception)
        self.assertFalse(app.get("download_button"))
        app.checkbox[0].check().run()
        self.assertEqual(app.checkbox.values, [True, False, False])
        self.assertEqual(len(app.get("download_button")), 1)
        app.selectbox[0].select("RIS").run()
        self.assertFalse(app.get("download_button"))
        for updated in ([dict(rows[0], title="訂正"), rows[1]], rows[::-1], rows[:1],
                        [dict(rows[0], author_list=[{"literal": "団体"}])]):
            app.checkbox[0].check().run()
            self.assertEqual(len(app.get("download_button")), 1)
            app.session_state["rows"] = updated
            app.run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("download_button"))


class DeferredExportTests(unittest.TestCase):
    def test_only_the_selected_exporter_runs_on_download(self):
        rows = [dict(PAPER, id=i) for i in range(1000)]
        with patch.object(quality, "st") as ui, patch.object(quality, "papers", wraps=paper_utils) as exporters:
            exporters.DOI_RE = paper_utils.DOI_RE
            exporters.export_to_word_bytes.return_value = io.BytesIO(b"docx")
            exporters.export_to_ris_text.return_value = "日本語"
            exporters.export_to_bibtex_text.return_value = "bib"
            for name, extension, expected, exporter in (
                ("Word", "docx", b"docx", exporters.export_to_word_bytes),
                ("RIS", "ris", "日本語".encode(), exporters.export_to_ris_text),
                ("BibTeX", "bib", b"bib", exporters.export_to_bibtex_text),
            ):
                with self.subTest(name=name):
                    ui.reset_mock()
                    exporters.reset_mock()
                    ui.selectbox.return_value = name
                    quality.render_checked_exports(rows, key_prefix="u1:large")
                    ui.checkbox.assert_not_called()
                    ui.download_button.assert_called_once()
                    options = ui.download_button.call_args.kwargs
                    self.assertEqual(options["on_click"], "ignore")
                    self.assertEqual(options["file_name"], "references." + extension)
                    methods = (exporters.export_to_word_bytes, exporters.export_to_ris_text, exporters.export_to_bibtex_text)
                    self.assertFalse(any(method.called for method in methods))
                    self.assertEqual(options["data"](), expected)
                    self.assertEqual([method for method in methods if method.called], [exporter])
                    exporter.assert_called_once()
                    self.assertEqual(len(exporter.call_args.args[0]), len(rows))

    def test_approved_snapshot_is_detached_from_mutable_input(self):
        row = dict(PAPER, author_list=[{"family": "Smith", "given": "Jane"}], doi="bad", notes="private")
        original = copy.deepcopy(row)
        with patch.object(quality, "st") as ui:
            ui.selectbox.return_value = "RIS"
            ui.checkbox.return_value = False
            quality.render_checked_exports([row], key_prefix="u1:selected")
            ui.download_button.assert_not_called()
            ui.checkbox.return_value = True
            quality.render_checked_exports([row], key_prefix="u1:selected")
            download = ui.download_button.call_args.kwargs["data"]
        self.assertEqual(row, original)
        row["author_list"][0]["family"] = "Changed"
        row["title"] = "Replaced"
        text = download().decode()
        self.assertIn("AU  - Smith, Jane", text)
        self.assertIn("TI  - 材料の研究", text)
        self.assertNotIn("private", text)
        self.assertNotIn("Changed", text)

    def test_real_files_preserve_order_identifiers_and_japanese_text(self):
        rows = [dict(PAPER, year=float("nan")), dict(PAPER, id=8, title="続編", pages="00123")]
        word = Document(io.BytesIO(quality._export_data("Word", rows)))
        self.assertIn("田中太郎", word.paragraphs[1].text)
        self.assertNotIn("nan", word.paragraphs[1].text)
        self.assertIn("続編", word.paragraphs[2].text)
        for name in ("RIS", "BibTeX"):
            content = quality._export_data(name, rows).decode("utf-8")
            self.assertLess(content.index("材料の研究"), content.index("続編"))
            self.assertIn("00123", content)
            self.assertIn("e25338", content)
            self.assertIn("10.1021/jp953141+", content)
            self.assertNotIn("nan", content)


if __name__ == "__main__":
    unittest.main()
