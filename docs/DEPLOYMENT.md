# Deployment

The Word sync and library write changes require [a backup and two migrations before rollout](INTEGRITY_RELEASE.md).

## Personal Google Drive backups

Apply [the backup migration](../supabase/migrations/20270101075553_bunken_drive_backup.sql)
once, after the preceding releases. Ship `backup_status.py`, `bunken_backup/__init__.py`
and the [Japanese guide](GOOGLE_DRIVE_BACKUP.md) with the app. Run the backup
client and its extra dependencies on the owner's machine. Keep Google credentials,
session tokens, webhook URLs and recovery keys out of Streamlit and Git.

The migration adds two caller-scoped functions and the self-reported status table.
It saves the pre-change public catalog in the private
`bunken_backups.structure_before_drive_20270101` table. For a UI rollback the
previous app can run with the migration still present. Preserve the stored
status and recovery records.

This document covers the Streamlit web app. The Word add-in deployment is in
the `word_addin` repository at `docs/DEPLOYMENT.md`.

## Streamlit Cloud

This app can run without a local PC by deploying the `main` branch to Streamlit
Cloud.

Use these settings:

- Repository: `luka8267/bunken`
- Branch: `main`
- Main file path: `app.py`

Set these Streamlit secrets:

```toml
SUPABASE_URL = "https://udhgdndfcmdgpnxpksvo.supabase.co"
SUPABASE_KEY = "<Supabase anon or publishable key>"

# Optional. Set this to the deployed Streamlit URL after deployment.
PASSWORD_RESET_REDIRECT_URL = "https://<your-streamlit-app>.streamlit.app"
```

Do not set a Supabase service-role key in Streamlit. The app runs as a user
client and should use the anon/publishable key with RLS.

## Research drafts and OCR

Ship `research_draft.js` beside `research_draft.py`. Drafts are optional,
account-scoped to the current browser and origin, not stored in Supabase.
A deployment must keep the same origin to access existing drafts.

Keep [packages.txt](../packages.txt) at the repository root for
[Streamlit Community Cloud system dependencies](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).
It installs Tesseract and English/Japanese language data. For local OCR,
install the same language packs or set `TESSDATA_PREFIX` to an absolute
directory containing `eng.traineddata` and `jpn.traineddata` from
[Tesseract](https://github.com/tesseract-ocr/tessdata_fast). The pinned
[PyMuPDF OCR implementation](https://pymupdf.readthedocs.io/en/latest/ocr/index.html)
runs on the app host. Normal text search remains available without OCR data.

## Supabase

Before deploying, confirm the database migrations on `main` have been applied.
When changing database schema, take a backup first and keep the rollback path in
`docs/DB_BACKUP_RUNBOOK.md`.

Recommended release flow:

```powershell
git pull --ff-only
supabase migration list
python -m py_compile app.py paper_utils.py auth_utils.py tests\test_paper_utils.py
python -m unittest discover -s tests -v
```

If migrations are pending:

1. Create a DB backup from the repository root.
2. Review each SQL file under `supabase/migrations/`.
3. Apply migrations through the established Supabase workflow.
4. Run verification SQL and smoke tests.
5. Record backup file names and migration versions in the release notes.

## Password Reset

In Supabase Dashboard > Authentication > URL Configuration, add the deployed
Streamlit URL to Redirect URLs. If `PASSWORD_RESET_REDIRECT_URL` is set, use the
same URL there.

## Local deployment check

Run the app locally before release:

```powershell
python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
curl.exe -I http://127.0.0.1:8501
```

Expected result is `HTTP/1.1 200 OK`.

## Production smoke test

After Streamlit Cloud deploys `main`:

- open the production app
- log in
- open `一覧`
- open `PDF読書`
- open `インポート` and confirm previews render
- open `重複確認` and confirm history loads
- open `文書引用` and confirm synced documents load

If any step fails, check Streamlit logs, then Supabase API/Postgres logs.
