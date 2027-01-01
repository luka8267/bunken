from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bunken_backup import JST, TABLES, digest, encode, timestamp
from bunken_backup.backup import Backup, restore, verify_restored
from bunken_backup.review import attachment_name
from bunken_backup.repository import Repository, expired, select_snapshot

OWNER = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"


class SampleLibrary:
    project = "https://fake.supabase.co"
    owner = OWNER

    def __init__(self):
        self.at = datetime(2026, 1, 1, 1, tzinfo=JST)
        self.paths = [OWNER + "/pdfs/論文 A.pdf", OWNER + "/supporting/results.csv"]
        self.files = dict(zip(self.paths, (b"%PDF-1.4\nsynthetic paper\n%%EOF", b"x,y\n10,20\n")))
        self.tables = {name: [] for name in TABLES}
        self.tables["papers"] = [{"user_id": OWNER, "id": 1, "notes": "private note",
                                  "pdf_path": self.paths[0], "supporting_path": self.paths[1]}]
        self.tables["pdf_annotations"] = [{"user_id": OWNER, "note": "annotation"}]
        self.tables["documents"] = [{"user_id": OWNER, "id": "doc"}]
        self.tables["document_citations"] = [{"document_id": "doc", "citation_key": "demo"}]
        self.downloads = []
        self.statuses = []
        self.structures = 0

    def export(self):
        return encode({"owner": OWNER, "format": 1, "tables": self.tables,
                       "captured_at": self.at.isoformat(), "objects": [
                           {"name": name, "version": digest(data), "size": len(data)}
                           for name, data in self.files.items()]})

    def download(self, item, target):
        self.downloads.append(item["name"])
        target.write_bytes(self.files[item["name"]])

    def structure(self):
        self.structures += 1
        return {name: {"columns": [{"name": "id"}]} for name in TABLES}

    def status(self, **kwargs):
        self.statuses.append(kwargs)


class RetentionTests(unittest.TestCase):
    def test_daily_and_monthly_union_excludes_other_kinds(self):
        start = datetime(2025, 1, 1, 1, tzinfo=JST)
        rows = [{"id": n, "at": start + timedelta(days=n), "kind": "daily", "partial": False}
                for n in range(730)]
        rows += [dict(rows[0], id=730, partial=True), dict(rows[1], id=731, kind="before-change")]
        removed = set(expired(rows))
        kept = set(range(732)) - removed
        self.assertEqual(kept, {730, 731} | set(range(700, 730)) | {
            n for n in range(365, 730) if rows[n]["at"].day != 1 and
            (rows[n]["at"] + timedelta(days=1)).day == 1})
        self.assertEqual(select_snapshot(rows, start + timedelta(hours=3))["id"], 0)
        with self.assertRaises(ValueError):
            select_snapshot(rows, start - timedelta(seconds=1))

    def test_clock_and_boundaries(self):
        self.assertEqual(timestamp("2026-12-31T15:00:00Z"), timestamp("2027-01-01 00:00"))
        rows = [{"kind": "daily", "partial": False, "id": i, "at": timestamp(t)}
                for i, t in enumerate(["2026-12-31T14:59Z", "2026-12-31T15:00Z", "2027-01-01 08:00"])]
        self.assertEqual(list(expired(rows)), [1])
        rows[-1]["partial"] = True
        self.assertEqual(select_snapshot(rows, timestamp("2027-01-01 09:00"))["id"], 1)
        self.assertEqual(select_snapshot(rows, timestamp("2027-01-01 09:00"), True)["id"], 2)


@unittest.skipUnless(os.getenv("BUNKEN_BACKUP_DRILL") == "1", "opt-in restic + rclone drill")
class RestoreDrill(unittest.TestCase):
    def test_encrypted_round_trip(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            source = SampleLibrary()
            vault = {"project": source.project, "owner": OWNER, "remote": "drill",
                     "folder": "not-a-real-folder", "password": secrets.token_urlsafe(32)}
            local = "rclone:drill:" + str(home / "remote")
            with patch("bunken_backup.repository.drive_repository", return_value=local), \
                    patch.dict(os.environ, RCLONE_CONFIG_DRILL_TYPE="local",
                               RCLONE_CONFIG=str(home / "test-rclone.conf")):
                repo = Repository(home, vault)
                bad = Repository(home, dict(vault, password="wrong"))
            repo.run("init", "--repository-version", "2")
            backup = Backup(home, source, repo)
            first = source.at
            one = backup.run()
            self.assertEqual(one["file_count"], 2)
            self.assertIsNone(backup.run())
            source.at += timedelta(days=1)
            source.files[source.paths[1]] = b"new,results\n"
            two = backup.run()
            self.assertEqual(two["reused"], 1)
            self.assertEqual(source.downloads, source.paths + [source.paths[1]])
            self.assertEqual(source.structures, 1)
            source.at += timedelta(hours=2)
            self.assertEqual(backup.run(before_change=True)["reused"], 2)
            self.assertEqual(source.structures, 2)
            source.at += timedelta(hours=1)
            # Replace just the earlier daily snapshot. Pre-change and yesterday survive pruning.
            self.assertEqual(backup.run(force=True)["expired"], 1)
            self.assertEqual([s["kind"] for s in repo.snapshots()], ["daily", "before-change", "daily"])
            source.at += timedelta(days=7)
            del source.files[source.paths[0]]
            self.assertEqual(backup.run()["missing_count"], 1)
            self.assertEqual(source.structures, 3)
            self.assertNotIn("succeeded_at", source.statuses[-1])
            self.assertEqual(len(repo.snapshots()), 4)
            self.assertFalse(list(home.glob("stage-*")))
            for folder in ("remote", "objects"):
                for entry in (home / folder).rglob("*"):
                    if entry.is_file():
                        for marker in (b"synthetic paper", b"private note", OWNER.encode(), b"new,results"):
                            self.assertNotIn(marker, entry.read_bytes())
            repo.run("check", "--read-data")
            with self.assertRaises(Exception):
                bad.snapshots()
            target = home / "restored"
            manifest = restore(repo, OWNER, first + timedelta(hours=1), target)
            self.assertEqual(manifest["at"], first.isoformat())
            self.assertFalse((target / "INCOMPLETE").exists())
            data = json.loads((target / "library.json").read_bytes())
            self.assertEqual(data["tables"], source.tables)
            original = target / "files" / attachment_name(source.paths[1])
            self.assertEqual(original.read_bytes(), b"x,y\n10,20\n")
            with self.assertRaises(FileExistsError):
                restore(repo, OWNER, first, target)
            original.write_bytes(b"tampered!")
            chosen = select_snapshot(repo.snapshots(), first)
            with self.assertRaises(ValueError):
                verify_restored(target, chosen, repo.scope, OWNER)
