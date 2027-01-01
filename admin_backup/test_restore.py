import base64
from hashlib import sha256
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from restore import PART, TABLES, restore


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.secret = secrets.token_bytes(32)
        self.key = self.secret.hex()
        self.tag = sha256(self.secret).hexdigest()[:16]
        self.target = self.root / "new folder"
        self.snap = self.root / "archive"
        self.snap.mkdir()
        self.when = "2027-01-01T00:01:02.345Z"
        self.db = {
            "format": 1, "capturedAt": "2027-01-01T09:01:02.345678+09:00",
            "accounts": [{"id": "one"}, {"id": "two"}],
            "tables": {table: [{"id": 933694301588490651}] for table in TABLES},
            "objects": [], "missing": ["lost.pdf"], "schema": {"tables": sorted(TABLES)}
        }
        self.chunks = []
        self.pieces = []
        self.add("one/文献.pdf", b"%PDF-Test", "application/pdf")
        self.add('<img src=x>/../../escaped', b"abc", "text/html")
        self.add("two/empty", b"", "text/plain")

    def encode(self, name, message):
        nonce = secrets.token_bytes(12)
        aad = f"bunken-admin/1/{self.tag}/{name}".encode()
        return nonce + AESGCM(self.secret).encrypt(nonce, message, aad)

    def add(self, name, body, content_type):
        identifier = sha256(name.encode()).hexdigest()
        self.db["objects"].append(dict(name=name, id=identifier, mimetype=content_type,
                                       bucket="paper-pdfs", bytes=len(body)))
        for i in range(max(1, (len(body) + PART - 1) // PART)):
            p = identifier + "-" + str(i)
            buf = self.encode("object/" + p, body[PART*i:PART*(i+1)])
            self.chunks.append(dict(id=p, bytes=len(buf)))
            path = self.snap / f"object-{self.tag}-{p}-{sha256(buf).hexdigest()}.bkn"
            path.write_bytes(buf)
            self.pieces.append(path)

    def snapshot(self, **changes):
        blob = self.encode("snapshot/" + self.when, json.dumps(self.db).encode())
        doc = dict(format=1, tag=self.tag, at=self.when, accounts=2, tables=len(TABLES),
                   rows=len(TABLES), files=len(self.db["objects"]), missing=1,
                   bytes=sum(m["bytes"] for m in self.db["objects"]), chunks=self.chunks,
                   payload=base64.b64encode(blob).decode())
        raw = json.dumps(dict(doc, **changes)).encode()
        path = self.snap / f"snapshot-20270101000102345-{self.tag}-{sha256(raw).hexdigest()}.bks"
        path.write_bytes(raw)
        return path

    def test_partial_and_multiple_users_empty_and_multipart_round_trip(self):
        data = b"x" * PART + b"end"
        self.add("two/long.bin", data, "application/octet-stream")
        result = restore(self.snapshot(), self.key, self.target)
        self.assertEqual((result["accounts"], result["missing"], result["files"]), (2, 1, 4))
        self.assertFalse((self.target / "INCOMPLETE").exists())
        self.assertEqual(json.loads((self.target / "library.json").read_bytes()), self.db)
        mapping = json.loads((self.target / "storage-map.json").read_bytes())
        self.assertEqual((self.target / mapping[-1]["file"]).read_bytes(), data)
        self.assertEqual((self.target / mapping[2]["file"]).stat().st_size, 0)
        self.assertNotIn("<img", (self.target / "index.html").read_text("utf-8"))
        self.assertFalse((self.root / "escaped").exists())

    def test_wrong_key_and_changed_inventory_create_no_plaintext(self):
        with self.assertRaises(ValueError):
            restore(self.snapshot(), "ff"*32, self.target)
        with self.assertRaises(ValueError):
            restore(self.snapshot(files=0), self.key, self.target)
        self.assertFalse(self.target.exists())

    def test_damage_even_with_recomputed_outer_checksum_leaves_incomplete_marker(self):
        name = self.pieces[0]
        data = bytearray(name.read_bytes())
        data[-1] ^= 1
        dest = name.with_name(name.name[:-68] + sha256(data).hexdigest() + ".bkn")
        name.rename(dest)
        dest.write_bytes(data)
        with self.assertRaises(InvalidTag):
            restore(self.snapshot(), self.key, self.target)
        self.assertTrue((self.target / "INCOMPLETE").is_file())
        self.assertFalse((self.target / "index.html").exists())

    def test_missing_part_does_not_publish_a_restore(self):
        self.pieces[1].rename(self.root / "missing")
        with self.assertRaises(ValueError):
            restore(self.snapshot(), self.key, self.target)
        self.assertFalse(self.target.exists())

    def test_never_overwrite_existing_directory(self):
        self.target.mkdir()
        with self.assertRaises(FileExistsError):
            restore(self.snapshot(), self.key, self.target)
        self.assertEqual(list(self.target.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
