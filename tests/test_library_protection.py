import copy
from unittest import TestCase
from unittest.mock import patch

import bibliography_utils
import library_protection as protect
import paper_utils
from test_bibliography_utils import MemoryDB, prepared
from test_paper_utils import FakeSupabase


class ProtectionTests(TestCase):
    def setUp(self):
        self.db = MemoryDB()
        self.item = self.db.tables["items"][0]
        self.item["extra"] = {"legacy_status": "読書中", "legacy_display_order": "5", "source": "x"}
        self.row = {"id": "1", "item_id": "i1", "updated_at": "t1"}

    def test_fill_only_reviewed_gaps_and_preserve_newer_content(self):
        self.item["volume"] = "42"
        proposal = {"doi": self.item["doi"], "pages": "014505", "volume": "1", "publisher": "P"}
        self.assertFalse(paper_utils.fill_publication_gaps(
            self.db, "u1", self.row, {**proposal, "doi": "10.1000/unrelated"}, include_doi=False,
        ))
        self.assertTrue(paper_utils.fill_publication_gaps(self.db, "u1", self.row, proposal, include_doi=False))
        self.assertEqual(self.item["volume"], "42")
        self.assertEqual(self.item["pages"], "014505")
        self.assertEqual(self.item["abstract_note"], "keep my note")
        self.assertEqual(self.item["extra"]["legacy_status"], "読書中")
        revision = self.item["extra"][protect.HISTORY_KEY][0]
        self.assertEqual(set(revision["changes"]), {"pages", "publisher"})
        self.assertEqual(revision["source"], "メタデータ補完")
        with self.assertRaises(protect.LibraryConflict):
            paper_utils.fill_publication_gaps(self.db, "u1", self.row, proposal, include_doi=False)
        self.assertEqual(self.db.events, ["items:update"])

    def test_trash_duplicate_and_unversioned_suggestion_are_skipped(self):
        self.item["doi"] = None
        proposal = {"doi": "10.1000/example", "volume": "12"}
        duplicate = {"id": "2", "status": protect.TRASH_STATUS}
        with patch.object(paper_utils, "find_existing_user_paper_by_doi", return_value=duplicate):
            self.assertFalse(paper_utils.fill_publication_gaps(self.db, "u1", self.row, proposal, include_doi=True))
        with patch.object(paper_utils, "find_existing_user_paper_by_doi", return_value=None):
            self.assertFalse(paper_utils.fill_publication_gaps(
                self.db, "u1", {"item_id": "i1"}, proposal, include_doi=True,
            ))
            self.assertTrue(paper_utils.fill_publication_gaps(self.db, "u1", self.row, proposal, include_doi=True))
        self.assertEqual(self.item["doi"], "10.1000/example")
        self.assertEqual(self.db.events, ["items:update"])

    def test_identical_author_list_skips_writes_and_explicit_clear_is_recoverable(self):
        with patch.object(self.db, "rpc") as replace:
            protect.write_item(self.db, self.item, {"title": "New title"}, authors=[{"literal_name": "Wrong name"}])
            replace.assert_not_called()
        item, revisions = protect.get_revisions(self.db, "u1", "i1")
        self.assertNotIn("authors", revisions[0]["changes"])
        protect.write_item(self.db, item, {}, authors=[])
        item, revisions = protect.get_revisions(self.db, "u1", "i1")
        delta = revisions[0]["changes"]["authors"]
        self.assertEqual(delta["before"][0]["literal_name"], "Wrong name")
        self.assertEqual(delta["after"], [])
        preview = protect.revision_preview(self.db, item, revisions[0])
        self.assertEqual(preview["authors"]["current"], [])
        protect.restore_revision(self.db, "u1", "i1", revisions[0]["id"], item["updated_at"], preview)
        self.assertEqual(protect.read_author_rows(self.db, "i1")[0]["literal_name"], "Wrong name")

    def test_abnormal_author_order_and_changed_authors_block_writes(self):
        self.db.tables["creators"][0]["position"] = 0
        with self.assertRaises(protect.LibraryConflict):
            protect.write_item(self.db, self.item, {}, authors=[{"literal_name": "A"}])
        self.assertEqual(self.db.events, [])
        self.db.tables["creators"][0]["position"] = 1
        protect.write_item(self.db, self.item, {}, authors=[{"literal_name": "A"}])
        item, revisions = protect.get_revisions(self.db, "u1", "i1")
        preview = protect.revision_preview(self.db, item, revisions[0])
        self.db.tables["creators"][0]["literal_name"] = "Newer"
        with self.assertRaises(protect.LibraryConflict):
            protect.restore_revision(self.db, "u1", "i1", revisions[0]["id"], item["updated_at"], preview)
        self.assertEqual(self.db.tables["creators"][0]["literal_name"], "Newer")

    def test_large_creator_lists_are_batched_and_complete_including_backups(self):
        papers = [{"id": str(i), "item_id": f"i{i}", "user_id": "u1", "authors": "A"} for i in range(61)]
        authors = [{"item_id": "i1", "position": i+1, "creator_type": "author", "literal_name": str(i)}
                   for i in range(1003)]
        db = FakeSupabase({"paper_items_view": papers, "creators": authors})
        result = paper_utils.fetch_user_papers(db, "u1")
        self.assertEqual(len(result.data[1]["author_list"]), 1003)
        self.assertEqual(len(protect.read_author_rows(db, "i1")), 1003)
        groups = [call[-1] for call in db.calls if call[:2] == ("creators", "in")]
        self.assertEqual([len(group) for group in groups], [60, 60, 60, 1])

    def test_citations_are_batched_by_owned_document_and_paginated(self):
        docs = [{"id": f"d{i}", "title": f"Title {i}", "user_id": "u1"} for i in range(61)]
        docs.append({"id": "private", "title": "Other user", "user_id": "u2"})
        cites = [{"document_id": doc["id"], "citation_items": [{"paperId": "p"}]} for doc in docs]
        db = FakeSupabase({"documents": docs, "document_citations": [*cites, *([cites[0]] * 510)]})
        hits = paper_utils.get_document_citation_usage_map(db, "u1", [{"id": "p"}])["p"]
        self.assertEqual(len(hits), 571)
        self.assertNotIn("Other user", {hit["document_title"] for hit in hits})
        self.assertEqual(len([c for c in db.calls if c[:2] == ("document_citations", "in")]), 3)

    def test_merge_history_cannot_overwrite_a_trashed_item(self):
        protect.change_trash_state(self.db, "u1", self.row, restore=False)
        with self.assertRaises(protect.LibraryConflict):
            paper_utils.restore_keeper_from_merge_backup(
                self.db, "u1", {"keeper_item_id": "i1", "keeper_snapshot": {"title": "Wrong"}},
            )
        self.assertEqual(self.item["title"], "An accurate title")

    def test_trash_does_not_delete_links_or_files_and_restores_exact_state(self):
        before = copy.deepcopy(self.item)
        with patch.object(paper_utils, "paper_has_document_citation_refs", return_value=False):
            paper_utils.delete_paper(self.db, "u1", self.row)
        self.assertEqual(self.item["extra"]["legacy_status"], protect.TRASH_STATUS)
        self.assertEqual(self.db.events, ["items:update"])
        with self.assertRaises(protect.LibraryConflict):
            paper_utils.update_paper_details(self.db, "u1", "1", "未読", "stale", item_id="i1")
        with self.assertRaises(protect.LibraryConflict):
            paper_utils.restore_trashed_paper(self.db, "u1", self.row)
        self.assertEqual(self.db.events, ["items:update"])
        paper_utils.restore_trashed_paper(self.db, "u1", {**self.row, "updated_at": "t2"})
        self.assertEqual(self.item, {**before, "updated_at": "t2"})
        self.assertEqual(self.db.events, ["items:update", "items:update"])

    def test_trash_restores_missing_status_and_denies_wrong_account_or_unreadable_marker(self):
        del self.item["extra"]["legacy_status"]
        with self.assertRaises(protect.LibraryConflict):
            protect.change_trash_state(self.db, "someone_else", self.row, restore=False)
        protect.change_trash_state(self.db, "u1", self.row, restore=False)
        self.row["updated_at"] = "t2"
        protect.change_trash_state(self.db, "u1", self.row, restore=True)
        self.assertNotIn("legacy_status", self.item["extra"])
        self.item["extra"]["legacy_status"] = protect.TRASH_STATUS
        with self.assertRaises(protect.LibraryConflict):
            protect.change_trash_state(self.db, "u1", self.row, restore=True)
        self.assertEqual(len(self.db.events), 2)

    def test_readers_skip_trash_without_excluding_null_status_or_truncating_pages(self):
        active = [{"id": str(i), "user_id": "u1", "status": None} for i in range(501)]
        hidden = {"id": "hidden", "user_id": "u1", "status": protect.TRASH_STATUS, "doi": "10.1000/1"}
        db = FakeSupabase({"paper_items_view": [
            *active, hidden, {**hidden, "user_id": "other", "id": "private"},
        ]})
        self.assertEqual(paper_utils.fetch_user_papers(db, "u1", "id").data, active)
        self.assertEqual(paper_utils.fetch_trashed_papers(db, "u1"), [hidden])
        self.assertEqual(paper_utils.fetch_user_papers_by_ids(db, "u1", ["0", "hidden"]).data, active[:1])
        self.assertEqual(paper_utils.search_user_papers(db, "u1", "").data, active)
        self.assertEqual(paper_utils.find_existing_user_paper_by_doi(db, "u1", "10.1000/1"), hidden)

    def test_registration_prioritizes_doi_across_all_pages_and_trash_for_this_user_only(self):
        base = {"user_id": "u1", "year": 2026, "title": "Study X", "doi": ""}
        trash = {**base, "id": "trash", "status": protect.TRASH_STATUS, "doi": "doi.org/10.1000/A%2B"}
        active = {**trash, "id": "active", "status": "未読", "title": "Different title"}
        db = FakeSupabase({"paper_items_view": [
            *[{**base, "id": str(i)} for i in range(501)], trash, active, {**active, "user_id": "u2"},
        ]})
        self.assertEqual(paper_utils.find_registration_matches(
            db, "u1", "Study X", 2026, "https://doi.org/10.1000/a+",
        ), ("doi", [active, trash]))
        self.assertEqual(paper_utils.find_registration_matches(db, "u1", "", None, "10.1000/a")[1], [])
        self.assertEqual(paper_utils.find_registration_matches(db, "u3", "Study X", 2026, "")[1], [])

    def test_registration_title_checks_preserve_distinct_dois_and_years(self):
        paper = {"user_id": "u1", "id": "p", "title": "Ｓｔｕｄｙ  X", "doi": "10.1234/y", "year": 2026}
        no_year = {**paper, "id": "no-year", "year": None, "doi": None, "status": protect.TRASH_STATUS}
        db = FakeSupabase({"paper_items_view": [paper, no_year]})
        find = paper_utils.find_registration_matches
        self.assertEqual(find(db, "u1", " study x ", 2026, ""), ("title", [paper, no_year]))
        self.assertEqual(find(db, "u1", "study x", None, "")[1], [paper, no_year])
        self.assertEqual(find(db, "u1", "study x", 2025, "")[1], [no_year])
        self.assertEqual(find(db, "u1", "study x", 2026, "10.1234/z")[1], [no_year])

    def test_registration_writes_authors_and_files_in_one_request(self):
        item = {"id": "new", "updated_at": "v1"}
        db = FakeSupabase({}, rpc_results={"create_library_item": item})
        paper = paper_utils.create_user_paper(
            db, "u1", "Title", ["Lo Presti, Leo", "Group"], "J", None, "", "",
            "u1/pdfs/new", "u1/supporting/new", "未読", "", 1,
        )
        self.assertEqual(paper, {**item, "item_id": "new"})
        self.assertEqual(len(db.calls), 1)
        self.assertEqual(db.calls[0][:2], ("rpc", "create_library_item"))
        params = db.calls[0][2]
        self.assertIsNone(params["p_fields"]["year"])
        self.assertEqual(params["p_authors"], [{"last_name": "Lo Presti", "first_name": "Leo"},
                                               {"literal_name": "Group"}])
        self.assertEqual(params["p_files"], {"pdf": {"path": "u1/pdfs/new"},
                                            "supporting": {"path": "u1/supporting/new"}})

    def test_registration_never_retries_after_error_or_ambiguous_result(self):
        db = FakeSupabase({})
        args = (db, "u1", "Title", "A", "J", None, "", "", None, None, "未読", "", 1)
        with self.assertRaises(protect.LibraryConflict):
            paper_utils.create_user_paper(*args)
        for error in (TimeoutError(), paper_utils.APIError({"message": 'relation "creators" does not exist'}),
                      paper_utils.APIError({"message": 'permission denied for table items'})):
            with patch.object(db, "rpc", side_effect=error) as rpc, self.assertRaises(type(error)):
                paper_utils.create_user_paper(*args)
            rpc.assert_called_once()
        missing = paper_utils.APIError({"code": "PGRST202", "message": "Could not find the function"})
        with patch.object(db, "rpc", side_effect=missing), self.assertRaises(protect.LibraryConflict):
            paper_utils.create_user_paper(*args)
        self.assertFalse(any(c[1] == "insert" for c in db.calls))
        db.failures["items"] = paper_utils.APIError({"message": 'relation "items" does not exist'})
        db.tables["papers"] = [{"id": "legacy"}]
        with patch.object(db, "rpc", side_effect=missing):
            self.assertEqual(paper_utils.create_user_paper(*args), {"id": "legacy", "item_id": None})

    def test_next_order_reserves_the_position_of_the_latest_trashed_item(self):
        db = FakeSupabase({"paper_items_view": [
            {"user_id": "u2", "display_order": 102},
            {"user_id": "u1", "display_order": 28, "status": protect.TRASH_STATUS},
            {"user_id": "u1", "display_order": 27, "status": None},
        ]})
        self.assertEqual(paper_utils.get_next_display_order(db, "u1"), 29)
        db.tables["paper_items_view"] = []
        self.assertEqual(paper_utils.get_next_display_order(db, "u1"), 1)

    def test_doi_update_history_restores_structured_authors_and_keeps_subsequent_notes(self):
        bibliography_utils.apply_backup(self.db, "u1", prepared(self.db))
        item, revisions = protect.get_revisions(self.db, "u1", "i1")
        self.assertEqual(revisions[0]["source"], "DOI一括更新")
        self.assertNotIn("abstract_note", revisions[0]["changes"])
        self.item["abstract_note"] = "newer note"
        self.item["url"] = "new URL"
        preview = protect.revision_preview(self.db, item, revisions[0])
        self.assertEqual(preview["authors"]["after"][0]["last_name"], "Lo Presti")
        protect.restore_revision(self.db, "u1", "i1", revisions[0]["id"], item["updated_at"], preview)
        self.assertEqual(self.item["abstract_note"], "newer note")
        self.assertEqual(self.item["url"], "new URL")
        self.assertEqual(self.item["publication_title"], "Old journal")
        self.assertEqual([r["literal_name"] for r in self.db.tables["creators"]], ["Wrong name", "Editor"])
        item, revisions = protect.get_revisions(self.db, "u1", "i1")
        self.assertEqual(revisions[0]["source"], "履歴から復元")
        preview = protect.revision_preview(self.db, item, revisions[0])
        protect.restore_revision(self.db, "u1", "i1", revisions[0]["id"], item["updated_at"], preview)
        self.assertEqual(self.db.tables["creators"][0]["last_name"], "Lo Presti")

    def test_history_is_owner_scoped_bounded_and_rejects_forged_or_stale_previews(self):
        for i in range(35):
            paper_utils.update_paper_details(self.db, "u1", "1", "未読", "note", item_id="i1", title=f"Study {i}")
        item, revisions = protect.get_revisions(self.db, "u1", "i1")
        self.assertEqual(len(revisions), protect.HISTORY_LIMIT)
        self.assertEqual(revisions[0]["changes"]["title"]["before"], "Study 33")
        preview = protect.revision_preview(self.db, item, revisions[0])
        for user, version, snapshot in (("other", "t2", preview), ("u1", "before", preview),
                                        ("u1", "t2", {"user_id": {"before": "other"}})):
            with self.assertRaises(protect.LibraryConflict):
                protect.restore_revision(self.db, user, "i1", revisions[0]["id"], version, snapshot)
        self.assertEqual(len(self.db.events), 35)

    def test_conflict_blocks_author_changes_and_legacy_delete_never_falls_back_to_hard_delete(self):
        with self.assertRaises(protect.LibraryConflict):
            paper_utils.update_paper_details(self.db, "u1", "1", "未読", "", item_id="i1",
                                             authors="New author", expected_version="before")
        with patch.object(paper_utils, "paper_has_document_citation_refs", return_value=False):
            with self.assertRaises(protect.LibraryConflict):
                paper_utils.delete_paper(self.db, "u1", {"id": "1"})
        self.assertFalse(self.db.events)

    def test_failed_author_save_cannot_leave_partial_revision(self):
        before = copy.deepcopy(self.db.tables)
        with patch.object(self.db, "rpc", side_effect=RuntimeError("write rejected")) as rpc:
            with self.assertRaisesRegex(protect.LibraryConflict, "保存結果"):
                paper_utils.update_paper_details(self.db, "u1", "1", "読書中", "note",
                                                 item_id="i1", title="New", authors="A, B")
        rpc.assert_called_once()
        params = rpc.call_args.args[1]
        self.assertEqual(params["p_expected"], "t1")
        delta = params["p_fields"]["extra"][protect.HISTORY_KEY][0]["changes"]
        self.assertEqual(delta["authors"]["before"][0]["literal_name"], "Wrong name")
        self.assertEqual(self.db.tables, before)
