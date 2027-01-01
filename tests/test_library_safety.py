import ast
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import paper_utils
from streamlit.testing.v1 import AppTest
from test_paper_utils import FakeSupabase


class LibrarySafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse((Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8"))
        names = {"normalize_import_year", "find_import_duplicate_details", "stop_collection_load",
                 "toggle_bulk_selection", "run_bulk_action"}
        functions = [node for node in cls.tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        cls.app = dict(vars(paper_utils), re=re)
        exec(compile(ast.Module(body=functions, type_ignores=[]), "library", "exec"), cls.app)

    def test_import_prioritizes_doi_over_title_and_does_not_match_other_doi(self):
        find = self.app["find_import_duplicate_details"]
        source = {"doi": "10.1000/a", "title": "Paper", "year": 2025}
        different = {**source, "id": "2", "doi": "10.1000/b"}
        self.assertFalse(find(source, [different]))
        no_doi = {**source, "id": "1", "doi": ""}
        exact = {**source, "id": "3", "doi": "https://doi.org/10.1000/A"}
        self.assertEqual(find(source, [no_doi, exact])["existing_id"], "3")
        self.assertEqual(find(source, [no_doi, {**no_doi, "id": "4"}])["existing_id"], "")
        self.assertEqual(find(source, [exact, {**exact, "id": "5"}])["existing_id"], "")

    def test_bulk_actions_stop_at_first_failure_and_report_count(self):
        st = self.app["st"] = Mock(session_state={})
        clear = self.app["clear_library_caches"] = Mock()
        self.app["logger"] = Mock()
        write = Mock(side_effect=[None, RuntimeError("not saved")])
        self.app["run_bulk_action"](["1", "2", "3"], write, "タグの追加")
        self.assertEqual(write.call_count, 2)
        self.assertIn("1/3", st.session_state["post_action_warning"])
        self.assertNotIn("post_action_success", st.session_state)
        clear.assert_called_once()
        st.rerun.assert_called_once()

    def test_collection_failure_stops_and_does_not_offer_all_library(self):
        st = self.app["st"] = Mock()
        st.button.return_value = False
        self.app["stop_collection_load"]()
        st.error.assert_called_once()
        st.stop.assert_called_once()

    def test_bulk_selection_toggles_by_id_and_all_views_share_delete_control(self):
        st = self.app["st"] = Mock(session_state={})
        for record_id in ["a", "b", "a"]:
            self.app["toggle_bulk_selection"](record_id)
        self.assertEqual(st.session_state["list_bulk_selection"], ["b"])
        views = {
            kw.value.value for call in ast.walk(self.tree)
            if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "render_paper_delete_control"
            for kw in call.keywords if kw.arg == "key_prefix"
        }
        self.assertTrue({"list_card", "list_pane_edit"} <= views)
        self.assertGreaterEqual(len(views), 3)

    def run_library(self, menu, view="3ペイン", requested_item=None, *, notes="", collections=()):
        rows = [
            {"id": f"p{i}", "item_id": f"00000000-0000-4000-8000-00000000000{i}",
             "user_id": self.id() + menu + view, "title": f"Study {i}", "year": 2026, "authors": "Alice",
             "journal": "Journal", "display_order": i, "status": "未読", "doi": f"10.1234/test{i}",
             "notes": notes, "url": "", "volume": "5", "issue": "1", "pages": "014505", "publisher": "P",
             "pdf_path": None, "supporting_path": None}
            for i in (1, 2)
        ]
        db = FakeSupabase({"paper_items_view": rows, "collections": list(collections)})
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15)
        app.secrets["SUPABASE_URL"] = "https://example.invalid"
        app.secrets["SUPABASE_KEY"] = "test"
        app.session_state["user_id"] = rows[0]["user_id"]
        app.session_state["active_menu"] = menu
        app.session_state["list_view_mode"] = view
        if requested_item:
            app.query_params["item"] = requested_item
        client = patch("auth_utils.build_supabase_client", return_value=db)
        download = patch("requests.get", return_value=SimpleNamespace(
            content=b'{"version":"0.3.0"}', raise_for_status=lambda: None,
        ))
        for mock in (client, download):
            mock.start()
            self.addCleanup(mock.stop)
        app.run()
        self.assertFalse(app.exception)
        return app, db

    def test_extension_link_selects_owned_item_not_first_paper(self):
        app, _ = self.run_library("追加", requested_item="00000000-0000-4000-8000-000000000002")
        self.assertEqual(app.session_state["active_menu"], "詳細")
        self.assertEqual(app.session_state["detail_selected_paper_id"], "p2")
        self.assertNotIn("item", app.query_params)

    def test_word_setup_is_available_before_first_sync_and_does_not_write_to_library(self):
        app, db = self.run_library("文書引用")
        self.assertFalse(app.get("download_button"))
        app.button(key="documents_word_setup").click().run()
        self.assertFalse(app.exception)
        self.assertEqual([tab.label for tab in app.tabs], ["Windows", "Mac", "Web版"])
        self.assertEqual(len(app.get("download_button")), 1)
        self.assertFalse(any(c[1] in {"insert", "upsert", "update", "delete"} for c in db.calls))

    def test_word_checks_filter_missing_citations_and_allow_same_named_documents(self):
        app, db = self.run_library("文書引用")
        user_id = app.session_state["user_id"]
        db.tables["documents"] = [dict(id=i, user_id=user_id, title="Example", updated_at="2026-01-01")
                                  for i in ("a", "b")]
        db.tables["document_citations"] = [
            dict(id="c1", document_id="a", sort_order=1, context_text="Passage", rendered_text="1)",
                 citation_items=[{"paperId": db.tables["paper_items_view"][0]["item_id"]}]),
            dict(id="c2", document_id="a", sort_order=2, context_text="", rendered_text="2)",
                 citation_items=[{"paperId": "missing"}]),
        ]
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Study 1" in w.value for w in app.text))
        self.assertEqual(len(app.selectbox(key="word_selected_document").options), 2)
        app.selectbox(key="word_issues_a").select("引用先不明").run()
        self.assertFalse(app.exception)
        self.assertFalse(any("Study 1" in w.value for w in app.text))
        self.assertTrue(any("引用先不明" in w.value for w in app.caption))
        app.selectbox(key="word_selected_document").select("b").run()
        self.assertFalse(app.exception)
        self.assertTrue(any("同期済みの引用がありません" in w.value for w in app.markdown))
        self.assertFalse(any(c[1] in {"insert", "upsert", "update", "delete"} for c in db.calls))

    def test_word_setup_preserves_add_draft_and_needs_no_network_download(self):
        app, _ = self.run_library("追加")
        app.text_input(key="add_paper_0_title").input("Unfinished draft")
        with patch("requests.get") as get:
            app.button(key="sidebar_word_setup").click().run()
            get.assert_not_called()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key="add_paper_0_title").value, "Unfinished draft")
        self.assertEqual(len(app.get("download_button")), 1)

    def test_add_clears_doi_metadata_both_files_and_notes_only_on_success(self):
        app, _ = self.run_library("追加")
        data = {"title": ["Study X"], "author": [{"given": "Kei", "family": "Sato"}],
                "container-title": ["Journal"], "issued": {"date-parts": [[2026]]},
                "volume": "12", "issue": "3", "article-number": "00123", "publisher": "Press"}
        app.session_state["unrelated"] = "keep"
        app.text_input(key="add_paper_0_doi").input("https://doi.org/10.1234/new")
        app.text_input(key="add_paper_0_url").input("https://example.org/paper")
        app.text_input(key="add_paper_0_tags").input("tag1, tag2")
        app.selectbox(key="add_paper_0_status").select("読了")
        app.text_area(key="add_paper_0_notes").input("first\nsecond")
        app.file_uploader(key="add_paper_0_pdf").set_value(("first.pdf", b"%PDF-", "application/pdf"))
        app.file_uploader(key="add_paper_0_supporting").set_value(("data.csv", b"col\n1", "text/csv"))
        with patch("requests.get") as get:
            get.return_value.json.return_value = {"message": data}
            app.button(key="add_paper_0_fetch_doi").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key="add_paper_0_title").value, "Study X")
        self.assertEqual(app.number_input(key="add_paper_0_year").value, 2026)
        self.assertEqual(app.text_input(key="add_paper_0_pages").value, "00123")
        with (patch("paper_utils.upload_pdf_to_storage", return_value="first.pdf"),
              patch("paper_utils.upload_supporting_file_to_storage", return_value="data.csv"),
              patch("paper_utils.save_tags_for_item") as tags,
              patch("paper_utils.create_user_paper", return_value={"item_id": "new", "id": "new"}) as create):
            app.button(key="add_paper_0_submit").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("文献を追加しました" in m.value for m in app.success))
            self.assertEqual(create.call_args.args[2:12], (
                "Study X", "Kei Sato", "Journal", 2026, "10.1234/new", "https://example.org/paper",
                "first.pdf", "data.csv", "読了", "first\nsecond",
            ))
            self.assertEqual(tags.call_args.args[2:], ("new", "tag1, tag2"))
            self.assertTrue(all(not w.value for w in app.text_input if w.key.startswith("add_paper_1_")))
            self.assertIsNone(app.number_input(key="add_paper_1_year").value)
            self.assertFalse(app.text_area(key="add_paper_1_notes").value)
            self.assertEqual(app.selectbox(key="add_paper_1_status").value, "未読")
            self.assertIsNone(app.file_uploader(key="add_paper_1_pdf").value)
            self.assertIsNone(app.file_uploader(key="add_paper_1_supporting").value)
            self.assertEqual(app.session_state["unrelated"], "keep")
            app.text_input(key="add_paper_1_title").input("Second")
            app.button(key="add_paper_1_submit").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(create.call_count, 2)
            self.assertEqual(create.call_args.args[2:12], ("Second", "", "", None, "", "", None, None, "未読", ""))

    def test_add_url_metadata_and_partial_tag_failure_do_not_prompt_another_insert(self):
        app, _ = self.run_library("追加")
        app.text_input(key="add_paper_0_url").input("example.org/10.1234/new")
        with (patch("socket.getaddrinfo", return_value=[(None, None, None, None, ("8.8.8.8", 443))]),
              patch("requests.get") as get):
            get.return_value.json.return_value = {"message": {"title": ["From URL"]}}
            app.button(key="add_paper_0_fetch_url").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key="add_paper_0_title").value, "From URL")
        self.assertEqual(app.text_input(key="add_paper_0_doi").value, "10.1234/new")
        self.assertEqual(app.text_input(key="add_paper_0_url").value, "https://example.org/10.1234/new")
        self.assertIsNone(app.number_input(key="add_paper_0_year").value)
        app.text_input(key="add_paper_0_tags").input("tag")
        with (patch("paper_utils.create_user_paper", return_value={"item_id": None, "id": 3}) as create,
              patch("paper_utils.save_tags_for_paper", side_effect=RuntimeError("fake tag failure")),
              self.assertLogs(level="ERROR")):
            app.button(key="add_paper_0_submit").click().run()
        create.assert_called_once()
        self.assertFalse(app.exception)
        self.assertTrue(app.success)
        self.assertTrue(any("タグを保存できませんでした" in m.value for m in app.warning))
        for field in ("title", "doi", "url", "tags"):
            self.assertEqual(app.text_input(key=f"add_paper_1_{field}").value, "")

    def test_add_failed_lookup_does_not_erase_typed_fields(self):
        app, _ = self.run_library("追加")
        app.text_input(key="add_paper_0_title").input("Typed title")
        app.text_input(key="add_paper_0_doi").input("10.1000/test")
        app.number_input(key="add_paper_0_year").set_value(2021)
        with patch("requests.get") as get:
            get.return_value.json.return_value = {"message": {}}
            app.button(key="add_paper_0_fetch_doi").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.error)
            self.assertEqual(app.text_input(key="add_paper_0_title").value, "Typed title")
            get.return_value.json.return_value = {"message": {"title": ["New title"]}}
            app.button(key="add_paper_0_fetch_doi").click().run()
            self.assertEqual(app.text_input(key="add_paper_0_title").value, "New title")
            self.assertEqual(app.number_input(key="add_paper_0_year").value, 2021)

    def test_add_duplicate_or_failure_preserves_draft(self):
        app, _ = self.run_library("追加")
        app.text_input(key="add_paper_0_title").input("Keep me")
        app.text_input(key="add_paper_0_doi").input("10.1234/test1")
        app.text_area(key="add_paper_0_notes").input("Memo")
        with patch("paper_utils.create_user_paper", side_effect=RuntimeError("fake failure")) as create:
            app.button(key="add_paper_0_submit").click().run()
            create.assert_not_called()
            self.assertTrue(any("すでに登録" in m.value for m in app.warning))
            app.text_input(key="add_paper_0_doi").input("")
            with self.assertLogs(level="ERROR"):
                app.button(key="add_paper_0_submit").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.error)
            self.assertEqual(app.text_input(key="add_paper_0_title").value, "Keep me")
            self.assertEqual(app.text_area(key="add_paper_0_notes").value, "Memo")

    def test_add_to_nested_collections_and_keep_only_on_request(self):
        owner = self.id() + "追加3ペイン"
        app, db = self.run_library("追加", collections=[
            {"id": "a", "name": "原稿", "user_id": owner},
            {"id": "b", "name": "序論", "parent_id": "a", "user_id": owner},
            {"id": "c", "name": "private", "user_id": "other"},
        ])
        choices = app.multiselect(key="add_paper_0_collections")
        self.assertEqual(choices.options, ["原稿", "原稿 / 序論"])
        choices.set_value(["a", "b"])
        app.checkbox(key="add_keep_destinations").check()
        app.text_input(key="add_paper_0_title").input("Test")
        with patch("paper_utils.create_user_paper", side_effect=[
            {"item_id": "new1", "id": "new1", "updated_at": "t1"},
            {"item_id": "new2", "id": "new2", "updated_at": "t2"},
        ]) as create:
            app.button(key="add_paper_0_submit").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.multiselect(key="add_paper_1_collections").value, ["a", "b"])
            self.assertEqual(app.text_input(key="add_paper_1_title").value, "")
            app.checkbox(key="add_keep_destinations").uncheck()
            app.text_input(key="add_paper_1_title").input("Test 2")
            app.button(key="add_paper_1_submit").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(create.call_count, 2)
        self.assertEqual(app.multiselect(key="add_paper_2_collections").value, [])
        self.assertEqual([c[2] for c in db.calls if c[:2] == ("collection_items", "insert")], [
            {"item_id": item, "collection_id": dest} for item in ("new1", "new2") for dest in ("a", "b")
        ])
        self.assertFalse(any(c[1] == "delete" for c in db.calls))
        self.assertEqual(app.session_state["last_added_paper"]["paper"]["item_id"], "new2")

    def test_add_checks_title_before_upload_and_rechecks_all_matches_on_confirmation(self):
        app, db = self.run_library("追加")
        app.text_input(key="add_paper_0_title").input("ＳＴＵＤＹ 1")
        app.file_uploader(key="add_paper_0_pdf").set_value(("first.pdf", b"%PDF-", "application/pdf"))
        with (patch("paper_utils.create_user_paper", return_value={"id": 9}) as create,
              patch("paper_utils.upload_pdf_to_storage", return_value="file.pdf") as upload):
            app.button(key="add_paper_0_submit").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("同じタイトル" in m.value for m in app.warning))
            self.assertEqual(app.file_uploader(key="add_paper_0_pdf").value.name, "first.pdf")
            db.tables["paper_items_view"].append({**db.tables["paper_items_view"][0], "id": "p3"})
            app.button(key="add_paper_0_confirm_match").click().run()
            self.assertTrue(any("2件" in m.value for m in app.warning))
            upload.assert_not_called()
            create.assert_not_called()
            app.button(key="add_paper_0_confirm_match").click().run()
            self.assertFalse(app.exception)
            create.assert_called_once()
            upload.assert_called_once()
            self.assertNotIn("add_match_review", app.session_state)

    def test_add_never_overrides_doi_in_trash_and_clears_review_on_edit(self):
        app, db = self.run_library("追加")
        db.tables["paper_items_view"][0]["status"] = paper_utils.TRASH_STATUS
        with patch("paper_utils.create_user_paper") as create:
            app.text_input(key="add_paper_0_doi").input("https://doi.org/10.1234/TEST1")
            app.button(key="add_paper_0_submit").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("ゴミ箱" in m.value for m in app.warning))
            self.assertNotIn("add_paper_0_confirm_match", [b.key for b in app.button])
            app.text_input(key="add_paper_0_doi").input("10.1234/another").run()
            self.assertNotIn("add_match_review", app.session_state)
            self.assertFalse(app.button(key="add_paper_0_submit").disabled)
            create.assert_not_called()

    def test_add_refuses_missing_collection_or_incomplete_duplicate_check_before_upload(self):
        app, db = self.run_library("追加", collections=[
            {"id": "gone", "name": "A", "user_id": self.id() + "追加3ペイン"},
        ])
        app.multiselect(key="add_paper_0_collections").set_value(["gone"])
        app.text_input(key="add_paper_0_title").input("Keep")
        app.file_uploader(key="add_paper_0_pdf").set_value(("first.pdf", b"%PDF-", "application/pdf"))
        db.tables["collections"] = []
        with (patch("paper_utils.create_user_paper") as create,
              patch("paper_utils.upload_pdf_to_storage") as upload):
            app.button(key="add_paper_0_submit").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("追加先" in m.value for m in app.error))
            db.failures["paper_items_view"] = RuntimeError("unavailable")
            with self.assertLogs(level="ERROR"):
                app.multiselect(key="add_paper_0_collections").set_value([])
                app.button(key="add_paper_0_submit").click().run()
            self.assertTrue(any("重複" in m.value for m in app.error))
            self.assertEqual(app.text_input(key="add_paper_0_title").value, "Keep")
            upload.assert_not_called()
            create.assert_not_called()

    def test_add_undo_only_moves_new_record_to_trash_and_preserves_next_draft(self):
        app, db = self.run_library("追加")
        owner = app.session_state["user_id"]
        paper = {"item_id": "new", "id": "new", "updated_at": "t1"}
        db.tables["items"] = [{"user_id": owner, "id": "new", "updated_at": "t1",
                               "extra": {"legacy_status": "読了", "source": "test"}}]
        app.text_input(key="add_paper_0_title").input("First")
        with patch("paper_utils.create_user_paper", return_value=paper):
            app.button(key="add_paper_0_submit").click().run()
        app.text_input(key="add_paper_1_title").input("Next draft")
        app.button(key="add_paper_1_undo").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key="add_paper_1_title").value, "Next draft")
        self.assertTrue(any("復元" in m.value for m in app.success))
        self.assertNotIn("last_added_paper", app.session_state)
        self.assertFalse(any(c[1] == "delete" for c in db.calls))
        updates = [c[2]["extra"] for c in db.calls if c[:2] == ("items", "update")]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["legacy_status"], paper_utils.TRASH_STATUS)
        self.assertEqual(updates[0]["source"], "test")
        self.assertEqual(updates[0]["bunken_trash"]["status"], "読了")
        self.assertIn(("items", "eq", "updated_at", "t1"), db.calls)

    def test_add_undo_stops_on_conflict_or_word_citation(self):
        app, db = self.run_library("追加")
        owner = app.session_state["user_id"]
        paper = {"item_id": "new", "id": "new", "updated_at": "t1"}
        app.text_input(key="add_paper_0_title").input("First")
        with patch("paper_utils.create_user_paper", return_value=paper):
            app.button(key="add_paper_0_submit").click().run()
        db.tables["items"] = [{"user_id": owner, "id": "new", "updated_at": "t2"}]
        app.button(key="add_paper_1_undo").click().run()
        self.assertTrue(any("変更" in m.value for m in app.warning))
        db.tables["items"][0]["updated_at"] = "t1"
        db.tables["documents"] = [{"id": "doc", "user_id": owner}]
        db.tables["document_citations"] = [{"document_id": "doc", "citation_items": [{"paperId": "new"}]}]
        app.button(key="add_paper_1_undo").click().run()
        self.assertTrue(any("Word" in m.value for m in app.warning))
        self.assertFalse(any(c[1] in ("delete", "update") for c in db.calls))

    def test_add_partial_save_identifies_failed_parts_and_retains_undo_not_duplicate_submit(self):
        app, _ = self.run_library("追加", collections=[
            {"id": "a", "name": "A", "user_id": self.id() + "追加3ペイン"},
        ])
        app.multiselect(key="add_paper_0_collections").set_value(["a"])
        app.text_input(key="add_paper_0_title").input("Partial")
        app.text_input(key="add_paper_0_tags").input("tag")
        partial = paper_utils.PartialPaperCreation({"id": "new", "item_id": "new", "updated_at": "t1"}, ["著者"])
        with (patch("paper_utils.create_user_paper", side_effect=partial) as create,
              patch("paper_utils.save_tags_for_item") as tags,
              patch("paper_utils.set_paper_collections", side_effect=RuntimeError("not saved")),
              self.assertLogs(level="ERROR")):
            app.button(key="add_paper_0_submit").click().run()
        self.assertFalse(app.exception)
        create.assert_called_once()
        tags.assert_called_once()
        self.assertTrue(any("著者・追加先コレクション" in m.value for m in app.warning))
        self.assertEqual(app.text_input(key="add_paper_1_title").value, "")
        self.assertIn("add_paper_1_undo", [b.key for b in app.button])

    def test_add_opens_received_record_and_navigation_expires_undo(self):
        app, db = self.run_library("追加")
        existing = db.tables["paper_items_view"][1]
        new_paper = {"id": existing["id"], "item_id": existing["item_id"], "updated_at": "t2"}
        app.text_input(key="add_paper_0_title").input("New paper")
        with patch("paper_utils.create_user_paper", return_value=new_paper):
            app.button(key="add_paper_0_submit").click().run()
        app.button(key="add_paper_1_view").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["active_menu"], "詳細")
        self.assertEqual(app.session_state["detail_selected_paper_id"], "p2")
        self.assertNotIn("last_added_paper", app.session_state)

    def test_import_preserves_invalid_doi_lines_without_sending_them_to_crossref(self):
        app, _ = self.run_library("インポート")
        text = "https://doi.org/10.1234/new%2B\nInvalid line"
        with (patch("requests.get") as get, patch("paper_utils.create_user_paper",
                                                   return_value={"id": "new", "item_id": "new"}) as create):
            get.return_value.json.return_value = {"message": {"title": ["New"]}}
            app.text_area(key="import_doi_text").input(text).run()
            app.button(key="import_doi_apply").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_area(key="import_doi_text").value, text)
        self.assertTrue(any("読めない行" in w.value for w in app.warning))
        create.assert_called_once()
        self.assertEqual(create.call_args.args[6], "10.1234/new+")
        self.assertEqual({c.args[0] for c in get.call_args_list}, {"https://api.crossref.org/works/10.1234/new+"})

    def test_import_only_retries_failed_dois_across_tabs_and_keeps_drafts(self):
        app, db = self.run_library("インポート")
        values = "10.1234/new+\nhttps://doi.org/10.1234/New%2B\n10.1234/busy"
        good = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"message": {"title": ["New"]}})
        with (patch("requests.get") as get,
              patch("library_import.extract_doi_from_pdf_bytes", return_value="10.1234/BUSY") as extract,
              patch("library_import.extract_title_from_pdf_bytes", return_value="Local title")):
            # Use an invalid JSON body, independently of the transport.
            get.side_effect = [good, SimpleNamespace(raise_for_status=lambda: None, json=Mock(side_effect=ValueError)), good]
            app.text_area(key="import_doi_text").input(values).run()
            self.assertFalse(app.exception)
            self.assertEqual(get.call_count, 2)
            self.assertTrue(any("重複入力 1件" in w.value for w in app.caption))
            app.text_input(key="import_doi_tags").input("important")
            app.file_uploader(key="import_pdf_files").set_value([("a.pdf", b"%PDF-test", "application/pdf")]).run()
            self.assertFalse(app.exception)
            self.assertEqual(get.call_count, 2)
            app.button(key="import_doi_retry").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(get.call_count, 3)
            self.assertEqual(get.call_args_list[1].args, get.call_args_list[2].args)
            self.assertFalse(any(b.label == "失敗したDOIだけ再取得" for b in app.button))
            self.assertEqual(app.text_input(key="import_doi_tags").value, "important")
            self.assertEqual(app.text_area(key="import_doi_text").value, values)
            extract.assert_called_once_with(b"%PDF-test")
            self.assertFalse(any(c[1] in {"insert", "upsert", "update", "delete"} for c in db.calls))

    def test_import_preserves_crossref_author_groups_and_article_numbers(self):
        app, _ = self.run_library("インポート")
        message = {
            "title": ["<i>Polymer</i> study"], "DOI": "10.1234/NEW+",
            "author": [{"given": "Kevin E.", "family": "Riley"},
                       {"given": "Leonardo", "family": "Lo Presti"}],
            "container-title": ["Sample Journal"], "published-print": {"date-parts": [[2025]]},
            "article-number": "014505", "page": "nan",
        }
        with (patch("requests.get") as get, patch("paper_utils.create_user_paper",
                                                   return_value={"id": "new", "item_id": "new"}) as create):
            get.return_value.json.return_value = {"message": message}
            app.text_area(key="import_doi_text").input("10.1234/new+").run()
            app.button(key="import_doi_apply").click().run()
        self.assertFalse(app.exception)
        get.assert_called_once()
        create.assert_called_once()
        self.assertEqual(create.call_args.args[2:7], (
            "Polymer study", ["Riley, Kevin E.", "Lo Presti, Leonardo"], "Sample Journal", 2025, "10.1234/new+",
        ))
        self.assertEqual(create.call_args.args[15], "014505")

    def test_import_retry_does_not_apply_original_metadata_to_edited_doi(self):
        from library_import import keep_preview_edits

        state = {"editors": {}}
        rows = [{"doi": "10.1234/old"}]
        row = {field: "" for field in ("タイトル", "著者", "雑誌", "年", "URL", "巻", "号", "ページ", "出版社",
                                       "判定", "既存ID")}
        row.update(DOI=rows[0]["doi"], 重複時の処理="追加", 取得状況="タイムアウト")
        keep_preview_edits(state, "doi", rows, [row], "editor")
        edited = {"DOI": "10.1234/new", "タイトル": "Manual"}
        with patch("library_import.st.session_state", {"editor": {"edited_rows": {0: edited}}}):
            received = {**row, "タイトル": "Old", "著者": "Not mine", "年": 2025, "取得状況": "OK"}
            saved = keep_preview_edits(state, "doi", rows, [received], "editor")[0]
            self.assertEqual((saved["DOI"], saved["タイトル"]), ("10.1234/new", "Manual"))
            self.assertEqual((saved["著者"], saved["年"]), ("", ""))
            self.assertIn("DOI変更済み", saved["取得状況"])

    def test_import_rechecks_before_writing_when_a_duplicate_arrives_during_preview(self):
        app, db = self.run_library("インポート")
        app.text_area(key="import_ris_text").input("TY  - JOUR\nTI  - New\nDO  - 10.1234/new\nER  -").run()
        self.assertFalse(app.exception)
        db.tables["paper_items_view"].append({**db.tables["paper_items_view"][0], "id": "another", "doi": "10.1234/NEW"})
        with patch("paper_utils.create_user_paper") as create:
            app.button(key="import_ris_apply").click().run()
        create.assert_not_called()
        self.assertFalse(app.exception)
        self.assertTrue(any("スキップ 1件" in m.value for m in app.success))
        self.assertIn("10.1234/new", app.text_area(key="import_ris_text").value)

    def test_reauthentication_does_not_share_research_or_imports_between_accounts(self):
        app, _ = self.run_library("研究")
        app.session_state["research_import"] = [{"title": "private"}]
        app.session_state["_import_lookup"] = {"owner": app.session_state["user_id"]}
        self.assertIn("research_project", app.session_state)
        app.session_state["user_id"] = "other"
        app.session_state["email"] = "other@example.invalid"
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["user_id"], "other")
        self.assertEqual(app.session_state["email"], "other@example.invalid")
        self.assertEqual(app.session_state["active_menu"], "追加")
        for key in ("research_project", "research_import", "_import_lookup", "_draft_writer"):
            self.assertNotIn(key, app.session_state)

    def test_sidebar_and_mobile_navigation_share_the_current_view(self):
        app, _ = self.run_library("一覧")
        for key, view in (("mobile_view", "研究"), ("sidebar_view", "追加"),
                          ("sidebar_view", "文書引用"), ("mobile_view", "一覧")):
            app.selectbox(key=key).select(view).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["active_menu"], view)
            self.assertEqual(app.selectbox(key="mobile_view").value, view)
            self.assertEqual(app.selectbox(key="sidebar_view").value, view)

    def test_import_clears_only_the_processed_input_and_preserves_other_tabs(self):
        app, _ = self.run_library("インポート")
        bib = "@article{first, title={First Title}, year={2023}}"
        ris = "TY  - JOUR\nTI  - Example\nPY  - 2023\nER  -"
        app.text_area(key="import_bibtex_text").input(bib)
        app.text_area(key="import_ris_text").input(ris)
        app.file_uploader(key="import_ris_file").set_value((
            "paper.ris", ris.replace("Example", "From file").encode(), "text/plain",
        )).run()
        self.assertFalse(app.exception)
        with patch("paper_utils.create_user_paper", return_value={"id": "new", "item_id": "new"}) as create:
            app.button(key="import_ris_apply").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(create.call_args.args[2], "From file")
            self.assertEqual(app.text_area(key="import_ris_text").value, ris)
            self.assertIsNone(app.file_uploader(key="import_ris_file_1").value)
            self.assertEqual(app.text_area(key="import_bibtex_text").value, bib)
            app.button(key="import_bibtex_apply").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(create.call_args.args[2], "First Title")
            self.assertEqual(app.text_area(key="import_bibtex_text_1").value, "")
            self.assertEqual(app.text_area(key="import_ris_text").value, ris)
            self.assertEqual(create.call_count, 2)

    def test_import_retry_never_resubmits_successful_rows(self):
        app, _ = self.run_library("インポート")
        text = "TY  - JOUR\nTI  - First\nER  -\nTY  - JOUR\nTI  - Second\nER  -"
        app.text_area(key="import_ris_text").input(text).run()
        with patch("paper_utils.create_user_paper", side_effect=[{}, TimeoutError(), {}]) as create:
            with self.assertLogs(level="ERROR"):
                app.button(key="import_ris_apply").click().run()
            self.assertFalse(app.exception)
            app.button(key="import_ris_retry_save").click().run()
            self.assertFalse(app.exception)
        self.assertEqual([call.args[2] for call in create.call_args_list], ["First", "Second", "Second"])
        self.assertFalse(any(b.key == "import_ris_retry_save" for b in app.button))

    def test_import_preserves_unfinished_rows_and_warns_on_partial_save(self):
        app, _ = self.run_library("インポート")
        text = "TY  - JOUR\nTI  - Study 1\nDO  - 10.1234/test1\nER  -\nTY  - JOUR\nTI  - New\nER  -"
        app.text_area(key="import_ris_text").input(text).run()
        partial = paper_utils.PartialPaperCreation({"id": "new", "item_id": "new"}, ["著者"])
        with (patch("paper_utils.create_user_paper", side_effect=partial) as create,
              self.assertLogs(level="ERROR")):
            app.button(key="import_ris_apply").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_area(key="import_ris_text").value, text)
        self.assertTrue(any("追加済み" in m.value and "2行目（著者）" in m.value for m in app.warning))
        self.assertTrue(any("スキップ 1件" in m.value for m in app.success))
        create.assert_called_once()

    def test_reading_workflow_keeps_saved_summary_when_editing_citation_notes(self):
        reading = "My notes\n\n--- Gemini要約 ---\nPrevious summary\nSecond line"
        original = f"Base\n\n--- 読書メモ ---\n{reading}\n\n--- 引用予定メモ ---\nOld"
        app, db = self.run_library("詳細", notes=original)
        db.tables["items"] = [
            {"id": row["item_id"], "user_id": row["user_id"], "abstract_note": original}
            for row in db.tables["paper_items_view"]
        ]
        app.session_state["detail_section"] = "読書"
        app.run()
        self.assertFalse(app.exception)
        reading_tab = next(tab for tab in app.tabs if tab.label == "読書")
        self.assertEqual([tab.label for tab in reading_tab.tabs], ["読書", "ステータス", "基本・読書メモ", "引用予定"])
        fields = {area.label: area for area in app.text_area}
        self.assertEqual(fields["PDF読書メモ"].value, reading)
        fields["引用予定メモ"].input("Updated")
        # AppTest doesn't resend the selected state of lazy tabs on a button click.
        app.session_state["detail_section"] = "読書"
        next(b for b in app.button if b.label == "読書メモを保存").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("読書メモを保存しました" in message.value for message in app.success))
        updates = [call[2] for call in db.calls if call[:2] == ("items", "update")]
        self.assertEqual([update["abstract_note"] for update in updates], [original.replace("Old", "Updated")])

    def test_search_reset_recovers_empty_view_and_refreshes_edited_text(self):
        app, db = self.run_library("一覧")
        app.selectbox(key="list_status_filter").select("未読").run()
        app.text_input(key="list_keyword").input("２０２６　Ａｌｉｃｅ Study 1").run()
        self.assertEqual([b.key for b in app.button if b.key and b.key.startswith("list_pane_open_card")],
                         ["list_pane_open_card_p1"])
        app.button(key="list_clear_keyword").click().run()
        self.assertEqual(app.text_input(key="list_keyword").value, "")
        self.assertEqual(app.selectbox(key="list_status_filter").value, "未読")
        app.text_input(key="list_keyword").input("更新された文献").run()
        self.assertTrue(any("該当する文献" in msg.value for msg in app.info))
        db.tables["paper_items_view"][1]["title"] = "更新された文献"
        app.button(key="refresh_list").click().run()
        self.assertFalse(app.exception)
        self.assertIsNotNone(app.button(key="list_pane_open_card_p2"))
        app.selectbox(key="list_attachment_filter").select("PDFあり").run()
        app.button(key="list_reset_filters").click().run()
        self.assertFalse(app.exception)
        for key in ("list_status_filter", "list_attachment_filter", "list_smart_filter"):
            self.assertEqual(app.selectbox(key=key).value, "")
        self.assertEqual(app.text_input(key="list_keyword").value, "")
        self.assertIsNotNone(app.button(key="list_pane_open_card_p1"))
        self.assertFalse(any(c[1] in ("insert", "update", "delete") for c in db.calls))

    def test_return_from_detail_keeps_search_scope_and_view(self):
        app, _ = self.run_library("一覧", "カード")
        app.text_input(key="list_keyword").input("Study 1").run()
        app.selectbox(key="list_status_filter").select("未読").run()
        app.selectbox(key="list_sort").select("タイトル").run()
        app.button(key="detail_p1").click().run()
        self.assertEqual(app.session_state["active_menu"], "詳細")
        app.button(key="detail_back_to_list").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key="list_keyword").value, "Study 1")
        self.assertEqual(app.selectbox(key="list_status_filter").value, "未読")
        self.assertEqual(app.selectbox(key="list_sort").value, "タイトル")
        self.assertEqual(app.session_state["list_view_mode"], "カード")
        self.assertIsNotNone(app.button(key="detail_p1"))
        self.assertFalse(any(b.key == "detail_p2" for b in app.button))

    def test_card_page_changes_only_visible_cards_and_resets_on_search(self):
        app, db = self.run_library("一覧", "カード")
        rows = db.tables["paper_items_view"]
        rows.extend(dict(rows[0], id=f"p{i}", item_id=None, title=f"Record {i}", display_order=i)
                    for i in range(3, 23))
        app.button(key="refresh_list").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len([b for b in app.button if (b.key or "").startswith("detail_")]), 20)
        self.assertFalse(any(widget.key == "list_bulk_selection" for widget in app.multiselect))
        app.session_state["list_tools"] = True
        app.run()
        self.assertEqual(len(app.multiselect(key="list_bulk_selection").options), 22)
        app.button(key="list_card_next").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.button(key="list_card_next").disabled)
        app.button(key="detail_p1").click().run()
        app.button(key="detail_back_to_list").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="list_card_page").value, 20)
        self.assertIsNotNone(app.button(key="detail_p1"))
        app.text_input(key="list_keyword").input("2026").run()
        self.assertFalse(app.exception)
        self.assertTrue(app.button(key="list_card_prev").disabled)
        self.assertIsNotNone(app.button(key="detail_p22"))

    def test_pane_crosses_page_boundaries_in_both_directions(self):
        app, db = self.run_library("一覧")
        rows = db.tables["paper_items_view"]
        rows.extend(dict(rows[0], id=f"p{i}", item_id=None, title=f"Record {i}", display_order=i)
                    for i in range(3, 42))
        app.button(key="refresh_list").click().run()
        app.button(key="list_pane_open_card_p2").click().run()
        app.button(key="list_pane_next_paper").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="list_pane_page").value, 40)
        self.assertIsNotNone(app.button(key="list_pane_open_card_p1"))
        app.button(key="list_pane_prev_paper").click().run()
        self.assertEqual(app.selectbox(key="list_pane_page").value, 0)
        self.assertEqual(app.session_state["list_selected_paper_id"], "p2")
        app.selectbox(key="list_pane_page").select(40).run()
        self.assertEqual(app.session_state["list_selected_paper_id"], "p1")

    def test_pane_multiselect_and_filter_scope(self):
        app, _ = self.run_library("一覧")
        for key in ["p1", "p2"]:
            app.button(key="list_pane_bulk_select_" + key).click().run()
            self.assertFalse(app.exception)
        self.assertEqual(set(app.session_state["list_bulk_selection"]), {"p1", "p2"})
        app.session_state["list_tools"] = True
        app.run()
        self.assertEqual(set(app.multiselect(key="list_bulk_selection").value), {"p1", "p2"})
        app.session_state["list_tools"] = False
        app.run()
        self.assertEqual(set(app.session_state["list_bulk_selection"]), {"p1", "p2"})
        app.text_input(key="list_keyword").input("Study 1").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["list_bulk_selection"], ["p1"])

    def test_research_from_bulk_selection_keeps_last_edit_without_writes(self):
        app, db = self.run_library("一覧")
        for key in ("p1", "p2"):
            app.button(key="list_pane_bulk_select_" + key).click().run()
        app.button(key="compare_selection").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["active_menu"], "研究")
        project = app.session_state["research_project"]
        self.assertEqual(len(project.selected), 2)
        self.assertEqual([t.label for t in app.tabs], ["論文比較", "研究ノート", "保存検索", "引用マップ", "新着・関連"])
        next(widget for widget in app.text_input if widget.label == "測定値").input("-12.4")
        app.session_state["study_1_section"] = "研究ノート"
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(project.measurements[project.selected[0]].values, {"測定値": "-12.4"})
        self.assertFalse(any(call[1] in ("update", "insert", "upsert", "delete") for call in db.calls))

    def test_unavailable_pdf_and_shared_urls_do_not_hide_other_cards(self):
        app, db = self.run_library("一覧", "カード")
        for row in db.tables["paper_items_view"]:
            row.update(pdf_path="private/missing.pdf", url="https://example.org/shared")
        db.storage = Mock()
        db.storage.from_.return_value.create_signed_url.side_effect = RuntimeError("storage error")
        app.button(key="refresh_list").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("リンク取得失敗" in c.value for c in app.caption))
        self.assertEqual(len(app.get("link_button")), 2)

    def test_card_delete_requires_confirmation_and_stops_on_cited_paper(self):
        app, db = self.run_library("一覧", "カード")
        db.tables["documents"] = [{"id": "doc", "user_id": app.session_state["user_id"]}]
        db.tables["document_citations"] = [{"document_id": "doc", "citation_items": [{"paperId": "p1"}]}]
        self.assertTrue(app.button(key="list_card_delete_button_p1").disabled)
        app.text_input(key="list_card_delete_confirm_p1").input("削除").run()
        app.button(key="list_card_delete_button_p1").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Word引用" in error.value for error in app.error))
        self.assertFalse(any(call[1] == "delete" for call in db.calls))
