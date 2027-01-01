"""Authenticated local cache for unchanged Storage versions. Safe to discard."""

import hashlib
from pathlib import Path
import re

from . import digest, encode, private_write
from .review import attachment_name


def checksum(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class ObjectCache:
    # Fernet buffers the whole file. Stream larger objects and let restic deduplicate them.
    MAX_BYTES = 64 * 1024 * 1024

    def __init__(self, home):
        from cryptography.fernet import Fernet, InvalidToken
        self.folder = home / "objects"
        self.folder.mkdir(mode=0o700, exist_ok=True)
        key = home / "cache.key"
        if not key.exists():
            private_write(key, Fernet.generate_key())
        self.cipher = Fernet(key.read_bytes())
        self.invalid_token = InvalidToken
        self.current = set()

    def stage(self, source, item, target):
        if not item.get("version") or item["size"] > self.MAX_BYTES:
            source.download(item, target)
            return False
        identity = digest(encode([source.project, item]))
        entry = self.folder / identity
        self.current.add(identity)
        try:
            data = self.cipher.decrypt(entry.read_bytes())
            if data[:64] == identity.encode() and len(data) == item["size"] + 64:
                target.write_bytes(data[64:])
                return True
        except (FileNotFoundError, self.invalid_token):
            pass
        source.download(item, target)
        private_write(entry, self.cipher.encrypt(identity.encode() + target.read_bytes()))
        return False

    def expire(self):
        for entry in self.folder.iterdir():
            if re.fullmatch("[0-9a-f]{64}", entry.name) and entry.name not in self.current:
                entry.unlink()


def stage_files(folder, source, inventory, cache):
    folder.mkdir(mode=0o700)
    files = {}
    hits = 0
    for name, item in inventory.items():
        # Never materialize a user-controlled path, even during restore.
        target = folder / attachment_name(name)
        hits += cache.stage(source, item, target)
        if target.stat().st_size != item["size"]:
            raise ValueError("file size")
        files[name] = checksum(target)
    return files, hits
