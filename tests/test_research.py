import csv
import io
import json
import unittest
from copy import deepcopy
from datetime import date
from unittest.mock import Mock, patch

from docx import Document

from library_protection import TRASH_STATUS
from library_collections import CollectionTree
from library_search import _search
from research_comparison import comparison_csv, comparison_rows
from research_crossref import reference_candidates
from research_discovery import Feed, lookup, new_candidates
from research_draft import render_draft, reset_writer, save_on_exit, snapshot, validated_draft
from research_map import graph_dot, resolve_references, shared_dois
from research_notebook import collect_notes, notebook_docx
from research_project import (
    MAX_BYTES, Measurement, Project, Reference, SearchRule, active_papers, load_project, owner_key,
    paper_labels, reference_doi,
)
from research_search import search_scope
from test_paper_utils import FakeSupabase


def sample_papers():
    return [
        dict(id="1", item_id="i1", user_id="u1", title='=HYPERLINK("a")', authors="名, 姓",
             year=2025, doi="https://doi.org/10.1000/sample+", pages="014505", pdf_path="u1/secret.pdf"),
        dict(id="2", item_id="i2", user_id="u1", title="B", year=2026, notes="not part of comparison"),
        dict(id="3", user_id="u1", title="C", year=float("nan")),
        dict(id="4", user_id="u1", title="D", status=TRASH_STATUS),
        dict(id="5", user_id="u2", title="E"),
    ]


