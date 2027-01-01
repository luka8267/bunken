from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path, PureWindowsPath
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from bunken_backup import timestamp, windows
from scripts.windows.build import profile_bytes, resolve


class WindowsClient(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.profile = self.home / "drive-profile.json"
        self.safe = {"project": "https://example.supabase.co", "public_key": "sb_publishable_test",
                     "folder": "example-folder"}
        self.profile.write_text(json.dumps(self.safe))
        self.key = self.home / "recovery.json"
        self.imported = self.home / "復元用 key.json"
        self.vault = {"project": self.safe["project"], "folder": self.safe["folder"],
                      "remote": "bunken", "password": "a" * 43,
                      "owner": "00000000-0000-4000-8000-000000000001"}
        self.imported.write_text(json.dumps(self.vault))
        self.enterContext(patch.multiple(windows, HOME=self.home, PROFILE=self.profile,
                                         KEY=self.key, LAST=self.home / "last-run.txt"))
        self.stdout = self.enterContext(redirect_stdout(StringIO()))

    def test_setup_refuses_existing_or_inaccessible_folder_before_login(self):
        with patch.object(windows, "drive_repository"), patch.object(windows, "run") as run, \
                patch("builtins.input", return_value="1"), patch.object(windows, "list_destination") as ls:
            for code, output in [(0, b"other/\r\nbunken-restic-v1/\r\n"), (1, b"")]:
                ls.return_value = subprocess.CompletedProcess([], code, output)
                windows.setup()
                run.assert_not_called()
                self.assertFalse(self.key.exists())
            self.key.write_bytes(b"existing key")
            windows.setup()
            self.assertEqual(self.key.read_bytes(), b"existing key")
            self.assertEqual(ls.call_count, 2)

    def test_initial_full_read_failure_is_visible_and_recheck_is_separate(self):
        with patch.object(windows, "run", side_effect=[0, 1, 0]) as run:
            self.assertEqual(windows.save(verify=True), 1)
            self.assertIn("保存後の検証に失敗", windows.LAST.read_text(encoding="utf-8-sig"))
            status = self.home / "last-check.txt"
            self.assertIn("検証に失敗", status.read_text(encoding="utf-8-sig"))
            self.assertEqual(windows.check(), 0)
            self.assertIn("検証済み", status.read_text(encoding="utf-8-sig"))
            self.assertEqual(run.call_args_list, [call("run"), call("check"), call("check")])

    def test_invalid_key_never_gets_persisted_or_sent_to_drive(self):
        for field, value in (("folder", "another-folder"), ("project", "https://other.supabase.co"),
                             ("remote", "not:a:remote"), ("password", "short"), ("owner", "wrong")):
            with self.subTest(field=field), patch("builtins.input", return_value=str(self.imported)), \
                    patch.object(windows, "drive_repository") as connect:
                self.imported.write_text(json.dumps(dict(self.vault, **{field: value})))
                with self.assertRaises(ValueError):
                    windows.recover()
                self.assertFalse(self.key.exists())
                connect.assert_not_called()

    def test_recovery_requires_authenticated_history_and_explicit_partial_confirmation(self):
        with patch.object(windows, "drive_repository"), patch.object(windows, "Repository") as repo, \
                patch.object(windows, "restore") as restore, \
                patch("builtins.input", side_effect=[str(self.imported), '"' + str(self.imported) + '"', "1", ""]):
            repo.return_value.snapshots.return_value = []
            windows.recover()
            self.assertFalse(self.key.exists())
            repo.return_value.snapshots.return_value = [
                {"at": timestamp("2027-01-01T01:00"), "kind": "daily", "partial": True}]
            windows.recover()
            self.assertEqual(json.loads(self.key.read_bytes()), self.vault)
            restore.assert_not_called()

    def test_daily_does_not_force_or_prompt_and_propagates_partial_status(self):
        with patch.object(windows, "prepare"), patch.object(windows, "run", return_value=2) as run, \
                patch("sys.argv", ["launcher", "--daily"]), patch("builtins.input") as prompt:
            self.assertEqual(windows.main(), 2)
            run.assert_called_once_with("run")
            prompt.assert_not_called()
            self.assertIn("一部欠落", windows.LAST.read_text(encoding="utf-8-sig"))

    def test_reconnect_refreshes_existing_remote_without_waiting_on_hidden_prompts(self):
        with patch("builtins.input", return_value="2"), patch.object(windows, "drive_repository"), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
            windows.reconnect()
            update, listing = run.call_args_list
            self.assertEqual(update.args[0][:4], ["rclone", "config", "update", "bunken"])
            self.assertIn("config_refresh_token", update.args[0])
            self.assertEqual(update.kwargs["stdin"], subprocess.DEVNULL)
            self.assertTrue(update.kwargs["capture_output"])
            self.assertEqual(listing.args[0][-1], self.safe["folder"])

    def test_task_guide_handles_unicode_spaces_and_no_secrets(self):
        root = PureWindowsPath(r"C:\Users\ユーザー A\文献 保存")
        guide = windows.task_guide(root)
        self.assertIn(f'"{root}\\runtime\\python.exe"', guide.splitlines())
        self.assertIn(str(root), guide.splitlines())
        self.assertIn("-X utf8 -B -m bunken_backup.windows --daily", guide.splitlines())
        self.assertNotIn("password", guide)

    def test_packager_rejects_extra_settings_or_signed_in_credentials(self):
        self.assertEqual(json.loads(profile_bytes(self.profile)), self.safe)
        for override in ({"password": "example"}, {"refresh_token": "example"},
                         {"public_key": "sb_secret_example"}, {"project": "http://example.supabase.co"}):
            self.profile.write_text(json.dumps(dict(self.safe, **override)))
            with self.assertRaises(ValueError):
                profile_bytes(self.profile)

    def test_packager_checks_cached_artifacts_too(self):
        (self.home / "tool.zip").write_bytes(b"unexpected content")
        with self.assertRaises(ValueError):
            resolve(self.home, "tool.zip", {"sha256": "a" * 64}, fetch=False)
