"""Offline administrator recovery. No network client, database connection, or live writes."""

import argparse
from base64 import b64decode
from datetime import datetime, timedelta, timezone
from getpass import getpass
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

JST = timezone(timedelta(hours=9))
PART = 8 * 1024 * 1024
SNAP = re.compile(r"snapshot-(\d{17})-([0-9a-f]{16})-([0-9a-f]{64})\.bks")
OBJECT = re.compile(r"object-([0-9a-f]{16})-([0-9a-f]{64}-\d{1,4})-([0-9a-f]{64})\.bkn")
TABLES = set("""profiles papers items creators attachments tags paper_tags item_tags collections
collection_papers collection_items documents document_citations pdf_annotations duplicate_merge_backups
bunken_backup_status""".split())


def ensure(condition):
    if not condition:
        raise ValueError("inconsistent backup")


def digest(data):
    return sha256(data).hexdigest()


def verified(path, checksum, limit):
    ensure(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit)
    data = path.read_bytes()
    ensure(digest(data) == checksum)
    return data


def open_snapshot(path):
    stamp, tag, checksum = SNAP.fullmatch(path.name).groups()
    data = json.loads(verified(path, checksum, 64 * 1024 * 1024))
    ensure(data["format"] == 1 and data["tag"] == tag)
    ensure(re.sub(r"\D", "", data["at"]) == stamp)
    ensure(datetime.fromisoformat(data["at"]).utcoffset() == timedelta())
    return data


def decrypt(cipher, tag, purpose, blob):
    aad = f"bunken-admin/1/{tag}/{purpose}".encode()
    return cipher.decrypt(blob[:12], blob[12:], aad)