class ResearchProjectTests(unittest.TestCase):
    def setUp(self):
        self.papers = active_papers(sample_papers(), "u1")
        self.project = Project(owner=owner_key("u1"), selected=list(self.papers))
        self.project.fields.append("温度 (K)")
        self.project.measurements["item:i1"] = Measurement(
            values={"測定値": "-1.4e-10", "単位": "kJ/mol", "温度 (K)": "298"}, page=2,
        )

    def test_local_draft_is_validated_before_replacing_the_session_project(self):
        payload = {"body": snapshot(self.project, "u1"), "revision": "rev"}
        self.assertEqual(validated_draft(payload, "u1"), (self.project, "rev"))
        self.assertNotIn("u1/secret.pdf", payload["body"])
        with self.assertRaises(ValueError):
            validated_draft(payload, "u2")
        for bad in [None, [], {}, {"body": "not JSON"}, {**payload, "revision": 42},
                    {**payload, "body": "x" * (MAX_BYTES + 1)}, {**payload, "body": "{}"}]:
            with self.assertRaises(ValueError):
                validated_draft(bad, "u1")

    def test_draft_syncs_a_last_committed_change_once_on_navigation(self):
        state = {"research_project": self.project}
        with (patch("research_draft.st.session_state", state), patch("research_draft.st.container"),
              patch("research_draft._component") as component):
            writer = component.return_value
            writer.return_value.restore = None
            save_on_exit("u1")
            writer.assert_not_called()
            render_draft(self.project, "u1", Mock())
            first = writer.call_args.kwargs["data"]
            self.project.measurements["item:i1"].values["測定値"] = "last"
            save_on_exit("u1")
            last = writer.call_args.kwargs["data"]
            self.assertTrue(last["silent"])
            self.assertEqual(last["writer"], first["writer"])
            self.assertGreater(last["sequence"], first["sequence"])
            self.assertEqual(load_project(last["body"].encode(), "u1"), self.project)
            save_on_exit("u1")
            self.assertEqual(writer.call_count, 2)
            render_draft(self.project, "u1", Mock())
            reset_writer()
            save_on_exit("u1")
            self.assertEqual(writer.call_count, 3)

    def test_comparison_custom_columns_blank_cells_and_excel(self):
        self.assertEqual(list(self.papers), ["item:i1", "item:i2", "paper:3"])
        rows = comparison_rows(self.project, self.papers)
        self.assertEqual(len(rows), 3)
        data = comparison_csv(rows).decode("utf-8-sig")
        table = list(csv.DictReader(io.StringIO(data)))
        self.assertTrue(table[0]["タイトル"].startswith("'="))
        for name, value in (("測定値", "-1.4e-10"), ("単位", "kJ/mol"), ("温度 (K)", "298"),
                            ("根拠ページ", "2"), ("ページ・論文番号", "014505"), ("DOI", "10.1000/sample+")):
            self.assertEqual(table[0][name], value)
            self.assertEqual(table[1][name], "")
        self.assertEqual(table[2]["年"], "")
        self.assertNotIn("not part", data)
        self.assertNotIn("secret.pdf", data)

    def test_roundtrip_owner_and_stale_keys(self):
        data = self.project.model_dump_json().encode()
        self.assertEqual(load_project(data, "u1"), self.project)
        with self.assertRaises(ValueError):
            load_project(data, "u2")
        changed = sample_papers()
        changed[0]["item_id"] = "other"
        self.assertEqual(len(comparison_rows(self.project, active_papers(changed, "u1"))), 2)
        self.assertEqual(self.project.measurements["item:i1"].page, 2)

    def test_reject_invalid_and_oversized_files(self):
        for data in (b'', b'{}', b'[]', b'{' * (MAX_BYTES + 1), b'\xff\xff'):
            with self.assertRaises(ValueError):
                load_project(data, "u1")
        for update in ({"fields": ["DOI"]}, {"fields": ["X", "X"]}, {"selected": ["item:i1"] * 2},
                       {"measurements": {"item:i1": {"page": -1}}}, {"external_url": "malformed"},
                       {"name": "invalid\x00"}, {"measurements": {"item:i1": {"values": {"secret": "x"}}}}):
            with self.assertRaises(ValueError):
                load_project(json.dumps({**self.project.model_dump(), **update}).encode(), "u1")

    def test_notebook_keeps_sources_separate_and_read_only(self):
        self.papers["item:i2"]["notes"] = "private\n--- 引用予定メモ ---\n- p.8 / sample\nfreestanding"
        highlight = dict(id="a", paper_id="1", user_id="u1", annotation_type="highlight", page_number=2,
                         selected_text="a passage", note="comment")
        rows = [highlight, {**highlight, "user_id": "u2", "note": "foreign"},
                dict(id="b", paper_id="2", user_id="u1", annotation_type="drawing", page_number=5,
                     drawing_data={"objects": [{"type": "comment_highlight", "text": "drawing comment"},
                                               {"type": "marker"}]})]
        db = FakeSupabase({"pdf_annotations": rows})
        original = deepcopy(db.tables)
        notes, issues = collect_notes(db, "u1", self.papers)
        self.assertFalse(issues)
        self.assertEqual([(n.paper, n.page) for n in notes], [("item:i1", 2), ("item:i2", None),
                                                             ("item:i2", 5), ("item:i2", 5), ("item:i2", 8)])
        self.assertEqual(notes[0].quote, "a passage")
        self.assertEqual(notes[0].comment, "comment")
        notes[0].observation = "my analysis\nsecond line"
        self.project.notes = notes
        restored = load_project(self.project.model_dump_json().encode(), "u1")
        paragraphs = [p.text for p in Document(io.BytesIO(notebook_docx(restored))).paragraphs]
        self.assertIn("drawing comment", paragraphs)
        for text in ("a passage", "comment", "my analysis\nsecond line", "freestanding"):
            self.assertIn(text, paragraphs)
        self.assertNotIn("private", "\n".join(paragraphs))
        self.assertNotIn("foreign", "\n".join(paragraphs))
        self.assertEqual(db.tables, original)
        self.assertFalse(any(call[1] in ("insert", "update", "delete", "upsert") for call in db.calls))

    def test_saved_scope_replays_filters_and_reports_unreadable(self):
        tree = CollectionTree([dict(id=1, name="Chem"), dict(id=2, name="Group", parent_id=1)])
        links = {1: {("item_id", "i1")}, 2: {("id", "2"), ("id", "3")}}
        tags = {"1": ["A", "B"], "2": ["B", "A"], "3": ["A"]}
        rule = SearchRule(phrase="a   b", tags=["A", "B"], collection="1", year_from=2025, year_to=2026)
        self.project.searches["My rule"] = rule
        rule = load_project(self.project.model_dump_json().encode(), "u1").searches["My rule"]
        before = search_scope(rule, {"item:i1": self.papers["item:i1"]}, tags, tree, links)
        self.assertEqual(list(before), ["1"])
        after = search_scope(rule, self.papers, tags, tree, links)
        self.assertEqual(list(after), ["1", "2"])
        after["1"]["title"] = "A B c"
        after["2"]["title"] = "a c b"
        results = _search(FakeSupabase({"pdf_annotations": []}), "u1", after, "a b", True, {},
                          lambda *args, **kwargs: None, bibliography=True)
        self.assertEqual([h.paper_id for h in results.hits], ["1"])
        self.assertIn("1", results.pdf_issues)
        self.assertNotIn("2", results.pdf_issues)
        with self.assertRaises(ValueError):
            search_scope(rule, self.papers, tags, CollectionTree([]), {})
        with self.assertRaises(ValueError):
            SearchRule(phrase="", year_from=2025, year_to=2022)

    def test_confirmed_edges_direction_ambiguity_and_missing(self):
        self.papers["item:i2"]["doi"] = "10.1000/b"
        self.papers["paper:3"]["doi"] = "https://doi.org/10.1000/B"
        self.papers["paper:3"]["title"] = '"] URL="bad"; <b>'
        refs = [
            Reference(source="item:i2", doi="https://doi.org/10.1000/SAMPLE%2B"),
            Reference(source="item:i2", doi="doi:10.1000/sample+"),
            Reference(source="paper:3", doi="10.1000/sample+"),
            Reference(source="item:i1", doi="10.1000/not-in-library"),
            Reference(source="item:i1", doi="10.1000/b"),
            Reference(source="item:gone", doi="10.1000/b"),
        ]
        links = resolve_references(refs, self.papers)
        self.assertEqual(len(links), 5)
        self.assertEqual(links["item:i2", "10.1000/sample+"], ("登録済み", "item:i1"))
        self.assertEqual(links["item:i1", "10.1000/b"], ("要確認（DOI重複）", None))
        self.assertEqual(links["item:i1", "10.1000/not-in-library"], ("未登録", None))
        self.assertEqual(shared_dois(links), {"10.1000/sample+"})
        dot = graph_dot(links, paper_labels(self.papers))
        self.assertIn("n0 -> n1;", dot)
        self.assertIn("n2 -> n1;", dot)
        self.assertEqual(dot.count(" -> "), 3)
        self.assertNotIn('URL="', dot)
        self.assertEqual(reference_doi("10.1000/s(abc)"), "10.1000/s(abc)")
        for invalid in ("10.1000/../x", "private 10.1000/s", "10.1000/abc\nmore", "javascript:"):
            self.assertFalse(reference_doi(invalid))

    @patch("research_crossref.requests.get")
    def test_reference_request_uses_normalized_public_doi_only(self, get):
        response = Mock(status_code=200)
        get.return_value.__enter__.return_value = response
        response.iter_content.return_value = [json.dumps({"message": {
            "DOI": "10.1000/sample+",
            "reference": [{"DOI": "10.1000/B"}, {"DOI": "10.1000/b"}, {"unstructured": "unknown"}],
        }}).encode()]
        self.assertEqual(reference_candidates("10.1000/sample+"), ["10.1000/b"])
        self.assertEqual(get.call_args.args, ("https://api.crossref.org/works/10.1000/sample%2B",))
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        with self.assertRaises(ValueError):
            reference_candidates("10.1000/other")

    def test_feed_excludes_seen_owned_trash_and_mismatches(self):
        def work(doi, title="Spectral shifts"):
            return {"DOI": doi, "title": [title], "issued": {"date-parts": [[2026]]}, "article-number": "014505",
                    "author": [{"family": "Sato", "given": "Kei"}, {"family": "White", "given": "Anne"}]}

        library = [*self.papers.values(), dict(doi="10.1000/trashed", status=TRASH_STATUS)]
        works = [work("10.1000/sample+"), work("10.1000/trashed"), work("10.1000/new"), work("10.1000/NEW"),
                 work("10.1000/seen"), work("10.1000/no", "Other"), work("10.1000/dup", "B")]
        feed = Feed(mode="キーワード", term="shifts spectral", seen=["10.1000/seen"])
        match = new_candidates(feed, works, library)
        self.assertEqual([x["doi"] for x in match], ["10.1000/new"])
        self.assertEqual(match[0]["import_author_names"], ["Sato, Kei", "White, Anne"])
        self.assertEqual(match[0]["pages"], "014505")
        name = Feed(mode="著者名", term="Anne Sato")
        self.assertFalse(new_candidates(name, works, library))
        name.term = "Kei Sato"
        self.assertEqual(len(new_candidates(name, works, library)), 3)
        shared = Feed(mode="共通の引用先", term="10.1000/new")
        self.assertEqual(new_candidates(shared, works, library), match)

    @patch("research_discovery.crossref_works")
    def test_no_consent_or_external_results_serialized(self, fetch):
        feed = Feed(mode="著者名", term="Sato", days=7)
        self.project.feeds = [feed]
        saved = self.project.model_dump_json()
        self.assertNotIn("consent", saved)
        self.assertNotIn("secret.pdf", saved)
        restored = load_project(saved.encode(), "u1")
        fetch.assert_not_called()
        lookup(restored.feeds[0], date(2026, 6, 8))
        params = fetch.call_args.kwargs["params"]
        self.assertEqual(params["query.author"], "Sato")
        self.assertEqual(params["filter"], "type:journal-article,from-pub-date:2026-06-02,until-pub-date:2026-06-08")
