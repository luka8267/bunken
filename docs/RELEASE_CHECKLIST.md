# Release checklist

Use this checklist before pushing or deploying a production release.

## 1. Confirm scope

- Confirm the release branch is `main`.
- Confirm unrelated local files are not staged.
- Confirm whether the release changes DB schema or data.
- If DB changes are included, create a backup first.

```powershell
git status --short --branch
supabase migration list
```

## 2. Backup when needed

Required for:

- Supabase migration
- SQL data repair
- backfill
- delete/update operation
- storage path repair

Follow `docs/DB_BACKUP_RUNBOOK.md` and record the backup file name.

## 3. Web app checks

```powershell
python -m py_compile app.py paper_utils.py auth_utils.py tests\test_paper_utils.py
python -m unittest discover -s tests -v
python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
curl.exe -I http://127.0.0.1:8501
```

Manual smoke test:

- login
- At phone width, switch between light and dark themes. Check the sign-in
  and add-paper labels, sidebar menu and close button, account link, and
  selected and unselected papers. Verify text stays readable after typing.
- add/search/list a paper
- open 3-pane list
- change list pages, select papers on two pages, then restrict to a nested collection
- search for a PDF-only phrase and open the matching page
- review a flagged item via `品質診断` and check the actual RIS/Word/BibTeX downloads
- in an isolated test library, edit and undo one title; trash and restore the same
  item and verify status, notes, file paths, tags and memberships are preserved
- open PDF reading page
- open a PDF annotation and jump back to the correct page
- run import preview without importing
- In an isolated library, compare three papers, export CSV, copy annotations
  to a notebook and open the Word download. Save and reopen a research JSON
  file. Verify a missing source is not reassigned and a different account
  cannot import the project. Rerun a saved search after adding a paper.
- Check a shared reference in both map and list, and verify that no research
  lookup is made without an explicit request. Only preview new discoveries.
- open duplicate history
- Check both menus at phone width and the sidebar on desktop. Switch views
  twice in succession; select a different card without losing bulk selections.
- Start a device draft on a private test profile, commit a multiline observation,
  reload, restore, stop and delete the draft. Verify JSON download still works
  when browser storage is blocked. Check that two tabs cannot silently overwrite.
  Type a measurement and click PDF without pressing Enter; after the viewer
  opens, reload and restore the draft to verify that last change survived.
- Retry an unsuccessful DOI in the DOI and PDF tabs. Verify the network count,
  manually edited titles, tags and duplicate check before importing.
- Search for a scanned Japanese/English sentence, open its page and search
  again in the other search view. Verify cache reuse and OCR-off isolation.
- Open Word sync overview, check a document with missing references and a
  second document with the same title. Filter by problem and export results.

## 4. Word add-in checks

- Open `Wordアドインの設定` from the app sidebar and from `文書引用`, including
  an empty document list. Verify Windows, Mac and web instructions and that
  the download is named `manifest.xml`. Check both light and dark themes.
- Compare `word_addin/manifest.xml` with the Word repository's reviewed
  `bunkenn/manifest.production.xml` on main, never a local manifest. When it
  changes, review the add-in ID, permissions and HTTPS endpoints. Update the
  checked-in copy, source revision comment and LF-normalized SHA-256 in
  `word_addin_ui.py` together. Run `python -m unittest discover -s tests -p test_word_addin.py`.
- Verify the task pane, commands page and all three icon URLs before release.
  If the manifest download fails its digest check, fix or revert the manifest
  and digest together; don't disable verification.

From `C:\Users\run_r\OneDrive\ドキュメント\word_addin\word_addin`:

```powershell
python -m py_compile `
  api\_bunken_vercel.py `
  bunkenn\word-app\api\shared\data_access.py `
  bunkenn\word-app\api\shared\bunken_service.py `
  bunkenn\word-app\api\shared\bunken_models.py
python -m unittest discover -s tests -v
node --check bunkenn\word-app\static\taskpane.js
node --test tests/test_taskpane_*.js
npm run build
```