def decode(snapshot, secret):
    ensure(re.fullmatch("[0-9a-f]{64}", secret))
    secret = bytes.fromhex(secret)
    tag = digest(secret)[:16]
    ensure(tag == snapshot["tag"])
    cipher = AESGCM(secret)
    data = decrypt(cipher, tag, "snapshot/" + snapshot["at"], b64decode(snapshot["payload"], validate=True))
    db = json.loads(data)
    ensure(db["format"] == 1 and set(db["tables"]) == TABLES and set(db["schema"]["tables"]) == TABLES)
    stamp = datetime.fromisoformat(db["capturedAt"]).astimezone(timezone.utc)
    ensure(stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z") == snapshot["at"])
    ensure(len(db["accounts"]) == snapshot["accounts"] and len(db["tables"]) == snapshot["tables"])
    ensure(sum(len(rows) for rows in db["tables"].values()) == snapshot["rows"])
    ensure(len(db["objects"]) == snapshot["files"] and len(db["missing"]) == snapshot["missing"])
    ensure(sum(o["bytes"] for o in db["objects"]) == snapshot["bytes"])
    ensure(len(set(o["id"] for o in db["objects"])) == len(db["objects"]))
    expected = []
    for item in db["objects"]:
        ensure(re.fullmatch("[0-9a-f]{64}", item["id"]) and item["bucket"] == "paper-pdfs")
        ensure(type(item["bytes"]) is int and item["bytes"] >= 0)
        for index in range(max(1, (item["bytes"] + PART - 1) // PART)):
            expected.append({"id": item["id"] + "-" + str(index),
                             "bytes": min(PART, item["bytes"] - PART * index) + 28})
    ensure(expected == snapshot["chunks"])
    return db, data, cipher


def file_index(folder, tag):
    index = {}
    for f in folder.iterdir():
        m = OBJECT.fullmatch(f.name)
        if not m or m[1] != tag:
            continue
        ensure(m[2] not in index)
        index[m[2]] = (f, m[3])
    return index


def review(db, mapping):
    rows = []
    for item in mapping:
        # The link target consists only of the verified hex ID and a controlled extension.
        rows.append('<tr><td>' + escape(item["bucket"]) + '</td><td><a href="' + item["file"] +
                    '">' + escape(item["name"]) + '</a></td><td>' + str(item["bytes"]) + '</td></tr>')
    missing = "".join("<li>" + escape(path) + "</li>" for path in db["missing"])
    return """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>bunken 管理者復元</title>
<style>body{font:16px/1.65 sans-serif;max-width:1080px;margin:auto;padding:2em;color:#143e45}
th,td{padding:.4em;border-bottom:1px solid #cededc;text-align:left;overflow-wrap:anywhere}
a{color:#006858}h2{margin-top:1.8em}strong{color:#753012}</style><h1>bunken 管理者復元</h1>
<strong>全利用者の平文データを含みます。共有しないでください。</strong><p>""" + (
        f'アカウント {len(db["accounts"])} 件 ／ ファイル {len(mapping)} 件'
        f' ／ 元データの欠落 {len(db["missing"])} 件</p>'
        '<p><a href="library.json">文献・引用・アカウント対応情報と構造</a>　'
        '<a href="storage-map.json">元の保存先と復元したファイルの対応</a></p>'
        '<h2>元の保存先にない参照</h2><ul>' + missing + '</ul><h2>検証済みのファイル</h2>'
        '<table><tr><th>保存先</th><th>元のパス</th><th>バイト</th></tr>' + "".join(rows) + '</table></html>')


def restore(snapshot_path, secret, target):
    manifest = open_snapshot(snapshot_path)
    db, data, cipher = decode(manifest, secret)
    tag = manifest["tag"]
    parts = file_index(snapshot_path.parent, tag)
    ensure(all(o["id"] in parts for o in manifest["chunks"]))
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    marker = target / "INCOMPLETE"
    marker.touch(exist_ok=False)
    (target / "files").mkdir(mode=0o700)
    mapping = []
    for item in db["objects"]:
        suffix = ".pdf" if item.get("mimetype") == "application/pdf" else ".bin"
        rel = "files/" + item["id"] + suffix
        local = target / rel
        state = sha256()
        with local.open("xb") as output:
            for n in range(max(1, (item["bytes"] + PART - 1) // PART)):
                name = item["id"] + "-" + str(n)
                f, checksum = parts[name]
                blob = verified(f, checksum, PART + 28)
                chunk = decrypt(cipher, tag, "object/" + name, blob)
                ensure(len(chunk) == min(PART, item["bytes"] - PART * n))
                state.update(chunk)
                output.write(chunk)
        ensure(local.stat().st_size == item["bytes"])
        with local.open("rb") as readback:
            check = sha256()
            for block in iter(lambda: readback.read(1024 * 1024), b""):
                check.update(block)
            ensure(check.digest() == state.digest())
        mapping.append(dict(item, file=rel, sha256=state.hexdigest()))
    for name, body in (("library.json", data),
                       ("storage-map.json", json.dumps(mapping, ensure_ascii=False, indent=2).encode()),
                       ("index.html", review(db, mapping).encode())):
        with (target / name).open("xb") as f:
            f.write(body)
        ensure((target / name).read_bytes() == body)
    marker.unlink()
    return {k: manifest[k] for k in ("at", "accounts", "tables", "files", "missing")}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--output", type=Path, help="A new private directory; never an existing directory")
    args = parser.parse_args()
    print("bunken　管理者用の復元　｜　ネット接続は不要です。")
    print("復元先には全利用者の平文データが作られます。同期・共有フォルダは使用しないでください。")
    folder = args.folder or Path(input("展開した「暗号化データ」フォルダのパス　").strip().strip('"'))
    options = sorted((p for p in folder.iterdir() if SNAP.fullmatch(p.name)), reverse=True)
    if not options:
        print("保存一覧がありません。すべての .bks と .bkn を同じフォルダへ展開してください。")
        return 1
    for n, path in enumerate(options, 1):
        stamp = datetime.strptime(SNAP.fullmatch(path.name)[1], "%Y%m%d%H%M%S%f").replace(tzinfo=timezone.utc)
        print(f"{n:>3}　{stamp.astimezone(JST):%Y/%m/%d %H:%M:%S}（日本時間）")
    choice = input("復元する番号（空欄で終了）　").strip()
    if not choice:
        return 0
    ensure(choice.isdecimal() and 1 <= int(choice) <= len(options))
    selected = options[int(choice) - 1]
    out = args.output or Path.home() / "bunken-admin-restores" / datetime.now(JST).strftime("%Y%m%d-%H%M%S")
    print("復元先　", out)
    key = getpass("復元鍵（入力中は表示されません）　").strip()
    result = restore(selected, key, out)
    print(f"検証済み　アカウント {result['accounts']} 件　ファイル {result['files']} 件　元の欠落 {result['missing']} 件")
    print("index.html を開いて内容を確認してください。本番の変更はありません。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(1)
    except (InvalidTag, ValueError, OSError, AttributeError, KeyError, TypeError, OverflowError):
        print("復元できません。鍵、保存ファイル、空き容量、新規の出力先を確認してください。")
        print("INCOMPLETE が残ったフォルダは未検証です。使用しないでください。")
        sys.exit(1)
