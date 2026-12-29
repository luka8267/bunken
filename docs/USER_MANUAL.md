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

- Left pane: collections, tags and smart filters. On narrow screens use `絞り込み`.
- Center pane: click a paper to open it, or use `選択` to add it to a bulk
  selection. `表示範囲` changes pages without losing selections within a filter.
- Right pane: quick status changes, overview, PDF, reading notes, tags, citation export, Word usage,
  and editing.

Bulk collection additions preserve previous memberships. If a collection
cannot be loaded, retry before continuing. Deletion requires confirmation
in both layouts and is blocked if a synced Word citation still references
the paper or its references cannot be checked. Unsynced Word files are not
visible to the web app; update their bibliographies first.

In `コレクション`, choose a parent for a new or existing folder. Selecting a
parent shows its direct papers; check `子コレクションを含める` for its entire
subtree. The same paper appears only once. Move child folders before deleting a parent.

### Recover a paper or edit

Use `ゴミ箱に移動` in the edit area and type `削除` to confirm. This hides a
paper without deleting its files, annotations, tags or collection links. To undo,
open `ゴミ箱`, search for the paper and select `復元`. Restore a trashed paper
before importing it again. There is no automatic purge or permanent delete button.

For a bibliography edit, open `編集` → `書誌情報の変更履歴`. Compare the
original, edited and current values before confirming `変更前に戻す`. The most
recent 30 changes per normalized item are kept from this release onward.
Restoration adds a new revision and does not roll back notes, status or files.
For merged papers use the separate merge history in `重複確認`.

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
- Use `表示設定` to adjust display size, zoom and image quality. Page controls are below the PDF.
- Mark text or add a comment linked to a position on the PDF.
- In narrow panes, `コメント一覧` opens the comment panel from the right.
  A new comment opens it automatically. Use `注釈を保存` before changing pages.
- Use `ページへ` from an annotation to jump back to its PDF page.
- In `読書情報・メモ`, use `基本・読書メモ` or `引用予定`, then `読書メモを保存`.
  Previous summaries saved in reading notes remain editable and searchable.
  The app no longer generates summaries or sends PDF text to a generative AI service.
- Quickly mark papers as 読書中, 読了, or 引用予定.

If a paper has no PDF, open its edit tab and upload one.

For full-text search, filter the list in `一覧` and enable `全文検索`. Search
reading notes, citation notes and saved annotations, including marker comments.
From the `読書` pane, open a comment's page or add it to citation notes. Leave the PDF checkbox
enabled to read the text and embedded annotations of your attached PDFs too.
Click a page result to open it in `PDF読書`. This is a session cache, not a
permanent index. Image-only scans need OCR elsewhere; unreadable, protected or
oversized files (over 50 MiB) may be skipped. Review the reported omissions.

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
Open `品質診断` to check for missing or suspect fields without sending papers
to external sites. Filter by issue and use `修正画面を開く` to review an item.
Warnings are suggestions, not proof that the record is wrong.
When an edit form shows `著者（1人1行・姓, 名）`, use one line per author,
for example `Riley, Kevin E.`. For RIS and BibTeX, unedited import previews
retain individual author boundaries. Check proposed name splits before
applying normalization, particularly for family names with multiple words.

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
For unresolved IDs, search for each replacement and review its title and citation
locations. `整合性を確認・更新をプレビュー` checks managed citations and shows
the proposed text before writing. Cancel to leave the document unchanged.
On supported desktop Word versions, `投稿用の別文書を作成` opens a copy with
bunken controls removed. Inspect the copy and save it under a **new name**.
Keep the linked original for editing. Comments, tracked changes and identifying
metadata are not removed by this action.

## Export

For Word, RIS or BibTeX choose the scope and format, then review any warnings.
Confirm only if the flagged values are acceptable. Changing the scope or format
requires a new confirmation. The file is generated on download.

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