Manual smoke test:

- Word add-in loads
- login works
- search works by title, DOI, tag, and collection
- citation insert works
- reference list update does not duplicate old bibliography blocks
- style switching updates existing citations
- document citation sync shows context count
- a merged paper prompts for review; cancelling or an ambiguous target leaves Word unchanged
- manually relink an unresolved paper in a test document; compare citations and bibliography before applying
- change the source after preview and confirm that updating is blocked
- make a submission copy and verify the original retains editable citations
- refreshing an unrecognized or empty document does not clear synced citations

## 5. Chrome extension checks

From `C:\Users\run_r\OneDrive\ドキュメント\word_addin\word_addin`:

```powershell
node --check chrome_extension\popup.js
node --test tests/test_*.js
npm run verify:extension-offline
node scripts\verify-chrome-extension-real-pages.js
python -m unittest discover -s tests -v
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Verify-ExtensionRelease.ps1
```

Authenticated production smoke test (requires authorization, a test account
and a verified backup of DB and affected Storage files):

```powershell
$env:BUNKEN_EXTENSION_EMAIL="<bunken login email>"
$env:BUNKEN_EXTENSION_PASSWORD="<bunken login password>"
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Verify-ExtensionRelease.ps1 -RunAuthenticatedSmoke
```

Pass criteria:

- GitHub raw manifest and generated ZIP report the same extension version.
- Real-page metadata verification passes or reports only publisher blocking for
  ACS, ScienceDirect, or Google Scholar.
- Unauthenticated `/api/addin/extension/preview` and `/api/addin/extension/save` both return `401` with CORS headers.
- Preview does not write. Test edited fields, chosen PDF and supplement, and additive tags/collection on an existing record.
- Confirm a title/year-only match needs confirmation, and different DOIs are never merged.
- First authenticated save returns an `itemId`.
- Saving the same DOI again returns `duplicate: true`.
- `/api/addin/papers?q=<doi>` finds the saved paper.
- Save response includes `pdfCandidates`.
- A public PDF candidate is saved to Supabase Storage, or the test is explicitly rerun with `-AllowPdfCandidateOnly` for a publisher that blocks server-side PDF fetching.
- Open bunken production and confirm the saved paper is visible in the literature list.

Do not print or commit access tokens, passwords, Vercel `.env` files, or Supabase service-role keys.

## 6. Deploy

For the trash and history release, no schema migration or backfill is required.
The reserved `items.extra.legacy_status` value `__bunken_trash_v1__` is visible
as `paper_items_view.status`. `bunken_trash` holds the previous status and
`bunken_revisions` holds up to 30 inverse patches in the same extra object.
Deploy and verify the Word/extension API **before** enabling the Streamlit
trash action. Test that Word excludes trashed records, the extension requests
restoration for matching DOIs, and an ordinary null status stays visible.

Rollback: keep readers that understand the marker and disable new trash writes
first. Old readers may show trashed records as active. Before reverting those
readers, confirm no trashed items remain for any account. If recovery is needed,
take a verified DB backup, get authorization and use the current app's restore
workflow. Never clear the marker directly or overwrite the whole extra object.
Keep the API compatible until all clients can safely read the records.

For Web Importer v0.3 deploy and verify the Word/API changes first. Only
then distribute the new extension and update Streamlit. For a rollback,
restore the old download before removing any API support for installed clients.

Web app:

- Push `bunken/main`.
- Let Streamlit Cloud deploy.
- Check production app logs.

Word add-in:

- Push `word_addin/main`.
- Let Vercel deploy.
- Check:

```powershell
curl.exe -L "https://word-addin-sooty.vercel.app/taskpane.html"
curl.exe -L "https://word-addin-sooty.vercel.app/api/addin/papers?_debug=version"
```

## 7. Release notes

Record:

- commit hashes for `bunken` and `word_addin`
- migrations applied
- backup file name, if any
- smoke test result
- known risks or manual follow-up
