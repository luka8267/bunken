"""Capture, verify, commit, then rotate. Recovery never connects to Supabase."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import subprocess
import tempfile

from . import JST, TABLES, digest, encode, timestamp
from .files import ObjectCache, checksum, stage_files
from .repository import select_snapshot
from .review import attachment_name, write_review
from .source import missing_references, validate_export


def capture_schema(source, repo, previous, at, service):
    if previous:
        raw = repo.dump(previous["id"], "structure.json")
        old = json.loads(raw)
        age = at.date() - timestamp(old["at"]).date()
        if timedelta() <= age < timedelta(days=7) and old.get("service") == service:
            return raw
    catalog = source.structure()
    if set(catalog) != TABLES or not all(t["columns"] for t in catalog.values()):
        raise ValueError("incomplete schema")
    result = {"at": at.isoformat(), "catalog": catalog, "service": service}
    if service:
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", service):
            raise ValueError("service name")
        dump = subprocess.run([
            "pg_dump", "--dbname=service=" + service, "--schema=public", "--schema-only",
            "--no-owner", "--no-password", "--encoding=UTF8", "--lock-wait-timeout=30s",
        ], check=True, capture_output=True, timeout=600)
        result["sql"] = dump.stdout.decode("utf-8")
        if "CREATE TABLE public.items" not in result["sql"]:
            raise ValueError("unexpected schema")
    return encode(result)


class Backup:
    def __init__(self, home, source, repo, service=None):
        self.home = home
        self.source = source
        self.repo = repo
        self.service = service
        self.phase = "repository"

    def run(self, before_change=False, force=False):
        snapshots = self.repo.snapshots()
        self.phase = "source"
        raw = self.source.export()
        export = json.loads(raw)
        inventory = validate_export(export, self.source.owner)
        at = timestamp(export["captured_at"])
        kind = "before-change" if before_change else "daily"
        if not force and not before_change and any(
            s["kind"] == "daily" and not s["partial"] and s["at"].date() == at.date()
            for s in snapshots
        ):
            return None
        missing = missing_references(export["tables"], inventory)
        self.phase = "structure"
        previous = snapshots[0] if snapshots and not before_change else None
        structure = capture_schema(self.source, self.repo, previous, at, self.service)
        self.phase = "storage"
        cache = ObjectCache(self.home)
        with tempfile.TemporaryDirectory(dir=self.home, prefix="stage-") as name:
            folder = Path(name)
            files, hits = stage_files(folder / "files", self.source, inventory, cache)
            # Fail closed if a Storage object was replaced during the transfer.
            if len(files) > hits:
                current = validate_export(json.loads(self.source.export()), self.source.owner)
                if any(current.get(key) != item for key, item in inventory.items()):
                    raise ValueError("object changed")
            manifest = encode({
                "format": 1, "scope": self.repo.scope, "at": at.isoformat(), "kind": kind,
                "library_sha256": digest(raw), "structure_sha256": digest(structure),
                "files": files, "missing": missing,
            })
            (folder / "library.json").write_bytes(raw)
            (folder / "structure.json").write_bytes(structure)
            (folder / "manifest.json").write_bytes(manifest)
            self.phase = "repository"
            pending = self.repo.backup(folder, at)
            self.phase = "verify"
            self.repo.run("check", "--quiet")
            if self.repo.dump(pending, "manifest.json") != manifest:
                raise ValueError("manifest mismatch")
            self.repo.publish(pending, at, kind, bool(missing))
        saved = self.repo.snapshots()
        if not any(s["at"] == at and s["kind"] == kind and s["partial"] == bool(missing)
                   for s in saved):
            raise ValueError("not committed")
        status = {
            "attempted_at": datetime.now(JST).isoformat(), "structure_at": json.loads(structure)["at"],
            "file_count": len(files), "missing_count": len(missing),
            "error_code": "missing" if missing else None,
        }
        removed = 0
        if not missing:
            status["succeeded_at"] = at.isoformat()
            self.phase = "retention"
            if not before_change:
                removed = self.repo.retain(saved)
            cache.expire()
        self.phase = "status"
        self.source.status(**status)
        return dict(status, reused=hits, expired=removed)


def verify_restored(folder, chosen, scope, owner):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    raw = (folder / "library.json").read_bytes()
    structure = (folder / "structure.json").read_bytes()
    if (manifest["format"] != 1 or manifest["scope"] != scope
            or timestamp(manifest["at"]) != chosen["at"] or manifest["kind"] != chosen["kind"]
            or digest(raw) != manifest["library_sha256"] or digest(structure) != manifest["structure_sha256"]):
        raise ValueError("manifest")
    export = json.loads(raw)
    inventory = validate_export(export, owner)
    if (timestamp(export["captured_at"]) != chosen["at"] or set(inventory) != set(manifest["files"])
            or bool(manifest["missing"]) != chosen["partial"]
            or missing_references(export["tables"], inventory) != manifest["missing"]):
        raise ValueError("inventory")
    for name, item in inventory.items():
        path = folder / "files" / attachment_name(name)
        if (not path.is_file() or path.is_symlink() or path.stat().st_size != item["size"]
                or checksum(path) != manifest["files"][name]):
            raise ValueError("file mismatch")
    return manifest


def restore(repo, owner, until, target, allow_partial=False):
    chosen = select_snapshot(repo.snapshots(), until, allow_partial)
    target.mkdir(mode=0o700, exist_ok=False)
    marker = target / "INCOMPLETE"
    marker.touch()
    repo.run("restore", chosen["id"], "--verify", "--overwrite", "never", "--target", str(target))
    manifest = verify_restored(target, chosen, repo.scope, owner)
    schema = json.loads((target / "structure.json").read_bytes())
    if "sql" in schema:
        with (target / "schema.sql").open("x", encoding="utf-8") as stream:
            stream.write(schema["sql"])
    write_review(target, manifest)
    marker.unlink()
    return manifest
