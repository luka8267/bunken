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

Enter a title or DOI. Use the lookup beside the DOI or URL to fill the
bibliographic fields. Review the result and expand the publication details,
attachments or notes as needed. Select one or more paths in
`追加先コレクション` or leave it blank. Only `次の文献も同じ追加先にする`
carries that selection into the next entry.

`文献を追加` checks your library and Trash before uploading files. A matching
DOI blocks the insert. When a DOI is missing on either side, the same title
and matching or unknown year require confirmation. Use `別の文献として追加`
only for a distinct paper. A failed check or insert keeps the draft. If a
connection drops, check your library before resubmitting.

A successful insert clears the form, including both uploads, DOI and URL
suggestions, tags and memo. Status returns to `未読` and year is blank.
If related information could not be saved, use `詳細を見る` to fix that
paper instead of inserting a second copy.

While still on `追加`, `追加を取り消す` moves only the latest addition to
Trash and keeps the next draft intact. Files and classifications stay with
the paper. Use `ゴミ箱` → `復元` to bring it back. Undo is not available
without a versioned item. It stops on a conflicting edit or Word citation.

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

Use `一覧` for normal library work. On phones you can switch screens in the
top menu when the sidebar is closed. The sidebar still contains account and
add-in settings.

Press `/` outside an input to focus the search box. Enter a title, author,
journal, year, DOI, DOI URL or note and press Enter. Separate terms with
spaces to find all of them across fields, for example `鈴木 2024`. Use double
quotes for a phrase such as `"reaction rate"`. The list ignores case and
normalizes full-width and half-width forms. Use Esc in the search box or
the × button to clear just the text. When filters are active, `すべて解除`
clears both the text and the filters.

- Left pane: collections, tags and smart filters. On narrow screens use `絞り込み`.
- Center pane: click a paper to open it, or use `選択` to add it to a bulk
  selection. After submitting a search, press ↓ to focus the first result,
  move with ↑ or ↓ and press Enter to open it. The range selector switches
  pages of 40 papers without losing selections within a filter.
- Right pane: quick status changes, overview, PDF, reading notes, tags, citation export, Word usage,
  and editing. On a phone, use `詳細へ` and `一覧へ` to move between panes.

In `カード`, use `前へ`, `次へ` or the range selector to move through 20 papers
at a time. Use `一覧へ戻る` from a paper’s detail screen to restore the search,
filters, sort order and view. Open `一括操作・出力・書誌補完` for the export, DOI lookup and
metadata tools. Exporting the filtered list includes every matching page.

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
Click a page result to open it in `PDF読書`. Library and research searches
reuse text from the same account, file path, paper and revision in a bounded
16 MiB session cache, not a permanent index. Clear it from the full-text
results or sign out. Unreadable, protected or oversized files (over 50 MiB)
may be skipped. Review the reported omissions.

For scanned pages enable both PDF search and `画像ページも文字認識（OCR・日英）`.
This runs in the app process without sending images to an external OCR API.
Only pages without extractable body text are recognized; images on a page
with a text layer, even just a page number, are not OCR targets. At most
12 pages are processed per search. Repeat the search for pending pages while
they remain in the cache. Narrow the scope if a large batch exceeds the
cache. Unreadable pages are reported separately, not retried ahead of other
papers. To retry them, clear the full-text cache in the library and search
again. OCR is approximate: check the original before quoting. No PDF is
modified. OCR is off by default and is not part of a saved search rule.

## Research workspace

Open `研究`, or select 2–100 papers in `一覧` and choose `論文比較`.
On a private device, open `自動保存と復元` → `この端末で自動保存を開始`.
The browser stores one unencrypted draft for this account in IndexedDB.
Leave the edited field and check the save timestamp before closing the tab;
uncommitted keystrokes are not saved. After reloading and signing in, choose
`下書きを復元` and confirm. Another tab, a new project or a JSON import cannot
silently overwrite this draft. `今の内容で保存` replaces the device copy only
after confirmation. Stopping autosave retains the last draft. Deleting it does
not change the open project or any library record.

There is no autosave to your Supabase account. The local draft remains after
sign-out and is not secure against anyone with access to the browser profile.
Do not use it on shared computers. A different browser, app origin, device,
storage restrictions, private browsing or clearing site data can make it
unavailable. Make separate backups with `研究ファイルを保存` → `JSONをダウンロード`.
Keep the previous file until you have reopened the new one. The JSON is plain
text and **can contain private excerpts, notes, observations and search
terms**. Keep it private. It excludes PDFs, login credentials and external
lookup permissions. CSV and Word exports cannot restore a project.

To resume, sign in with the same account and choose `プロジェクト` →
`研究ファイルを開く` (up to 5 MiB). Check the preview, confirm replacement
and choose `ファイルを読み込む`. This replaces the session draft, not the
library. The account check prevents accidental mix-ups, not access to the
file contents. For deleted or merged items, snapshots remain available
without redirects to other papers. Restoring the original item reconnects
its links. A replaced PDF can have different page numbers.

