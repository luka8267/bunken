# User manual

This is the daily-use guide for the bunken literature manager.

## Login

Open the Streamlit app and log in with your bunken account. Password reset uses
the Supabase redirect URL configured in production.

## Add papers

Use `追加` to add papers by:

- DOI
- URL metadata
- manual entry
- PDF upload
- supporting file upload

Use tags and reading status when adding a paper if you already know how it
should be organized.

### Chrome / Brave extension

Install the unpacked extension from the sidebar. In v0.3, open a paper and
review its metadata before saving. A DOI change triggers a fresh lookup and
clears file choices. Choose the article PDF and supporting PDF separately, or
select `保存しない`. Tags and the destination collection are optional.

For a registered paper, compare differences and open `文献詳細を開く` to edit
the record. The extension adds only missing attachments or classifications;
it does not replace existing metadata. Confirm title/year matches without a
shared DOI before attaching anything. A failed file download does not undo the
paper save. Open the file candidate and upload manually when needed.

On PubMed and Google Scholar results, select hits, review the matches and then
save the checked rows. Existing papers are skipped. Unverified hits require
explicit selection. Batch import does not fetch PDF files.

## Manage the library

Use `一覧` for normal library work.

- Left pane: collection, tag, and smart filters.
- Center pane: paper list and quick status changes.
- Right pane: overview, PDF, reading notes, tags, citation export, Word usage,
  and editing.

Bulk collection additions preserve previous memberships. If a collection
cannot be loaded, retry before continuing. Deletion requires confirmation
in both layouts and is blocked if a synced Word citation still references
the paper or its references cannot be checked. Unsynced Word files are not
visible to the web app; update their bibliographies first.

Useful smart filters:

- DOIなし
- PDFなし
- PDFあり
- 未読
- 引用予定
- メタデータ不足

## Read PDFs

Use `PDF読書` for a reading-focused workflow.

- Select a PDF-backed paper.
- Adjust page, zoom, and viewer height.
- Draw a rectangle on the rendered PDF page to save a position-linked
  highlight annotation.
- Use `ページへ` from an annotation to jump back to its PDF page.
- Save basic notes, PDF reading notes, and citation-planning notes.
- Quickly mark papers as 読書中, 読了, or 引用予定.

If a paper has no PDF, open its edit tab and upload one.

## Import papers

Use `インポート` for:

- BibTeX
- RIS
- DOI list
- PDF files

Before importing, review the editable preview table. Missing fields and
duplicate candidates are shown. For duplicates, choose:

- スキップ
- 既存を更新
- 別文献として追加

## Improve data quality

Use `一覧` actions for DOI acquisition and metadata completion.

Use `重複確認` for:

- author and journal normalization candidates
- duplicate detection
- field-by-field merge choices
- merge history
- restore of kept paper metadata
- recreation of deleted duplicate snapshots

## Word add-in workflow

In Word:

1. Open bunken Word.
2. Log in.
3. Search by title, author, journal, DOI, year, tag, or collection.
4. Select a paper.
5. Insert a citation.
6. For page numbers or locators, select an existing citation, load it for
   editing, enter a locator such as `p. 25`, and save it.
7. For multiple citations, load an existing citation, select another paper, and
   add it to that citation.
8. Update the reference list.
9. Use the document citation panel to check synced citations.

In the web app, open `文書引用` to see which Word documents use each paper and
the text around each citation.

If a cited paper was merged, use `参考文献を更新` in Word. Check the old and
new titles before choosing `統合先に変更して参考文献を更新`. Cancel if unsure.
If there is no unambiguous target, the document is left unchanged. Check
the merge history in bunken before retrying.

## Export

From `一覧`, `コレクション`, or a selected paper:

- export Word references
- export BibTeX
- export RIS
- export selected, filtered, or tag-based PDF ZIP files
- export citation usage CSV from `文書引用`

## Troubleshooting

If the web app shows an error:

1. Retry once.
2. Note the menu, action, and time.
3. If it happened after a DB change, stop further changes.
4. Check `docs/OPERATIONS_RUNBOOK.md`.

If the Word add-in shows old UI or 404:

1. Close Word.
2. Clear the Office add-in cache.
3. Reopen Word and load the shared-folder or production manifest again.
