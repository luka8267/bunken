"""Apply a reviewed set of import rows, preserving the original PDF indexes."""

import logging
from dataclasses import dataclass, field
from hashlib import sha256

from paper_utils import PartialPaperCreation

logger = logging.getLogger(__name__)


@dataclass
class ImportResult:
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    trash: int = 0
    partial: list = field(default_factory=list)
    failed: dict = field(default_factory=dict)


def batch_key(source, rows):
    # Metadata can change when an external lookup is retried. Never retry an index
    # against a different file or an unrelated pasted list.
    identity = [(r.get("doi"), r.get("file_key")) if source in ("import_doi", "import_pdf")
                else r for r in rows]
    return sha256(repr(identity).encode()).hexdigest()


def apply_rows(*, user_id, rows, originals, duplicates, before, current, trashed, tags, files,
               match, update, create, retry=None):
    result = ImportResult()
    existing_by_id = {str(row.get("id")): row for row in before}
    current_by_id = {str(row.get("id")): row for row in current}
    seen = list(current)
    for index, row in enumerate(rows):
        if retry is not None and index not in retry:
            continue
        action = row.get("重複時の処理") or "追加"
        if action == "スキップ":
            result.skipped += 1
            continue
        if row.get("取得状況") not in (None, "", "OK") and not row.get("タイトル"):
            result.failed[index] = "書誌情報を再取得するか、タイトルを入力してください。"
            continue
        candidate = {key: row.get(label) or "" for key, label in (
            ("title", "タイトル"), ("authors", "著者"), ("journal", "雑誌"), ("year", "年"),
            ("doi", "DOI"), ("url", "URL"), ("volume", "巻"), ("issue", "号"),
            ("pages", "ページ"), ("publisher", "出版社"),
        )}
        if not candidate["title"] and not candidate["doi"]:
            result.failed[index] = "タイトルまたはDOIを入力してください。"
            continue
        original = originals[index]
        if candidate["authors"] == original["authors"]:
            candidate["import_author_names"] = original.get("import_author_names")
        pdf = files[index] if files and index < len(files) else None
        current_match = match(candidate, seen)
        if not current_match and match(candidate, trashed):
            result.skipped += 1
            result.trash += 1
            continue
        if action == "既存を更新":
            target = duplicates[index].get("existing_id")
            existing = current_by_id.get(target)
            if (not target or not existing or current_match.get("existing_id") != target
                    or existing != existing_by_id.get(target)):
                result.failed[index] = "更新先が変更されました。重複候補を再確認してください。"
                continue
            try:
                update(existing, candidate, user_id, pdf_file=pdf)
            except Exception as error:
                logger.warning("Could not confirm import update: %s", type(error).__name__)
                result.failed[index] = "更新結果が不明です。文献詳細と添付を確認してください。"
                continue
            result.updated += 1
        else:
            if current_match and (action != "別文献として追加" or retry is not None):
                result.skipped += 1
                continue
            try:
                create(candidate, user_id, tags_text=tags, pdf_file=pdf)
            except PartialPaperCreation as error:
                logger.error("Incomplete related data for imported item")
                result.partial.append(f"{index + 1}行目（{'・'.join(error.failed_fields)}）")
            except Exception as error:
                logger.error("Could not confirm imported item: %s", type(error).__name__)
                result.failed[index] = "追加結果が不明です。登録済みでないか一覧で確認してください。"
                continue
            result.imported += 1
        seen.append(candidate)
    return result
