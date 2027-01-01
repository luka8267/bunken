"""Dedicated encrypted restic repository, transported by the user's rclone remote."""

from datetime import datetime
import json
import os
import re
import subprocess

from . import JST, digest, timestamp


def scope(vault):
    return "bunken-v1-" + digest((vault["project"] + "/" + vault["owner"]).encode())[:24]


def drive_repository(remote, folder, connect=False):
    if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{1,40}", remote)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{10,150}", folder)):
        raise ValueError("drive")
    remotes = subprocess.run(["rclone", "listremotes", "--long"], capture_output=True,
                             timeout=30, check=True, text=True).stdout
    entries = [line.split() for line in remotes.splitlines()]
    if connect and not any(row and row[0].lower() == remote.lower() + ":" for row in entries):
        # The folder was made outside rclone. drive.file only sees rclone-created files.
        # The operator explicitly requests OAuth locally. Never print the returned token.
        print("ブラウザで Google の接続を確認してください。既存フォルダ用の Drive 権限を求めます。")
        subprocess.run(["rclone", "config", "create", remote, "drive", "scope", "drive",
                        "root_folder_id", folder, "config_is_local", "true"],
                       capture_output=True, timeout=300, check=True)
        return drive_repository(remote, folder)
    if [remote + ":", "drive"] not in entries:
        raise ValueError("rclone drive required")
    return "rclone:" + remote + ":bunken-restic-v1"


def expired(snapshots):
    """Union of the newest snapshot on 30 dates and in 12 months, in Japan time."""
    days, months = set(), set()
    for snap in sorted(snapshots, key=lambda s: s["at"], reverse=True):
        if snap["kind"] != "daily" or snap["partial"]:
            continue
        day = snap["at"].astimezone(JST).date()
        month = (day.year, day.month)
        keep_day = day not in days and len(days) < 30
        keep_month = month not in months and len(months) < 12
        if not keep_day and not keep_month:
            yield snap["id"]
        days.add(day)
        months.add(month)


def select_snapshot(snapshots, at, allow_partial=False):
    matches = [s for s in snapshots if s["at"] <= at and (allow_partial or not s["partial"])]
    if not matches:
        raise ValueError("no matching backup")
    return max(matches, key=lambda s: s["at"])


class Repository:
    def __init__(self, home, vault):
        self.scope = scope(vault)
        remote = vault["remote"]
        repo = drive_repository(remote, vault["folder"])
        # Keep other restic settings (including password commands) out of this repository.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(
            ("RESTIC_", "PG", "BUNKEN_", "SUPABASE_"))}
        self.env.update({
            "RESTIC_REPOSITORY": repo,
            "RESTIC_PASSWORD": vault["password"],
            "RESTIC_CACHE_DIR": str(home / "restic-cache"),
            f"RCLONE_CONFIG_{remote.upper()}_ROOT_FOLDER_ID": vault["folder"],
            "TZ": "Asia/Tokyo",
        })

    def run(self, *args, cwd=None):
        return subprocess.run(
            ["restic", "--retry-lock", "1m", *args], cwd=cwd, env=self.env,
            check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=10800,
        ).stdout

    def snapshots(self):
        result = []
        for row in json.loads(self.run("snapshots", "--tag", self.scope, "--json")):
            tags = set(row["tags"])
            if "pending" in tags or self.scope not in tags:
                continue
            kind, = tags & {"daily", "before-change"}
            outcome, = tags & {"complete", "partial"}
            when, = [tag[3:] for tag in tags if tag.startswith("at-")]
            if not re.fullmatch("[0-9a-f]{64}", row["id"]):
                raise ValueError("snapshot id")
            result.append({"at": timestamp(when), "id": row["id"], "kind": kind,
                           "partial": outcome == "partial"})
        return sorted(result, key=lambda s: s["at"], reverse=True)

    def dump(self, snapshot_id, filename):
        return self.run("dump", snapshot_id, "/" + filename)

    def backup(self, folder, at):
        raw = self.run("backup", "--host", "bunken", "--json", "--tag", self.scope + ",pending",
                       "--time", at.astimezone(JST).strftime("%Y-%m-%d %H:%M:%S"), ".", cwd=folder)
        summary = json.loads(raw.splitlines()[-1])
        if not re.fullmatch("[0-9a-f]{64}", summary["snapshot_id"]):
            raise ValueError("pending snapshot")
        return summary["snapshot_id"]

    def publish(self, pending_id, at: datetime, kind, partial):
        tags = [self.scope, kind, "partial" if partial else "complete", "at-" + at.isoformat()]
        self.run("tag", "--set", ",".join(tags), pending_id)

    def retain(self, snapshots):
        ids = list(expired(snapshots))
        if ids:
            self.run("forget", "--prune", *ids)
        return len(ids)
