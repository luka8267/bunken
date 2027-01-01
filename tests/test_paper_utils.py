import io
import unittest
import zipfile

import pandas as pd
from postgrest.exceptions import APIError

from paper_utils import (
    build_document_citation_export_rows,
    build_pdf_download_zip,
    create_duplicate_merge_backup,
    delete_user_document,
    export_to_bibtex_text,
    export_to_ris_text,
    extract_title_from_pdf_bytes,
    fetch_collection_counts,
    fetch_duplicate_merge_backups,
    fetch_paper_collection_ids,
    filter_papers,
    paper_search_text,
    filter_document_citations,
    describe_duplicate_group,
    find_duplicate_paper_groups,
    get_document_citation_usage_map,
    get_tag_map_for_papers,
    has_attachment_path,
    list_available_csl_styles,
    make_bibtex_entry,
    make_ris_entry,
    make_word_citation,
    merge_duplicate_paper,
    normalize_annotation_rect,
    normalize_pdf_drawing_data,
    normalize_doi,
    set_paper_collections,
    normalize_author_list,
    normalize_journal_title,
    normalize_paper_metadata_edit,
    paper_to_csl_json,
    parse_bibtex_entries,
    parse_ris_entries,
    replace_tags_for_paper,
    save_pdf_drawing_annotation,
    sort_papers_dataframe,
    strip_metadata_columns,
    update_paper_details,
)
from pypdf import PdfWriter


class Result:
    def __init__(self, data, count=None):
        self.data = data
        self.count = count


class Query:
    def __init__(self, table_name, rows, calls, failures):
        self.table_name = table_name
        self.rows = list(rows)
        self.calls = calls
        self.failures = failures

    def select(self, *_args, count=None):
        return self

    def range(self, start, end):
        self.calls.append((self.table_name, "range", start, end))
        self.count = len(self.rows)
        self.rows = self.rows[start:end + 1]
        return self

    def update(self, values):
        self.calls.append((self.table_name, "update", dict(values)))
        return self

    def insert(self, values):
        self.calls.append((self.table_name, "insert", dict(values)))
        self.rows.append(dict(values))
        return self

    def upsert(self, values, **kwargs):
        payload = [dict(row) for row in values] if isinstance(values, list) else dict(values)
        self.calls.append((self.table_name, "upsert", payload))
        if kwargs:
            self.calls.append((self.table_name, "upsert_options", kwargs))
        self.rows.extend(payload if isinstance(payload, list) else [payload])
        return self

    def delete(self):
        self.calls.append((self.table_name, "delete"))
        return self

    def eq(self, column, value):
        self.calls.append((self.table_name, "eq", column, value))
        self.rows = [row for row in self.rows if row.get(column) == value]
        return self

    def in_(self, column, values):
        values = set(values)
        self.calls.append((self.table_name, "in", column, tuple(sorted(values))))
        self.rows = [row for row in self.rows if row.get(column) in values]
        return self

    def ilike(self, column, pattern):
        value = pattern.strip("*").casefold()
        self.rows = [row for row in self.rows if value in (row.get(column) or "").casefold()]
        return self

    def gt(self, column, value):
        self.calls.append((self.table_name, "gt", column, value))
        self.rows = [row for row in self.rows if row.get(column, 0) > value]
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args):
        return self

    def execute(self):
        failure = self.failures.get(self.table_name)
        if failure:
            raise failure
        return Result(self.rows, getattr(self, "count", None))


class FakeSupabase:
    def __init__(self, tables, failures=None, rpc_results=None):
        self.tables = tables
        self.failures = failures or {}
        self.rpc_results = rpc_results or {}
        self.calls = []

    def table(self, name):
        return Query(name, self.tables.get(name, []), self.calls, self.failures)

    def rpc(self, name, params):
        self.calls.append(("rpc", name, params))
        return RpcQuery(self.rpc_results.get(name, {}))


class RpcQuery:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return Result(self.data)


class FakeStorageBucket:
    def __init__(self, files):
        self.files = files

    def download(self, path):
        return self.files[path]


class FakeStorage:
    def __init__(self, files):
        self.files = files

    def from_(self, _bucket_name):
        return FakeStorageBucket(self.files)


class FakeStorageSupabase(FakeSupabase):
    def __init__(self, files):
        super().__init__({})
        self.storage = FakeStorage(files)


