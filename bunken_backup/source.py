"""User-scoped Supabase access. No service-role key or database password."""

import base64
import json
import re
from urllib.parse import quote
from uuid import UUID

from . import TABLES, encode, private_write


def public_key(key):
    if key.startswith("sb_publishable_"):
        return True
    try:
        header, payload, signature = key.split(".")
        return json.loads(base64.urlsafe_b64decode(payload + "===")).get("role") == "anon"
    except (ValueError, AttributeError, TypeError):
        return False


def check_project(project):
    if not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co", project):
        raise ValueError("project")


def validate_export(export, owner):
    if (export["format"] != 1 or export["owner"] != owner or str(UUID(owner)) != owner
            or set(export["tables"]) != TABLES or not isinstance(export["objects"], list)):
        raise ValueError("scope")
    for name, rows in export["tables"].items():
        if not isinstance(rows, list):
            raise ValueError("table")
        for row in rows:
            if (name == "profiles" and row["id"] != owner) or row.get("user_id", owner) != owner:
                raise ValueError("row owner")
    # Storage names are never interpreted as local paths.
    inventory = {}
    for item in export["objects"]:
        path = item["name"]
        if (not path.startswith(owner + "/") or "\\" in path or path in inventory
                or any(p in {"", ".", ".."} for p in path.split("/"))
                or any(ord(ch) < 32 for ch in path)
                or type(item["size"]) is not int or item["size"] < 0):
            raise ValueError("object")
        inventory[path] = item
    return inventory


def missing_references(tables, inventory):
    refs = {r.get(field) for name, field in (
        ("papers", "pdf_path"), ("papers", "supporting_path"), ("attachments", "storage_path")
    ) for r in tables[name]}
    return sorted(path for path in refs if path and path not in inventory)


class Supabase:
    def __init__(self, home, project, key, owner=None):
        import requests
        check_project(project)
        if not public_key(key):
            raise ValueError("public key required")
        self.project = project
        self.key = key
        self.owner = owner
        self.session_file = home / "session.json"
        self.http = requests.Session()
        self.http.headers.update({"apikey": key})

    def request(self, method, path, **kwargs):
        response = self.http.request(method, self.project + path, timeout=(10, 120),
                                     allow_redirects=False, **kwargs)
        if not 200 <= response.status_code < 300:
            response.close()
            raise RuntimeError("Supabase HTTP error")
        return response

    def login(self, **credentials):
        grant = "refresh_token" if "refresh_token" in credentials else "password"
        result = self.request("POST", "/auth/v1/token?grant_type=" + grant, json=credentials).json()
        owner = str(UUID(result["user"]["id"]))
        if self.owner and owner != self.owner:
            raise ValueError("wrong account")
        self.owner = owner
        private_write(self.session_file, encode({
            "key": self.key, "refresh_token": result["refresh_token"],
        }))
        self.http.headers.update({"Authorization": "Bearer " + result["access_token"]})

    @classmethod
    def refresh(cls, home, vault):
        session = json.loads((home / "session.json").read_bytes())
        source = cls(home, vault["project"], session["key"], vault["owner"])
        source.login(refresh_token=session["refresh_token"])
        return source

    def export(self):
        # Write the server's original JSON bytes to preserve all numeric precision.
        return self.request("POST", "/rest/v1/rpc/bunken_backup_export", json={}).content

    def structure(self):
        return self.request("POST", "/rest/v1/rpc/bunken_backup_structure", json={}).json()

    def download(self, item, target):
        path = "/storage/v1/object/authenticated/paper-pdfs/" + quote(item["name"], safe="/")
        with self.request("GET", path, stream=True, headers={"Accept-Encoding": "identity"}) as response:
            etag = response.headers.get("ETag")
            if etag and item.get("etag") and etag.strip('"') != item["etag"].strip('"'):
                raise ValueError("object changed")
            size = 0
            with target.open("xb") as stream:
                for chunk in response.iter_content(1024 * 1024):
                    size += len(chunk)
                    if size > item["size"]:
                        raise ValueError("object overrun")
                    stream.write(chunk)
            if size != item["size"]:
                raise ValueError("short read")

    def status(self, **values):
        self.request("POST", "/rest/v1/bunken_backup_status?on_conflict=user_id",
                     headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                     json={"user_id": self.owner, **values})
