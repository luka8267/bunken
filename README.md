# bunken

## Development docs

- [文献とWord引用の保存機能・DB移行手順](docs/INTEGRITY_RELEASE.md)
- [Development plan](docs/DEVELOPMENT_PLAN.md)
- [User manual](docs/USER_MANUAL.md)
- [Bibliography review and recovery](docs/BIBLIOGRAPHY_REVIEW.md)
- [Operations runbook](docs/OPERATIONS_RUNBOOK.md)
- [DB backup runbook](docs/DB_BACKUP_RUNBOOK.md)
- [管理者用の全ユーザーバックアップと復元](admin_backup/README.md)
- [Encrypted personal backups to Google Drive · 設定と復元](docs/GOOGLE_DRIVE_BACKUP.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Release checklist](docs/RELEASE_CHECKLIST.md)

## Current feature highlights

- Three-pane library with nested collections, tags, filters, bulk actions and PDF ZIP export.
- Recoverable trash, per-paper bibliography history, local quality diagnostics and
  checks before Word, RIS and BibTeX downloads.
- PDF reading workflow with page rendering, reading notes, citation-planning
  notes, position-linked annotations and full-text search with page links,
  shared session cache and optional Japanese/English OCR for scanned pages.
- DOI, BibTeX, RIS, PDF, and Chrome extension imports with duplicate checks.
  Retry only unsuccessful DOI lookups in the DOI and PDF previews.
- [Research workspace](docs/USER_MANUAL.md#research-workspace): compare measurements,
  export evidence notes to Word, replay searches, map confirmed citations and
  check for new papers. No generative AI or new database tables. Opt into a
  browser-local draft on a private device, and keep JSON project backups.
- CSL citation formatting with searchable installed styles.
- Word add-in integration for paper search, citation insertion, locator/page
  edits, multiple-citation editing, integrity preview, relinking, bibliography
  regeneration, citation sync and a separate unlinked submission copy.
  Check received documents for missing text, missing references and order conflicts.

## Local development

Create `.streamlit/secrets.toml`:

```toml
SUPABASE_URL = "https://<project-ref>.supabase.co"
SUPABASE_KEY = "<anon-or-publishable-key>"
PASSWORD_RESET_REDIRECT_URL = "http://localhost:8501" # optional
```

Run checks:

```powershell
python -m py_compile app.py paper_utils.py auth_utils.py tests\test_paper_utils.py
python -m unittest discover -s tests -v
```

Run locally:

```powershell
python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
```

## Operating rule

Before any DB migration, backfill, repair, delete, or bulk update, create a DB
backup from the repository root. Do not use `supabase_migrations/` or
`db_backups/` as the working directory.

## Password reset setup

In Supabase Dashboard > Authentication > URL Configuration, add the app URL to
Redirect URLs. If the reset destination should be explicit, add this Streamlit
secret:

```toml
PASSWORD_RESET_REDIRECT_URL = "https://your-app-url.example.com"
```
