"""Non-destructive library operations on the existing owner-scoped items table."""

from datetime import datetime, timezone
from uuid import uuid4


# paper_items_view exposes legacy_status but not extra. All clients reserve this value.
TRASH_STATUS = "__bunken_trash_v1__"
TRASH_KEY = "bunken_trash"
HISTORY_KEY = "bunken_revisions"
HISTORY_LIMIT = 30
FIELD_LABELS = {
    "title": "タイトル", "authors": "著者", "publication_title": "雑誌名", "year": "出版年",
    "doi": "DOI", "volume": "巻", "issue": "号", "pages": "ページ・論文番号",
    "publisher": "出版社", "url": "URL",
}
AUTHOR_FIELDS = ("first_name", "last_name", "literal_name")
_COLUMNS = "id,user_id,updated_at,extra," + ",".join(k for k in FIELD_LABELS if k != "authors")


class LibraryConflict(RuntimeError):
    """The selected record is no longer in the expected state."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def read_item(client, user_id, item_id, *, trashed=False, expected_version=None):
    if not user_id or not item_id:
        raise LibraryConflict("対象文献を確認できません。")
    rows = (client.table("items").select(_COLUMNS)
            .eq("id", item_id).eq("user_id", user_id).limit(1).execute().data)
    if not rows:
        raise LibraryConflict("対象文献を確認できません。")
    item = rows[0]
    extra = item.get("extra") or {}
    if not isinstance(extra, dict):
        raise LibraryConflict("文献の保存形式を確認できません。")
    if (extra.get("legacy_status") == TRASH_STATUS) != trashed:
        raise LibraryConflict("ゴミ箱の状態が変わりました。文献を再読み込みしてください。")
    if expected_version and expected_version != item.get("updated_at"):
        raise LibraryConflict("文献が変更されました。再読み込みしてからやり直してください。")
    return item


def _write(client, item, fields):
    # items.updated_at has a default but no update trigger. Advance it on every write.
    query = (client.table("items").update({**fields, "updated_at": _now()})
             .eq("id", item["id"]).eq("user_id", item["user_id"]))
    if item.get("updated_at"):
        query = query.eq("updated_at", item["updated_at"])
    if not query.execute().data:
        raise LibraryConflict("文献が変更されたか、更新権限がありません。再読み込みしてください。")


def change_trash_state(client, user_id, paper, *, restore):
    item = read_item(client, user_id, paper.get("item_id"), trashed=restore,
                     expected_version=paper.get("updated_at"))
    extra = dict(item.get("extra") or {})
    if restore:
        backup = extra.pop(TRASH_KEY, None)
        if not isinstance(backup, dict) or "status" not in backup or backup["status"] == TRASH_STATUS:
            raise LibraryConflict("元の読書状態を確認できないため復元を中止しました。")
        if backup.get("had_status", True):
            extra["legacy_status"] = backup["status"]
        else:
            extra.pop("legacy_status", None)
    else:
        if TRASH_KEY in extra:
            raise LibraryConflict("すでに退避情報があります。文献を再読み込みしてください。")
        extra[TRASH_KEY] = {"status": extra.get("legacy_status"),
                            "had_status": "legacy_status" in extra, "at": _now()}
        extra["legacy_status"] = TRASH_STATUS
    _write(client, item, {"extra": extra})


def _author_values(rows):
    if not isinstance(rows, list):
        raise ValueError("著者情報の形式が正しくありません。")
    authors = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("著者情報の形式が正しくありません。")
        author = {key: row.get(key) or None for key in AUTHOR_FIELDS}
        if not any(author.values()) or any(
            value is not None and not isinstance(value, str) for value in author.values()
        ):
            raise ValueError("著者名を確認してください。")
        authors.append(author)
    return authors


def read_author_rows(client, item_id):
    rows = []
    while True:
        offset = len(rows)
        page = (client.table("creators")
                .select("id,item_id,creator_type,first_name,last_name,literal_name,position", count="exact")
                .eq("item_id", item_id).eq("creator_type", "author")
                .order("position").range(offset, offset + 499).execute())
        if page.count is None or (offset < page.count and not page.data):
            raise LibraryConflict("著者情報をすべて取得できないため、保存を中止しました。")
        rows.extend(page.data or [])
        if len(rows) >= page.count:
            if any(not isinstance(row.get("position"), int) or row["position"] < 1 for row in rows):
                raise LibraryConflict("著者の並び順が不正なため、保存を中止しました。")
            return rows


def _read_authors(client, item_id):
    return _author_values(read_author_rows(client, item_id))


def write_item(client, item, fields, *, authors=None, source="編集", files=None, collections=None):
    """Commit the inverse patch, changed authors and attachments together."""
    fields = dict(fields)
    extra = dict(item.get("extra") or {})
    if "extra" in fields:
        extra.update(fields["extra"])
        fields["extra"] = extra
    if extra.get("legacy_status") == TRASH_STATUS or TRASH_KEY in extra:
        raise LibraryConflict("ゴミ箱の文献は復元してから編集してください。")
    changes = {
        key: {"before": item.get(key), "after": value}
        for key, value in fields.items()
        if key in FIELD_LABELS and value != item.get(key)
    }
    if authors is not None:
        authors = _author_values(authors)
        old_authors = _read_authors(client, item["id"])
        if authors != old_authors:
            changes["authors"] = {"before": old_authors, "after": authors}
    if changes:
        revisions = extra.get(HISTORY_KEY, [])
        if not isinstance(revisions, list):
            raise LibraryConflict("変更履歴の形式を確認できないため、保存を中止しました。")
        revision = {"id": uuid4().hex, "at": _now(), "source": source, "changes": changes}
        extra[HISTORY_KEY] = [revision, *revisions[:HISTORY_LIMIT - 1]]
        fields["extra"] = extra
    if "authors" not in changes and not files and collections is None:
        return _write(client, item, fields)
    try:
        result = client.rpc("save_library_item", {
            "p_item": item["id"], "p_expected": item.get("updated_at"), "p_fields": fields,
            "p_authors": authors if "authors" in changes else None,
            "p_files": files or {}, "p_collections": collections,
        }).execute()
    except Exception as error:
        if getattr(error, "code", None) == "PT409":
            if files:
                from library_files import discard_staged
                discard_staged(client, item["user_id"], files)
            raise LibraryConflict("文献または添付ファイルが変更されました。再読み込みしてください。") from error
        # A lost response can follow a successful commit. Never delete a possibly linked file.
        raise LibraryConflict("保存結果を確認できません。再読み込みして文献と添付ファイルを確認してください。") from error
    if not result.data:
        raise LibraryConflict("保存結果を確認できません。再読み込みしてください。")


def get_revisions(client, user_id, item_id):
    item = read_item(client, user_id, item_id)
    revisions = (item.get("extra") or {}).get(HISTORY_KEY, [])
    if not isinstance(revisions, list):
        raise LibraryConflict("変更履歴の形式を確認できません。")
    return item, revisions


def revision_preview(client, item, revision):
    changes = revision.get("changes")
    if not isinstance(changes, dict) or not changes or not changes.keys() <= FIELD_LABELS.keys():
        raise LibraryConflict("復元できない項目が含まれています。")
    preview = {}
    for key, delta in changes.items():
        if not isinstance(delta, dict) or "before" not in delta or "after" not in delta:
            raise LibraryConflict("変更履歴の形式を確認できません。")
        if key == "authors":
            _author_values(delta["before"])
            _author_values(delta["after"])
        current = _read_authors(client, item["id"]) if key == "authors" else item.get(key)
        preview[key] = {"before": delta["before"], "after": delta["after"], "current": current}
    return preview


def restore_revision(client, user_id, item_id, revision_id, expected_version, preview):
    item = read_item(client, user_id, item_id, expected_version=expected_version)
    revisions = (item.get("extra") or {}).get(HISTORY_KEY, [])
    revision = next((row for row in revisions if row["id"] == revision_id), None)
    if not revision or not expected_version or revision_preview(client, item, revision) != preview:
        raise LibraryConflict("確認後に文献が変わりました。変更履歴を再読み込みしてください。")
    fields = {key: delta["before"] for key, delta in preview.items()}
    authors = fields.pop("authors", None)
    write_item(client, item, fields, authors=authors, source="履歴から復元")


def display_value(key, value):
    if key == "authors":
        return "; ".join(
            author.get("literal_name") or " ".join(filter(None, (author.get("first_name"), author.get("last_name"))))
            for author in value
        ) or "未設定"
    return str(value) if value is not None and str(value).strip() else "未設定"
