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

    def run_library(self, menu, view="3ペイン", requested_item=None, *, notes=""):
        rows = [
            {"id": f"p{i}", "item_id": f"00000000-0000-4000-8000-00000000000{i}",
             "user_id": "test_" + menu + view, "title": f"Study {i}", "year": 2026, "authors": "Alice",
             "journal": "Journal", "display_order": i, "status": "未読", "doi": f"10.1234/test{i}",
             "notes": notes, "url": "", "volume": "5", "issue": "1", "pages": "014505", "publisher": "P",
             "pdf_path": None, "supporting_path": None}
            for i in (1, 2)
        ]
        db = FakeSupabase({"paper_items_view": rows})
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

    def test_pane_multiselect_and_filter_scope(self):
        app, _ = self.run_library("一覧")
        for key in ["p1", "p2"]:
            app.button(key="list_pane_bulk_select_" + key).click().run()
            self.assertFalse(app.exception)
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
