# BUNKEN development plan

This project is a Zotero-like literature manager with a Streamlit web app and
a linked Word add-in.

## Current repositories

- Web app: this repository root.
- Word add-in: sibling `word_addin/word_addin` repository under the user's
  OneDrive documents folder.

## Current architecture

- Streamlit app reads and writes Supabase through `supabase-py`.
- Legacy references live in `papers`.
- Normalized references live in `items`, with related `creators`,
  `attachments`, `item_tags`, and `collection_items`.
- `paper_items_view` is the compatibility read model used by the web app and
  Word add-in.
- Word add-in stores document citation sync data in `documents` and
  `document_citations`.

## Development order

1. Stabilize reference CRUD
   - Add, list, edit, delete references.
   - Verify both legacy `papers` rows and normalized `items` rows.
   - Keep `paper_items_view.id` stable because Word citations store it as
     `paperId`.

2. Stabilize collections
   - Use `collection_items` for item-backed references.
   - Use `collection_papers` only for legacy numeric/non-UUID paper IDs.
   - Confirm collection counts do not double count migrated records.

3. Stabilize tags
   - Confirm tags work for both `paper_tags` and `item_tags`.
   - Keep tag lookup non-fatal so the literature list can render without tags
     if old data is inconsistent.

4. Improve the UI text
   - Replace mojibake labels with readable Japanese.
   - Keep workflows dense and Zotero-like: library list, details, collections,
     tags, attachments.

5. Verify Word add-in integration
   - Confirm login uses the same Supabase project.
   - Confirm `/api/addin/papers` reads from `paper_items_view`.
   - Confirm citation sync writes `documents` and `document_citations`.
   - Confirm UUID-backed and legacy IDs both render and sync.

6. Add tests
   - Unit-test `paper_utils.py` collection/tag routing with mocks.
   - Add focused tests for `collection_items` vs `collection_papers`.
   - Add add-in API tests for `fetch_papers_by_ids` and citation sync payloads.

7. Improve import/export
   - DOI and URL metadata import.
   - RIS/BibTeX import/export.
   - CSL-based citation formatting when the core flows are stable.

## Phase status

### Phase 1: literature management UI

- Done: list/detail views, filters, smart filters, multi-select, bulk tags,
  bulk collections, bulk status changes, bulk exports.
- Next: inline table-like list editing and keyboard-oriented workflows.

### Phase 2: import workflows

- Done: BibTeX import, RIS import, DOI list import, PDF DOI extraction,
  duplicate preview before import.
- Next: richer PDF metadata extraction when DOI is not present.

### Phase 3: Word add-in integration

- Done in the add-in: Word-side search, citation insertion, document citation
  list, bibliography regeneration, style switching, citation context sync.
- Next: smoke-test each production deployment after web app releases.

### Phase 4: data quality

- Done: DOI normalization, author delimiter normalization for exports,
  metadata completion from DOI, safer duplicate merge flows.
- Next: journal-title abbreviation/expansion and CSL-backed formatting.

### Phase 5: operations

- Done: backup runbook and operations runbook.
- Next: add automated deployment smoke tests and log review checklist per host.

### Phase 6: research workflows without AI

Goal: compare papers, trace evidence back to the PDF, and reuse it when
writing. No model, AI key, embeddings or external processing of PDF text,
annotations or private notes. Keep existing reading notes, including
previously saved summaries, editable and searchable.

