import argparse
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backup_status import messages
from bunken_backup import TABLES, encode, private_write, timestamp
from bunken_backup.__main__ import alert, execute, run_backup
from bunken_backup.backup import Backup, capture_schema
from bunken_backup.repository import Repository, drive_repository
from bunken_backup.review import attachment_name, write_review
from bunken_backup.source import Supabase, check_project, public_key, validate_export


UID = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
PROJECT = "https://example.supabase.co"
KEY = "sb_publishable_test"


class BackupSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.vault = {"owner": UID, "project": PROJECT, "remote": "example",
                      "password": "not-for-logs", "folder": "abcdefghijkl"}
        self.source = Supabase(self.home, PROJECT, KEY, UID)
        self.source.http = Mock()
        self.at = timestamp("2027-01-01T10:00")
        self.export = {"tables": {t: [] for t in TABLES}, "objects": [], "format": 1,
                       "owner": UID, "captured_at": self.at.isoformat()}

    def test_public_keys_and_supabase_url_only(self):
        self.assertTrue(public_key(KEY))
        self.assertTrue(public_key("a.eyJyb2xlIjoiYW5vbiJ9.z"))
        for key in ["sb_secret_example", "a.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.z", "a.bad.abc"]:
            self.assertFalse(public_key(key))
        for project in ["http://foo.supabase.co", PROJECT + ".evil", PROJECT + "@evil.co", "localhost"]:
            with self.assertRaises(ValueError):
                check_project(project)

    def test_rotated_session_only_saved_for_same_account(self):
        response = self.source.http.request.return_value
        response.status_code = 200
        response.json.return_value = {"access_token": "short-lived", "refresh_token": "new",
                                      "user": {"id": UID}}
        self.source.login(email="test@example.org", password="do-not-store")
        path = self.home / "session.json"
        self.assertEqual(json.loads(path.read_bytes()), {"key": KEY, "refresh_token": "new"})
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        response.json.return_value = {"access_token": "short", "refresh_token": "other",
                                      "user": {"id": OTHER}}
        with self.assertRaises(ValueError):
            self.source.login(refresh_token="new")
        self.assertEqual(json.loads(path.read_bytes())["refresh_token"], "new")

    def test_http_redirect_and_incomplete_transfer(self):
        obj = {"name": UID + "/pdfs/x y?z.pdf", "size": 3, "etag": "v1"}
        response = self.source.http.request.return_value
        response.status_code = 302
        with self.assertRaises(RuntimeError):
            self.source.download(obj, self.home / "test")
        args, kwargs = self.source.http.request.call_args
        self.assertIn("/object/authenticated/paper-pdfs/" + UID + "/pdfs/x%20y%3Fz.pdf", args[1])
        self.assertFalse(kwargs["allow_redirects"])
        response.status_code = 200
        stream = Mock(headers={"ETag": '"v1"'})
        stream.iter_content.return_value = [b"a"]
        self.source.http.request.return_value = Mock(status_code=200, __enter__=Mock(return_value=stream),
                                                     __exit__=Mock(return_value=False))
        with self.assertRaisesRegex(ValueError, "short"):
            self.source.download(obj, self.home / "short")
        stream.headers["ETag"] = '"v2"'
        with self.assertRaisesRegex(ValueError, "changed"):
            self.source.download(obj, self.home / "other")

    def test_owner_bounds_and_malformed_inventory(self):
        for wrong in (dict(self.export, owner=OTHER), dict(self.export, tables={}),
                      dict(self.export, tables=dict(self.export["tables"], items=[{"user_id": OTHER}]))):
            with self.assertRaises(ValueError):
                validate_export(wrong, UID)
        for name in [OTHER + "/file", UID + "/../file", UID + "/", UID + "/a\\b", "/etc/file"]:
            with self.assertRaises(ValueError):
                validate_export(dict(self.export, objects=[{"name": name, "size": 10}]), UID)
        with self.assertRaises(ValueError):
            validate_export(dict(self.export, objects=[{"name": UID + "/a", "size": 10}] * 2), UID)

    def test_schema_refresh_boundaries_and_failure(self):
        source, repo = Mock(), Mock()
        source.structure.return_value = {t: {"columns": ["id"]} for t in TABLES}
        previous = {"id": "sample"}
        raw = encode({"at": "2026-12-26T23:59+09:00", "catalog": source.structure.return_value})
        repo.dump.return_value = raw
        self.assertEqual(capture_schema(source, repo, previous, self.at, None), raw)
        source.structure.assert_not_called()
        capture_schema(source, repo, previous, timestamp("2027-01-02T00:01+09:00"), None)
        source.structure.assert_called_once()
        with self.assertRaises(ValueError):
            capture_schema(source, repo, None, self.at, "bad --connection")

    def test_no_publish_no_cleanup_when_verification_fails(self):
        source, repo = Mock(owner=UID), Mock(scope="test")
        source.export.return_value = encode(self.export)
        source.structure.return_value = {t: {"columns": ["id"]} for t in TABLES}
        repo.snapshots.return_value = []
        repo.dump.return_value = b"unexpected"
        with patch("bunken_backup.backup.ObjectCache"), self.assertRaisesRegex(ValueError, "manifest"):
            Backup(self.home, source, repo).run()
        repo.publish.assert_not_called()
        repo.retain.assert_not_called()
        source.status.assert_not_called()
        self.assertEqual(list(self.home.glob("stage-*")), [])

    def test_repository_is_drive_only_and_does_not_inherit_other_restic_settings(self):
        with patch("bunken_backup.repository.subprocess.run", return_value=Mock(stdout="example: local\n")):
            with self.assertRaises(ValueError):
                drive_repository("example", self.vault["folder"])
        with patch("bunken_backup.repository.subprocess.run", return_value=Mock(stdout="example: drive\n")), \
                patch.dict(os.environ, {"RESTIC_PASSWORD_COMMAND": "never-run",
                                       "BUNKEN_BACKUP_WEBHOOK": "private", "PGPASSWORD": "private"}):
            repo = Repository(self.home, self.vault)
            self.assertEqual(repo.env["RESTIC_REPOSITORY"], "rclone:example:bunken-restic-v1")
            self.assertEqual(repo.env["RCLONE_CONFIG_EXAMPLE_ROOT_FOLDER_ID"], self.vault["folder"])
            for key in ("RESTIC_PASSWORD_COMMAND", "BUNKEN_BACKUP_WEBHOOK", "PGPASSWORD"):
                self.assertNotIn(key, repo.env)

    def test_browser_connection_is_opt_in_and_never_overwrites_an_existing_remote(self):
        with patch("bunken_backup.repository.subprocess.run") as run:
            run.return_value.stdout = "example: local\n"
            with self.assertRaises(ValueError):
                drive_repository("example", self.vault["folder"], connect=True)
            run.assert_called_once()
            run.reset_mock()
            run.side_effect = [Mock(stdout=""), Mock(), Mock(stdout="example: drive\n")]
            with redirect_stdout(StringIO()):
                drive_repository("example", self.vault["folder"], connect=True)
            self.assertEqual(run.call_args_list[1].args[0][:4], ["rclone", "config", "create", "example"])
            self.assertTrue(run.call_args_list[1].kwargs["capture_output"])

    def test_setup_and_init_never_replace_key(self):
        profile = self.home / "profile.json"
        private_write(profile, encode({"project": PROJECT, "folder": self.vault["folder"], "public_key": KEY}))
        opts = argparse.Namespace(command="setup", profile=profile, remote="example", folder=None,
                                  pg_service=None, connect=False)
        with patch("bunken_backup.__main__.drive_repository"), patch("bunken_backup.__main__.Repository") as repo, \
                patch("bunken_backup.__main__.login", return_value=UID), redirect_stdout(StringIO()), \
                redirect_stderr(StringIO()):
            self.assertEqual(execute(opts, self.home), 0)
            initial = (self.home / "recovery.json").read_bytes()
            self.assertEqual(execute(opts, self.home), 1)
            repo.return_value.run.assert_called_once()
            self.assertEqual((self.home / "recovery.json").read_bytes(), initial)
            self.assertNotIn(KEY, initial.decode())

    def test_failure_redacts_secrets_preserves_last_success_and_sends_generic_alert(self):
        private_write(self.home / "recovery.json", encode(self.vault))
        log = StringIO()
        with patch("bunken_backup.__main__.Supabase.refresh") as refresh, \
                patch("bunken_backup.__main__.Repository", side_effect=RuntimeError("not-for-logs")), \
                patch.dict(os.environ, BUNKEN_BACKUP_WEBHOOK="https://example.invalid/secret"), \
                patch("requests.post", return_value=Mock(status_code=200)) as post, redirect_stderr(log):
            self.assertEqual(run_backup(self.home, Mock()), 1)
            update = refresh.return_value.status.call_args.kwargs
            self.assertEqual(update["error_code"], "repository")
            self.assertNotIn("succeeded_at", update)
            post.assert_called_once()
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertNotIn("not-for-logs", log.getvalue() + str(post.call_args.kwargs))
            self.assertNotIn(UID, str(post.call_args.kwargs))
        with patch.dict(os.environ, BUNKEN_BACKUP_WEBHOOK="http://example.invalid"), \
                patch("requests.post") as post, redirect_stderr(log):
            alert("source")
            post.assert_not_called()

    def test_report_and_review_index_are_safe(self):
        report = {"succeeded_at": "2026-12-28", "missing_count": 3, "error_code": "missing"}
        entries = messages(report, self.at)
        self.assertTrue(any("36時間" in s for level,s in entries if level == "warning"))
        self.assertTrue(any("3 件" in s for level,s in entries if level == "warning"))
        self.assertEqual(messages(None, self.at)[0][0], "info")
        bad = UID + "/pdfs/<script>alert(1)</script>.exe"
        write_review(self.home, {"at": "now", "files": {bad: "a"}, "missing": [bad]})
        index = (self.home / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", index)
        self.assertTrue(attachment_name(bad).endswith(".bin"))
        self.assertIn(attachment_name(bad), index)
