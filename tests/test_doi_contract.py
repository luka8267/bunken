import json
from pathlib import Path
import unittest

from paper_utils import normalize_doi, extract_doi_from_text


class DOIContract(unittest.TestCase):
    def test_identifiers(self):
        for source, expected in json.loads(Path(__file__).with_name("doi_cases.json").read_text()):
            with self.subTest(source=source):
                self.assertEqual(normalize_doi(source), expected)
                self.assertEqual(extract_doi_from_text(source), expected)


class CitationContract(unittest.TestCase):
    def test_word_apa_document_order_matches_addin(self):
        from io import BytesIO
        from docx import Document
        from library_quality import _export_data

        records = [dict(title=t, authors="John Smith", journal="Journal", year=2024) for t in ("Zinc", "Acid")]
        doc = Document(BytesIO(_export_data("Word（APA）", records)))
        self.assertIn("Smith, J. (2024a). Acid", doc.paragraphs[1].text)
        self.assertIn("Smith, J. (2024b). Zinc", doc.paragraphs[2].text)

    def test_anonymous_apa_entry_prints_title_once(self):
        from io import BytesIO
        from docx import Document
        from library_quality import _export_data

        records = [dict(title="Study", authors="", journal="Journal", year=2024)]
        doc = Document(BytesIO(_export_data("Word（APA）", records)))
        self.assertEqual(doc.paragraphs[1].text, "Study. (2024). Journal.")