| Order | Deliverable | Acceptance check |
| --- | --- | --- |
| 6-1 | Side-by-side comparison from the library selection. Prefill bibliographic fields. Let the reader add columns for method, basis set, measured value, unit and source page. | Compare three papers, leave an unknown value blank, reopen the cited page and export a CSV with units and sources intact. |
| 6-2 | A project notebook collecting existing highlights, comments and citation notes across papers. Separate copied passages from personal observations. | Reopen a note, follow each source back to its page and export to Word without changing the original notes. |
| 6-3 | Saved searches on top of the existing full-text search. Combine exact phrases, tags, collections and year ranges; group hits by paper and page. | Replay a saved search after adding a paper. Exclude trash and flag unreadable PDFs rather than reporting them as no matches. |
| 6-4 | A citation map of confirmed reference links, with a list alternative. Match normalized DOIs, keep ambiguous references unresolved and separate Word usage from paper-to-paper citations. | Display a shared reference and its direction, deduplicate links and show which references are absent from the library. |
| 6-5 | Optional discovery and new-paper feeds by author, keyword or shared references. Show the matching rule and review each import. | With external lookups off, send nothing. With opt-in, show only new matches and never auto-import, attach files or notify without consent. |

Implemented in the `研究` workspace. Projects live in session memory,
versioned JSON downloads and optional browser drafts, not Supabase.
Research links use the original
item key (legacy paper key where necessary), not a guessed replacement
on merge. Missing sources are flagged; restored keys reconnect. Discovery
is opt-in and runs on demand, not on a scheduler. See the
[user manual](USER_MANUAL.md#research-workspace) for limits and recovery.

### Phase 7: continuous registration and organization

The `追加` screen uses the existing owner-scoped library, collection links,
and recoverable Trash. It does not require a new table or migration.

| Order | Deliverable | Acceptance check |
| --- | --- | --- |
| 7-1 | Independent drafts for sequential manual entries | Register from a DOI with two uploads, then enter a second title without carrying over any metadata, files or notes. |
| 7-2 | Multiple destination collections | Pick nested paths, verify opt-in reuse, and stop before upload if a selected destination disappeared. |
| 7-3 | Duplicate review | Check active and trashed papers, block normalized DOI collisions, and recheck title matches on explicit confirmation. |
| 7-4 | Undo the latest registration | Preserve the next draft, refuse conflicting edits or Word citations and restore the item from Trash. |

These checks run in the application before saving; they do not introduce a
database uniqueness constraint for simultaneous writes from other clients.

### Phase 8: protect research work and improve search and sync reliability

| Area | Delivered behavior |
| --- | --- |
| Draft recovery | Opt-in local draft per browser and account. Validate before restoring, guard against competing tabs, retain portable JSON. |
| Word sync | Check received records per document, filter missing text, unknown references and order problems. Do not infer unsent changes from timestamps. |
| Imports | Share DOI results across previews, retry failed lookups, preserve edits, recheck active and trashed papers at submission. |
| Full-text search | Reuse a bounded session cache across library and research. Optional local Japanese/English OCR in small batches. |
| Mobile | Keep phone navigation and sidebar in sync, compact the list and show document checks without horizontal scrolling. |

No schema changes or backfill. Follow the [release checklist](RELEASE_CHECKLIST.md)
and [deployment notes](DEPLOYMENT.md) for browser storage and OCR.

## Smoke test checklist

Run this before pushing app changes:

```powershell
python -m py_compile app.py paper_utils.py auth_utils.py
python -m unittest discover -s tests -v
streamlit run app.py
```

Then verify:

- Login.
- Add a reference.
- Open the literature list.
- Add/edit tags.
- Create a collection.
- Add a new reference to a collection.
- Add an existing reference to a collection.
- Open the collection page and confirm counts and rows.
- Attach and replace a PDF or supporting file if the change touches storage.

For the Word add-in repository:

```powershell
python -m py_compile `
  api\_bunken_vercel.py `
  bunkenn\word-app\api\shared\data_access.py `
  bunkenn\word-app\api\shared\bunken_service.py `
  bunkenn\word-app\api\shared\bunken_models.py
node --check bunkenn\word-app\static\taskpane.js
npm run build
```

Then verify:

- Add-in login.
- Search references.
- Insert citation.
- Refresh bibliography.
- Sync document citations.

## DB change rule

Do not make schema or data changes until a backup has been created and the
restore path is clear. See `docs/DB_BACKUP_RUNBOOK.md` and
`docs/OPERATIONS_RUNBOOK.md`.