- **論文比較**: compare up to three papers at a time. Leave unknown values
  blank. Add columns in `比較項目`; units are separate from measured values.
  `根拠ページ` is the one-based PDF page, not the journal page or article ID.
  Use `PDF` to check the evidence and `研究に戻る` to resume. CSV includes
  all selected, available papers. Deselecting hides values; it does not
  erase them from the project. Deleting a column removes it for all papers.
- **研究ノート**: choose papers, load saved annotations and citation notes,
  then select the entries to copy. A drawing with no text links to its page.
  Only text explicitly stored as selected text is labeled as a quotation.
  Edit `考察` separately. Word export includes all notes, not just the visible
  filter. Removing a snapshot does not delete the original annotation.
- **保存検索**: combine a literal phrase (case/width/whitespace normalized)
  with tags (all required), collection including descendants, and inclusive
  years. Select a saved condition and run it to include newly added papers.
  Check the list of unreadable PDFs. Only the conditions are saved.
- **引用マップ**: select the citing paper, enter one cited DOI per line or
  explicitly send the displayed DOI to Crossref for suggestions. Confirm
  the selected references. Arrows run from citing to cited. The list also
  shows missing and ambiguous DOIs. Word document usage is separate.
- **新着・関連**: save a keyword, author or shared missing reference rule.
  Verify the displayed query, opt in and run a manual check. Keyword and
  author rules examine up to 25 recent journal articles returned by Crossref;
  shared references look up the specific DOI without a publication cutoff.
  Results exclude registered, trashed and explicitly acknowledged items.
  For a saved rule, mark items as reviewed and download the project again.
  Use `インポート前に確認` to review editable metadata. Only the final
  import button writes to the library. No automatic polling, email,
  attachment download or import occurs.

The two research lookups use [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)
only on explicit requests. The query contains the displayed DOI or search
terms and date filters, never notes or PDF content. Do not enter private
information in external queries.

## Import papers

Use `インポート` for:

- BibTeX
- RIS
- DOI list
- PDF files

The DOI list groups repeated DOIs. The DOI and PDF tabs share Crossref
results during this preview, including failed requests. Editing a tag or
switching tabs does not resend the same DOI. Open `取得できない理由` for details.
`失敗したDOIだけ再取得` retries only failed lookups from the original input,
never a database write. Correct the source list to look up a different DOI.
Verify the edited preview again after retrying. Removing all inputs
or leaving Import clears the lookup cache. The app rechecks the current
library and Trash before writing.

Before importing, review the editable preview table. Missing fields and
duplicate candidates are shown. For duplicates, choose:

- スキップ
- 既存を更新
- 別文献として追加

After a complete import, only the processed input and its tags are reset.
Other tabs and unused pasted text are untouched. Failed, skipped or partial
rows leave the batch available for review. For a partial save, correct the
existing entry instead of creating another copy.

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

Open `Wordアドインの設定` in the sidebar or on `文書引用`. Download
`manifest.xml` and select your Word platform. This is the production-hosted
add-in's configuration, not an installer. It does not need a local server.
Word must allow document read/write access to insert citations and references.

- [Windows](https://learn.microsoft.com/ja-jp/office/dev/add-ins/testing/create-a-network-shared-folder-catalog-for-task-pane-and-content-add-ins):
  test with a dedicated, access-restricted shared folder. Register its network
  path as a trusted add-in catalog, show it in the menu, restart Word and
  select `bunken Word` under `共有フォルダー`. Do not share your Downloads folder.
- [Mac](https://learn.microsoft.com/ja-jp/office/dev/add-ins/testing/sideload-an-office-add-in-on-mac):
  put the XML in `~/Library/Containers/com.microsoft.Word/Data/Documents/wef`,
  restart Word and select the add-in under Home → Add-ins.
- [Word on the web](https://learn.microsoft.com/ja-jp/office/dev/add-ins/testing/sideload-office-add-ins-for-testing):
  use Home → Add-ins → More Settings → Upload My Add-in in a new document.
  Repeat in each browser. The desktop-only submission copy is not available.

Manual sideloading is for testing. For organization-wide distribution ask
the administrator to use [Microsoft 365 integrated apps](https://learn.microsoft.com/ja-jp/office/dev/add-ins/publish/publish).
When replacing an older manifest, keep the previous XML outside the catalog
so only one copy of the bunken add-in is loaded.

In Word:

1. Choose `Open bunken` on the Home tab.
2. Log in with the account you use in the bunken app.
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
the text around each citation. Open `全…文書の同期状況` for a read-only summary
or use `要確認の文書のみ`. Open a document and filter by missing context,
unresolved reference, absent citation item or invalid/duplicate position.
Search also applies to the filtered rows. CSV includes all matching citations
across pages, one row per cited item, with reasons in `要確認`.
Use `文書の引用スタイル` to adjust CSL settings.
A library read error is not evidence of a deleted paper. Only records received
by the app are visible here. Check the add-in for offline or failed uploads,
then use `参考文献を更新` in Word and `再読み込み` in the web app. The timestamp
is the document record's last update, not proof of a complete sync.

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