class PaperUtilsCollectionTests(unittest.TestCase):
    def test_existing_doi_matches_legacy_urls_but_not_a_partial_match_or_another_user(self):
        import paper_utils
        db = FakeSupabase({"paper_items_view": [
            {"id": "other", "user_id": "other", "doi": "10.1021/jp953141+"},
            {"id": "longer", "user_id": "u", "doi": "10.1021/jp953141X"},
            {"id": "match", "user_id": "u", "doi": "https://doi.org/10.1021/JP953141%2B"},
        ]})
        find = paper_utils.find_existing_user_paper_by_doi
        self.assertEqual(find(db, "u", "10.1021/jp953141+")["id"], "match")
        self.assertIsNone(find(db, "u", "10.1021/jp953141"))

    def test_bulk_collection_add_never_removes_unselected_memberships(self):
        db = FakeSupabase({"collection_items": [{"item_id": "i", "collection_id": "keep"}]})
        set_paper_collections(db, "p", ["new"], item_id="i", add_only=True)
        self.assertNotIn(("collection_items", "delete"), db.calls)
        self.assertNotIn(("collection_papers", "delete"), db.calls)
        self.assertIn(("collection_items", "insert", {"item_id": "i", "collection_id": "new"}), db.calls)

    def test_delete_checks_all_word_ids_and_fails_closed(self):
        import paper_utils
        for reference in ["p1", "i1"]:
            db = FakeSupabase({
                "documents": [{"id": "d1", "user_id": "u1"}],
                "document_citations": [{"document_id": "d1", "citation_items": [{"paperId": reference}]}],
            })
            with self.assertRaises(paper_utils.CitedPaperError):
                paper_utils.delete_paper(db, "u1", {"id": "p1", "item_id": "i1"})
            self.assertFalse(any(call[1] == "delete" for call in db.calls))
        db = FakeSupabase({}, failures={"documents": RuntimeError("unavailable")})
        with self.assertRaises(RuntimeError):
            paper_utils.delete_paper(db, "u1", {"id": "p1"})
        self.assertFalse(any(call[1] == "delete" for call in db.calls))

    def test_delete_cannot_miss_later_document_or_citation_pages(self):
        import paper_utils
        db = FakeSupabase({
            "documents": [{"id": str(i), "user_id": "u"} for i in range(101)],
            "document_citations": [
                {"document_id": "100", "citation_items": [{"paperId": str(i)}]} for i in range(501)
            ],
        })
        with self.assertRaises(paper_utils.CitedPaperError):
            paper_utils.delete_paper(db, "u", {"id": "500"})
        self.assertIn(("documents", "range", 100, 199), db.calls)
        self.assertIn(("document_citations", "range", 500, 999), db.calls)
        self.assertFalse(any(call[1] == "delete" for call in db.calls))
        self.assertFalse(paper_utils.paper_has_document_citation_refs(db, "u", "absent"))

    def test_delete_stops_for_unreadable_citations(self):
        import paper_utils
        db = FakeSupabase({
            "documents": [{"id": "d", "user_id": "u"}],
            "document_citations": [{"document_id": "d", "citation_items": [{}]}],
        })
        with self.assertRaisesRegex(RuntimeError, "形式"):
            paper_utils.delete_paper(db, "u", {"id": "1"})
        self.assertFalse(any(call[1] == "delete" for call in db.calls))

    def test_status_only_preserves_notes_and_metadata_and_checks_revision(self):
        import paper_utils
        db = FakeSupabase({"items": [{
            "id": "i", "user_id": "u", "updated_at": "now", "extra": {"source": "a"},
        }]})
        paper_utils.update_reading_status(db, "u", {"id": "p", "item_id": "i", "notes": "stale"}, "読了")
        fields = next(call[2] for call in db.calls if call[:2] == ("items", "update"))
        self.assertEqual(fields["extra"], {"source": "a", "legacy_status": "読了"})
        self.assertEqual(set(fields), {"extra", "updated_at"})
        self.assertNotEqual(fields["updated_at"], "now")
        self.assertIn(("items", "eq", "updated_at", "now"), db.calls)
        with self.assertRaises(RuntimeError):
            paper_utils.update_reading_status(db, "other", {"item_id": "i"}, "未読")

    def test_different_dois_are_never_merged_and_missing_doi_is_not_a_match(self):
        a = {"id": 1, "title": "Same", "year": 2025, "doi": "10.1000/a"}
        b = {**a, "id": 2, "doi": "10.1000/b"}
        self.assertFalse(find_duplicate_paper_groups([a, b]))
        db = FakeSupabase({})
        with self.assertRaises(ValueError):
            merge_duplicate_paper(db, "u", a, b)
        self.assertEqual(db.calls, [])
        for group in find_duplicate_paper_groups([a, {**b, "doi": ""}]):
            self.assertNotIn("DOIが一致", describe_duplicate_group(group)["evidence"])

    def test_strip_metadata_columns_keeps_legacy_view_columns(self):
        columns = (
            "id, item_id, title, authors, journal, year, doi, url, volume, issue, "
            "pages, publisher, item_type, status, notes"
        )

        self.assertEqual(
            strip_metadata_columns(columns),
            "id, item_id, title, authors, journal, year, doi, url, status, notes",
        )

    def test_make_word_citation_includes_publication_metadata(self):
        citation = make_word_citation(
            {
                "authors": "Alpha",
                "year": 2026,
                "title": "Metadata Test",
                "journal": "Journal",
                "volume": "12",
                "issue": "3",
                "pages": "45-67",
                "doi": "10.1000/example",
            },
            style="APA",
        )

        self.assertIn("Journal, 12(3), 45", citation)
        self.assertIn("https://doi.org/10.1000/example", citation)

    def test_has_attachment_path_rejects_placeholder_values(self):
        self.assertFalse(has_attachment_path(None))
        self.assertFalse(has_attachment_path(""))
        self.assertFalse(has_attachment_path("  "))
        self.assertFalse(has_attachment_path("nan"))
        self.assertFalse(has_attachment_path("null"))
        self.assertTrue(has_attachment_path("user-id/paper.pdf"))

    def test_normalize_annotation_rect_accepts_normalized_rectangle(self):
        self.assertEqual(
            normalize_annotation_rect(
                {"x": "0.1", "y": 0.2, "width": 0.3, "height": 0.4}
            ),
            {
                "rect_x": 0.1,
                "rect_y": 0.2,
                "rect_width": 0.3,
                "rect_height": 0.4,
            },
        )
        self.assertEqual(
            normalize_annotation_rect({"x": 0.9, "y": 0.2, "width": 0.3, "height": 0.4}),
            {},
        )

    def test_normalize_pdf_drawing_data_accepts_vector_objects(self):
        drawing = normalize_pdf_drawing_data(
            {
                "canvas_width": 720,
                "canvas_height": 960,
                "objects": [
                    {
                        "type": "marker",
                        "color": "#f5c542",
                        "width": 12,
                        "points": [{"x": 0.1, "y": 0.2}, {"x": 0.4, "y": 0.2}],
                    }
                ],
            }
        )

        self.assertEqual(drawing["version"], "1")
        self.assertEqual(drawing["canvas_width"], 720)
        self.assertEqual(len(drawing["objects"]), 1)

    def test_normalize_pdf_drawing_data_rejects_invalid_or_excessive_objects(self):
        self.assertIsNone(normalize_pdf_drawing_data(None))
        self.assertIsNone(normalize_pdf_drawing_data({"objects": "not-a-list"}))
        self.assertIsNone(normalize_pdf_drawing_data({"objects": [{}] * 301}))

    def test_save_pdf_drawing_annotation_updates_existing_page_layer(self):
        supabase = FakeSupabase(
            {"pdf_annotations": [{"id": "annotation-1", "user_id": "user-1"}]}
        )

        save_pdf_drawing_annotation(
            supabase,
            "user-1",
            "paper-1",
            2,
            {"canvas_width": 720, "canvas_height": 960, "objects": []},
            annotation_id="annotation-1",
        )

        update_calls = [call for call in supabase.calls if call[1] == "update"]
        self.assertEqual(len(update_calls), 1)
        self.assertEqual(update_calls[0][2]["annotation_type"], "drawing")
        self.assertEqual(update_calls[0][2]["page_number"], 2)

    def test_search_words_span_fields_and_accept_doi_urls_and_phrases(self):
        paper = {"id": "a", "title": "β　ｶﾀﾘｽﾄ study 1", "authors": "鈴木 Suzuki",
                 "journal": "J. of  Science", "year": 2024, "doi": "10.1234/Test/1",
                 "notes": "反応\n条件", "status": "未読", "pdf_path": "file.pdf"}
        other = dict(paper, id="b", title="Study 2", year=2020, notes="", doi="10.1234/another")
        papers = [other, paper]
        for search_index in (None, {p["id"]: paper_search_text(p) for p in papers}):
            for query in ("２０２４　ＳＵＺＵＫＩ", "カタリスト 反応 鈴木", "study 1",
                          "https://doi.org/10.1234%2FTEST%2F1?source=x", "doi: 10.1234/Test/1",
                          '"反応 条件" "j. of science"'):
                with self.subTest(query=query, cached=bool(search_index)):
                    self.assertEqual(filter_papers(papers, query, search_index=search_index), [paper])
            self.assertEqual(filter_papers(papers, '"study suzuki"', search_index=search_index), [])
            self.assertEqual(filter_papers(papers, "鈴木", status="既読", search_index=search_index), [])
            self.assertEqual(filter_papers(papers, " 　", search_index=search_index), papers)
        self.assertEqual(filter_papers([{"id": 1, "notes": None}], "unknown"), [])

    def test_filter_papers_uses_normalized_attachment_presence(self):
        papers = [
            {"title": "A", "pdf_path": "user-id/a.pdf"},
            {"title": "B", "pdf_path": "  "},
            {"title": "C", "pdf_path": "nan"},
            {"title": "D", "pdf_path": None},
        ]

        with_pdf = filter_papers(papers, attachment_filter="PDFあり")
        without_attachment = filter_papers(papers, attachment_filter="添付なし")

        self.assertEqual([paper["title"] for paper in with_pdf], ["A"])
        self.assertEqual([paper["title"] for paper in without_attachment], ["B", "C", "D"])

    def test_build_pdf_download_zip_downloads_only_attached_pdfs(self):
        supabase = FakeStorageSupabase(
            {
                "user-id/a.pdf": b"%PDF-A",
                "user-id/b.pdf": b"%PDF-B",
            }
        )
        papers = [
            {"id": "p1", "title": "Same Title", "pdf_path": "user-id/a.pdf"},
            {"id": "p2", "title": "Same Title", "pdf_path": "user-id/b.pdf"},
            {"id": "p3", "title": "No PDF", "pdf_path": ""},
        ]

        result = build_pdf_download_zip(supabase, papers)

        self.assertEqual(result["count"], 2)
        self.assertEqual(result["failed"], [])
        with zipfile.ZipFile(io.BytesIO(result["bytes"])) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), 2)
            self.assertEqual(archive.read(names[0]), b"%PDF-A")
            self.assertEqual(archive.read(names[1]), b"%PDF-B")
            self.assertNotEqual(names[0], names[1])

    def test_build_pdf_download_zip_stops_at_the_size_limit(self):
        supabase = FakeStorageSupabase(
            {
                "user-id/a.pdf": b"%PDF-A",
                "user-id/b.pdf": b"%PDF-B",
            }
        )
        result = build_pdf_download_zip(
            supabase,
            [
                {"id": "p1", "title": "A", "pdf_path": "user-id/a.pdf"},
                {"id": "p2", "title": "B", "pdf_path": "user-id/b.pdf"},
            ],
            max_total_bytes=6,
        )

        self.assertEqual(result["count"], 1)
        self.assertTrue(result["limit_reached"])
        self.assertEqual(result["failed"][0]["error"], "archive_size_limit")

    def test_paper_to_csl_json_maps_publication_metadata(self):
        csl_item = paper_to_csl_json(
            {
                "id": "paper-1",
                "authors": "Smith, Jane and Alpha Beta",
                "year": 2026,
                "title": "CSL Metadata Test",
                "journal": "Journal",
                "volume": "12",
                "issue": "3",
                "pages": "45-67",
                "doi": "https://doi.org/10.1000/example",
            }
        )

        self.assertEqual(csl_item["type"], "article-journal")
        self.assertEqual(csl_item["DOI"], "10.1000/example")
        self.assertEqual(csl_item["issued"]["date-parts"], [[2026]])
        self.assertEqual(csl_item["author"][0], {"family": "Smith", "given": "Jane"})

    def test_list_available_csl_styles_can_find_common_styles(self):
        styles = list_available_csl_styles("nature", limit=20)

        self.assertIn("nature", styles)
        self.assertLessEqual(len(styles), 20)

    def test_normalize_doi_accepts_url_and_prefix_forms(self):
        self.assertEqual(
            normalize_doi("https://www.degruyterbrill.com/document/doi/10.1515/pac-2025-0555/html?utm_source=x"),
            "10.1515/pac-2025-0555",
        )
        self.assertEqual(normalize_doi("https://doi.org/10.1000/test/html#top"), "10.1000/test/html")
        self.assertEqual(
            normalize_doi("https://doi.org/10.1000/example."),
            "10.1000/example",
        )
        self.assertEqual(
            normalize_doi("https://pubs.acs.org/doi/10.1021/jacs.5b08424"),
            "10.1021/jacs.5b08424",
        )
        self.assertEqual(normalize_doi("doi: 10.1000/Example"), "10.1000/Example")

    def test_normalize_doi_handles_non_string_values(self):
        self.assertEqual(normalize_doi(None), "")
        self.assertEqual(normalize_doi(float("nan")), "")
        self.assertEqual(normalize_doi(0), "")
        self.assertEqual(normalize_doi(10.1000), "")

    def test_author_and_journal_normalization(self):
        self.assertEqual(
            normalize_author_list("Jane Smith and Alpha, Beta"),
            "Smith, Jane, Alpha, Beta",
        )
        self.assertEqual(
            normalize_author_list([{"family": "Smith", "given": "Jane"}, "Alpha Beta"]),
            "Smith, Jane, Beta, Alpha",
        )
        self.assertEqual(
            normalize_journal_title("J Am Chem Soc"),
            "Journal of the American Chemical Society",
        )

    def test_exports_tolerate_structured_metadata_values(self):
        row = {
            "id": "paper-1",
            "title": {"title": "Structured Title"},
            "authors": [{"family": "Smith", "given": "Jane"}, "Alpha Beta"],
            "year": 2024,
            "journal": "Journal",
            "doi": None,
        }

        self.assertIn("Structured Title", make_word_citation(row))
        self.assertIn("Smith", make_bibtex_entry(row))
        self.assertIn("Structured Title", make_bibtex_entry(row))
        self.assertIn("AU  - Smith, Jane", make_ris_entry(row))

    def test_duplicate_groups_include_title_author_match_without_year(self):
        groups = find_duplicate_paper_groups(
            [
                {"id": "p1", "title": "Same Title", "authors": "Jane Smith", "year": 2024},
                {"id": "p2", "title": "Same Title", "authors": "Smith, Jane", "year": 2025},
            ]
        )

        self.assertTrue(any(group["reason"] == "タイトル+著者" for group in groups))

    def test_describe_duplicate_group_scores_doi_match_as_strong(self):
        summary = describe_duplicate_group(
            {
                "reason": "DOI",
                "papers": [
                    {
                        "title": "Same Title",
                        "authors": "Alice A.",
                        "journal": "Journal",
                        "year": "2024",
                        "doi": "https://doi.org/10.1000/example",
                    },
                    {
                        "title": "Same Title",
                        "authors": "Alice A.",
                        "journal": "Journal",
                        "year": "2024",
                        "doi": "10.1000/example",
                    },
                ],
            }
        )

        self.assertEqual(summary["level"], "強い候補")
        self.assertGreaterEqual(summary["score"], 80)
        self.assertIn("DOIが一致", summary["evidence"])

    def test_describe_duplicate_group_marks_title_only_as_review_needed(self):
        summary = describe_duplicate_group(
            {
                "reason": "タイトル類似",
                "papers": [
                    {
                        "title": "Same Title",
                        "authors": "Alice A.",
                        "journal": "Journal A",
                        "year": "2023",
                        "doi": "",
                    },
                    {
                        "title": "Same Title",
                        "authors": "Bob B.",
                        "journal": "Journal B",
                        "year": "2024",
                        "doi": "",
                    },
                ],
            }
        )

        self.assertEqual(summary["level"], "要確認")
        self.assertLess(summary["score"], 55)
        self.assertIn("DOIなしのタイトル一致", summary["evidence"])

    def test_make_bibtex_entry_includes_publication_metadata(self):
        entry = make_bibtex_entry(
            {
                "authors": "Alpha, Beta",
                "year": 2026,
                "title": "Metadata Test",
                "journal": "Journal",
                "volume": "12",
                "issue": "3",
                "pages": "45-67",
                "doi": "https://doi.org/10.1000/example",
                "url": "https://example.com/paper",
            }
        )

        self.assertIn("@article{Alpha2026Metadata,", entry)
        self.assertIn("author = {Alpha and Beta}", entry)
        self.assertIn("journal = {Journal}", entry)
        self.assertIn("number = {3}", entry)
        self.assertIn("doi = {10.1000/example}", entry)

    def test_make_ris_entry_includes_publication_metadata(self):
        entry = make_ris_entry(
            {
                "authors": "Alpha, Beta",
                "year": 2026,
                "title": "Metadata Test",
                "journal": "Journal",
                "volume": "12",
                "issue": "3",
                "pages": "45-67",
                "doi": "https://doi.org/10.1000/example",
                "url": "https://example.com/paper",
            }
        )

        self.assertIn("TY  - JOUR", entry)
        self.assertIn("AU  - Alpha", entry)
        self.assertIn("AU  - Beta", entry)
        self.assertIn("T2  - Journal", entry)
        self.assertIn("DO  - 10.1000/example", entry)
        self.assertTrue(entry.endswith("ER  -"))

    def test_bulk_bibtex_and_ris_exports_join_entries(self):
        papers = [
            {
                "authors": "Alpha",
                "year": 2026,
                "title": "First",
                "journal": "Journal A",
            },
            {
                "authors": "Beta",
                "year": 2025,
                "title": "Second",
                "journal": "Journal B",
            },
        ]

        bibtex_text = export_to_bibtex_text(papers)
        ris_text = export_to_ris_text(papers)

        self.assertEqual(bibtex_text.count("@article"), 2)
        self.assertIn("\n\n@article", bibtex_text)
        self.assertEqual(ris_text.count("TY  - JOUR"), 2)
        self.assertIn("\n\nTY  - JOUR", ris_text)

    def test_parse_bibtex_entries(self):
        entries = parse_bibtex_entries(
            """
@article{alpha2026,
  title = {Metadata Test},
  author = {Alpha and Beta},
  journal = {Journal},
  year = {2026},
  doi = {https://doi.org/10.1000/example}
}
"""
        )

        self.assertEqual(entries[0]["title"], "Metadata Test")
        self.assertEqual(entries[0]["authors"], "Alpha, Beta")
        self.assertEqual(entries[0]["doi"], "10.1000/example")

    def test_parse_ris_entries(self):
        entries = parse_ris_entries(
            """
TY  - JOUR
AU  - Alpha
AU  - Beta
TI  - Metadata Test
T2  - Journal
PY  - 2026
DO  - https://doi.org/10.1000/example
ER  -
"""
        )

        self.assertEqual(entries[0]["title"], "Metadata Test")
        self.assertEqual(entries[0]["authors"], "Alpha, Beta")
        self.assertEqual(entries[0]["doi"], "10.1000/example")

    def test_extract_title_from_pdf_metadata(self):
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.add_metadata({"/Title": "A Useful PDF Title"})
        buffer = io.BytesIO()
        writer.write(buffer)

        self.assertEqual(
            extract_title_from_pdf_bytes(buffer.getvalue()),
            "A Useful PDF Title",
        )

    def test_added_order_defaults_to_newest_first(self):
        df = pd.DataFrame(
            [
                {"id": "old", "display_order": 1},
                {"id": "new", "display_order": 2},
            ]
        )

        sorted_df = sort_papers_dataframe(df, "追加順")

        self.assertEqual(sorted_df["id"].tolist(), ["new", "old"])

    def test_added_order_can_show_oldest_first(self):
        df = pd.DataFrame(
            [
                {"id": "old", "display_order": 1},
                {"id": "new", "display_order": 2},
            ]
        )

        sorted_df = sort_papers_dataframe(df, "追加順", added_oldest_first=True)

        self.assertEqual(sorted_df["id"].tolist(), ["old", "new"])

    def test_update_legacy_paper_details_can_edit_doi(self):
        supabase = FakeSupabase({"papers": [{"id": "p1", "user_id": "u1"}]})

        update_paper_details(
            supabase,
            "u1",
            "p1",
            "未読",
            "note",
            doi="10.1000/example",
        )

        self.assertIn(
            (
                "papers",
                "update",
                {"status": "未読", "notes": "note", "doi": "10.1000/example"},
            ),
            supabase.calls,
        )

    def test_update_item_details_can_clear_doi(self):
        supabase = FakeSupabase({"items": [{"id": "item-1", "user_id": "u1", "extra": {}}]})

        update_paper_details(
            supabase,
            "u1",
            "paper-1",
            "未読",
            "note",
            item_id="item-1",
            doi="",
        )

        updates = [call for call in supabase.calls if call[0] == "items" and call[1] == "update"]
        self.assertTrue(updates)
        self.assertIsNone(updates[0][2]["doi"])

    def test_update_item_details_converts_nan_metadata_to_null(self):
        supabase = FakeSupabase({"items": [{"id": "item-1", "user_id": "u1", "extra": {}}]})

        update_paper_details(
            supabase,
            "u1",
            "paper-1",
            float("nan"),
            float("nan"),
            item_id="item-1",
            doi=float("nan"),
            volume=float("nan"),
            issue="2",
        )

        updates = [call for call in supabase.calls if call[0] == "items" and call[1] == "update"]
        self.assertTrue(updates)
        fields = updates[0][2]
        self.assertEqual(fields["abstract_note"], "")
        self.assertEqual(fields["extra"]["legacy_status"], "")
        self.assertIsNone(fields["doi"])
        self.assertIsNone(fields["volume"])
        self.assertEqual(fields["issue"], "2")

    def test_update_item_pages_keeps_article_numbers_and_rejects_nan_placeholders(self):
        for pages, expected in (("nan", None), (float("nan"), None), ("e25338", "e25338"), (125108.0, "125108")):
            with self.subTest(pages=pages):
                supabase = FakeSupabase({"items": [{"id": "item-1", "user_id": "u1", "extra": {}}]})
                update_paper_details(supabase, "u1", "p1", "未読", "note", item_id="item-1", pages=pages)
                fields = next(call[2] for call in supabase.calls if call[:2] == ("items", "update"))
                self.assertEqual(fields["pages"], expected)

    def test_uuid_paper_id_uses_collection_items_only(self):
        supabase = FakeSupabase(
            {
                "collection_papers": [{"collection_id": "legacy", "paper_id": 123}],
                "collection_items": [{"collection_id": "c1", "item_id": "item-1"}],
            }
        )

        result = fetch_paper_collection_ids(
            supabase,
            "cf7d05d5-d339-4c52-8f32-4e52bb0ad899",
            "item-1",
        )

        self.assertEqual(result, ["c1"])
        self.assertFalse(
            any(call[0] == "collection_papers" for call in supabase.calls),
            "UUID-backed items must not query legacy collection_papers.paper_id",
        )

    def test_legacy_paper_id_uses_collection_papers(self):
        supabase = FakeSupabase(
            {
                "collection_papers": [{"collection_id": "legacy", "paper_id": "123"}],
                "collection_items": [],
            }
        )

        result = fetch_paper_collection_ids(supabase, "123")

        self.assertEqual(result, ["legacy"])
        self.assertTrue(any(call[0] == "collection_papers" for call in supabase.calls))

    def test_collection_counts_dedupe_migrated_legacy_items(self):
        supabase = FakeSupabase(
            {
                "collection_papers": [{"collection_id": "c1", "paper_id": "p1"}],
                "collection_items": [
                    {"collection_id": "c1", "item_id": "i1"},
                    {"collection_id": "c1", "item_id": "i2"},
                ],
                "items": [
                    {
                        "id": "i1",
                        "legacy_source": "papers",
                        "legacy_paper_id": "p1",
                    },
                    {
                        "id": "i2",
                        "legacy_source": None,
                        "legacy_paper_id": None,
                    },
                ],
            }
        )

        self.assertEqual(fetch_collection_counts(supabase, ["c1"]), {"c1": 2})

    def test_invalid_item_tag_id_does_not_break_tag_map(self):
        supabase = FakeSupabase(
            {
                "paper_tags": [],
                "item_tags": [{"item_id": "item-1", "tag_id": "not-a-uuid"}],
                "tags": [],
            }
        )

        self.assertEqual(get_tag_map_for_papers(supabase, [{"item_id": "item-1"}]), {})

    def test_replace_tags_for_item_clears_old_links_and_upserts_new_tags(self):
        supabase = FakeSupabase(
            {
                "paper_tags": [{"paper_id": "legacy-1", "tag_id": "old-paper-tag"}],
                "item_tags": [{"item_id": "item-1", "tag_id": "old-item-tag"}],
                "tags": [{"id": "tag-1", "name": "重要", "user_id": "user-1"}],
            }
        )

        replace_tags_for_paper(
            supabase,
            "user-1",
            "legacy-1",
            "item-1",
            "重要",
        )

        self.assertIn(("paper_tags", "delete"), supabase.calls)
        self.assertIn(("paper_tags", "eq", "paper_id", "legacy-1"), supabase.calls)
        self.assertIn(("item_tags", "delete"), supabase.calls)
        self.assertIn(("item_tags", "eq", "item_id", "item-1"), supabase.calls)
        self.assertIn(
            ("item_tags", "upsert", {"item_id": "item-1", "tag_id": "tag-1"}),
            supabase.calls,
        )

    def test_manual_metadata_updates_legacy_paper_with_owner_filter(self):
        supabase = FakeSupabase({"papers": [{"id": "p1", "user_id": "u1"}]})
        update_paper_details(
            supabase, "u1", "p1", "未読", "note",
            title="Corrected title", authors="Alice, Bob", journal="Journal", year="2026",
        )
        fields = next(call[2] for call in supabase.calls if call[:2] == ("papers", "update"))
        self.assertEqual(fields["title"], "Corrected title")
        self.assertEqual(fields["authors"], "Alice, Bob")
        self.assertEqual(fields["journal"], "Journal")
        self.assertEqual(fields["year"], 2026)
        self.assertIn(("papers", "eq", "user_id", "u1"), supabase.calls)

    def test_manual_metadata_updates_item_and_author_rows(self):
        supabase = FakeSupabase({"items": [{"id": "i1", "user_id": "u1", "extra": {"keep": "yes"}}]})
        supabase.rpc_results["save_library_item"] = "after"
        update_paper_details(
            supabase, "u1", "p1", "未読", "note", item_id="i1",
            title="Corrected title", authors="Alice, Bob", journal="Journal", year="2026",
        )
        params, = [call[2] for call in supabase.calls if call[:2] == ("rpc", "save_library_item")]
        fields = params["p_fields"]
        self.assertEqual(params["p_item"], "i1")
        self.assertFalse(any(call[1] in ("update", "upsert", "delete") for call in supabase.calls))
        self.assertEqual(fields["publication_title"], "Journal")
        self.assertEqual(fields["title"], "Corrected title")
        self.assertEqual(fields["year"], 2026)
        self.assertEqual(fields["extra"]["keep"], "yes")
        self.assertEqual([row["literal_name"] for row in params["p_authors"]], ["Alice", "Bob"])

    def test_metadata_edit_does_not_touch_authors_when_omitted(self):
        supabase = FakeSupabase({"items": [{"id": "i1", "user_id": "u1", "extra": {}}]})
        update_paper_details(supabase, "u1", "p1", "未読", "note", item_id="i1", title="New title")
        self.assertFalse(any(call[0] == "creators" for call in supabase.calls))

    def test_metadata_edit_can_clear_optional_fields(self):
        supabase = FakeSupabase({
            "items": [{"id": "i1", "user_id": "u1", "extra": {}}],
            "creators": [{"item_id": "i1", "creator_type": "author", "position": 1, "literal_name": "Alice"}],
        })
        supabase.rpc_results["save_library_item"] = "after"
        update_paper_details(supabase, "u1", "p1", "未読", "note", item_id="i1", authors="", journal="", year="")
        params, = [call[2] for call in supabase.calls if call[:2] == ("rpc", "save_library_item")]
        fields = params["p_fields"]
        self.assertEqual(params["p_item"], "i1")
        self.assertFalse(any(call[1] in ("update", "upsert", "delete") for call in supabase.calls))
        self.assertIsNone(fields["year"])
        self.assertEqual(fields["publication_title"], "")
        self.assertFalse(any(call[:2] == ("creators", "upsert") for call in supabase.calls))
        self.assertEqual(params["p_authors"], [])

    def test_metadata_edit_rejects_invalid_input_before_database_access(self):
        for fields in ({"title": " "}, {"year": "20xx"}, {"year": "2026.5"}, {"year": "0"}, {"year": "10000"}):
            with self.subTest(fields=fields):
                supabase = FakeSupabase({})
                with self.assertRaises(ValueError):
                    update_paper_details(supabase, "u1", "p1", "未読", "note", **fields)
                self.assertEqual(supabase.calls, [])
        self.assertEqual(normalize_paper_metadata_edit(title=" 日本語 π ", year="2026"), {"title": "日本語 π", "year": 2026})

    def test_metadata_edit_rejects_other_users_item_before_mutation(self):
        supabase = FakeSupabase({"items": [{"id": "i1", "user_id": "other", "extra": {}}]})
        with self.assertRaises(RuntimeError):
            update_paper_details(supabase, "u1", "p1", "未読", "note", item_id="i1", title="New", authors="Alice")
        self.assertFalse(any(call[1] in {"update", "upsert", "delete"} for call in supabase.calls))

    def test_tag_api_error_keeps_list_rendering(self):
        supabase = FakeSupabase(
            {
                "paper_tags": [],
                "item_tags": [],
                "tags": [],
            },
            failures={"paper_tags": APIError({"message": "simulated failure"})},
        )

        self.assertEqual(get_tag_map_for_papers(supabase, [{"id": "1"}]), {})

    def test_delete_user_document_removes_citations_then_document(self):
        supabase = FakeSupabase(
            {
                "document_citations": [{"document_id": "doc-1"}],
                "documents": [{"id": "doc-1", "user_id": "u1"}],
            }
        )

        delete_user_document(supabase, "u1", "doc-1")

        self.assertEqual(
            supabase.calls,
            [
                ("document_citations", "delete"),
                ("document_citations", "eq", "document_id", "doc-1"),
                ("documents", "delete"),
                ("documents", "eq", "id", "doc-1"),
                ("documents", "eq", "user_id", "u1"),
            ],
        )

    def test_filter_document_citations_searches_context_and_paper_fields(self):
        citations = [
            {
                "rendered_text": "1",
                "context_text": "この論文では相互作用を検討した1)。",
                "citation_items": [{"paperId": "paper-1"}],
            },
            {
                "rendered_text": "2",
                "context_text": "別の引用です2)。",
                "citation_items": [{"paperId": "paper-2"}],
            },
        ]
        paper_map = {
            "paper-1": {"title": "Methyl-pi Interactions", "authors": "Scheiner"},
            "paper-2": {"title": "Halogen Bonding", "authors": "Wang"},
        }

        self.assertEqual(
            filter_document_citations(citations, paper_map, "Scheiner"),
            [citations[0]],
        )
        self.assertEqual(
            filter_document_citations(citations, paper_map, "別の引用"),
            [citations[1]],
        )

    def test_build_document_citation_export_rows_excludes_internal_ids(self):
        rows = build_document_citation_export_rows(
            [
                {
                    "sort_order": 1,
                    "rendered_text": "1",
                    "context_text": "この論文では重要である1)。",
                    "updated_at": "2026-05-17",
                    "citation_items": [
                        {
                            "paperId": "paper-1",
                            "referenceNumber": 1,
                            "locator": "p. 10",
                        }
                    ],
                }
            ],
            {
                "paper-1": {
                    "title": "Title",
                    "authors": "Author",
                    "year": 2026,
                    "journal": "Journal",
                    "doi": "10.1000/example",
                }
            },
        )

        self.assertEqual(rows[0]["引用に使った文"], "この論文では重要である1)。")
        self.assertEqual(rows[0]["文献タイトル"], "Title")
        self.assertNotIn("paper_id", rows[0])
        self.assertNotIn("paperId", rows[0])

    def test_document_citation_usage_map_collects_context_by_paper_id(self):
        supabase = FakeSupabase(
            {
                "documents": [
                    {
                        "id": "doc-1",
                        "user_id": "u1",
                        "title": "Manuscript",
                    }
                ],
                "document_citations": [
                    {
                        "document_id": "doc-1",
                        "rendered_text": "1",
                        "context_text": "この論文では重要である1)。",
                        "updated_at": "2026-05-17",
                        "citation_items": [
                            {
                                "paperId": "paper-1",
                                "referenceNumber": 1,
                                "locator": "p. 10",
                            }
                        ],
                    }
                ],
            }
        )

        usage_map = get_document_citation_usage_map(
            supabase,
            "u1",
            [{"id": "paper-1", "item_id": None}],
        )

        self.assertEqual(usage_map["paper-1"][0]["document_title"], "Manuscript")
        self.assertEqual(usage_map["paper-1"][0]["context_text"], "この論文では重要である1)。")
        self.assertEqual(usage_map["paper-1"][0]["reference_number"], 1)

    def test_create_duplicate_merge_backup_stores_snapshots(self):
        supabase = FakeSupabase({"duplicate_merge_backups": []})

        result = create_duplicate_merge_backup(
            supabase,
            "user-1",
            {"id": "keep-1", "item_id": None, "title": "Keep"},
            {"id": "dup-1", "item_id": None, "title": "Duplicate"},
            merge_group_id="11111111-1111-1111-1111-111111111111",
        )

        self.assertEqual(
            result["merge_group_id"],
            "11111111-1111-1111-1111-111111111111",
        )
        insert_calls = [
            call
            for call in supabase.calls
            if call[0] == "duplicate_merge_backups" and call[1] == "insert"
        ]
        self.assertEqual(len(insert_calls), 1)
        payload = insert_calls[0][2]
        self.assertEqual(payload["keeper_paper_id"], "keep-1")
        self.assertEqual(payload["duplicate_snapshot"]["title"], "Duplicate")

    def test_merge_duplicate_paper_uses_one_atomic_rpc(self):
        supabase = FakeSupabase(
            {},
            rpc_results={
                "merge_duplicate_papers_atomic": {
                    "backup_id": "backup-1",
                    "merge_group_id": "group-1",
                    "citation_updates": 2,
                }
            },
        )
        keeper = {"id": 1, "title": "Keeper", "authors": "", "notes": ""}
        duplicate = {"id": 2, "title": "Duplicate", "authors": "Author", "notes": ""}

        result = merge_duplicate_paper(supabase, "user-1", keeper, duplicate, merge_group_id="group-1")

        self.assertEqual(result["citation_updates"], 2)
        self.assertEqual(result["backup_ids"], ["backup-1"])
        rpc_call = supabase.calls[0]
        self.assertEqual(rpc_call[0:2], ("rpc", "merge_duplicate_papers_atomic"))
        self.assertEqual(rpc_call[2]["p_keeper_paper_id"], 1)
        self.assertEqual(rpc_call[2]["p_duplicate_paper_id"], 2)

    def test_fetch_duplicate_merge_backups_filters_user(self):
        supabase = FakeSupabase(
            {
                "duplicate_merge_backups": [
                    {"id": "b1", "user_id": "u1", "keeper_snapshot": {"title": "A"}},
                    {"id": "b2", "user_id": "u2", "keeper_snapshot": {"title": "B"}},
                ]
            }
        )

        backups = fetch_duplicate_merge_backups(supabase, "u1")

        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0]["id"], "b1")


if __name__ == "__main__":
    unittest.main()
