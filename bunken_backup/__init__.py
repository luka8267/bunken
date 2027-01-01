"""Personal bunken backups. No Drive or database credentials in Streamlit."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile

JST = timezone(timedelta(hours=9))
TABLES = frozenset("""
    profiles papers items creators attachments tags paper_tags item_tags collections
    collection_papers collection_items documents document_citations pdf_annotations
    duplicate_merge_backups
""".split())


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=JST)
    return stamp.astimezone(JST)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def private_write(path: Path, data: bytes):
    """Replace rotating credentials and cache entries atomically, never world-readable."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except Exception:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
