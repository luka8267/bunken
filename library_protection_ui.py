"""Review and restore only the fields shown to the current library owner."""

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

import streamlit as st

from library_files import render_storage_report
from library_protection import (
    FIELD_LABELS, HISTORY_LIMIT, LibraryConflict, display_value, get_revisions,
    restore_revision, revision_preview,
)
from paper_utils import fetch_trashed_papers, filter_papers, restore_trashed_paper


logger = logging.getLogger(__name__)


def _date(value):
    try:
        instant = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return instant.astimezone(timezone(timedelta(hours=9))).strftime("%Y/%m/%d %H:%M JST")
    except ValueError:
        return "日時不明"


def render_trash(client, user_id, clear_caches):
    st.header("ゴミ箱")
    render_storage_report(client, user_id)
    try:
        papers = fetch_trashed_papers(client, user_id)
    except Exception:
        logger.exception("Trash could not be loaded")
        st.error("ゴミ箱を読み込めませんでした。再読み込みしてください。")
        return
    if not papers:
        st.info("ゴミ箱は空です。")
        return
    st.caption(f"{len(papers)}件 ・ PDF・注釈・タグ・コレクションは保持されています。")
    query = st.text_input("ゴミ箱を検索", key="trash_filter")
    matches = filter_papers(papers, keyword=query)
    if not matches:
        st.info("該当する文献はありません。")
        return
    for paper in matches:
        text, action = st.columns([5, 1], vertical_alignment="center")
        text.text(paper.get("title") or "無題")
        text.caption(" / ".join(str(part) for part in (
            paper.get("authors"), paper.get("year"), paper.get("doi"),
            "移動: " + _date(paper.get("updated_at")),
        ) if part))
        if action.button("復元", icon=":material/restore:", key=f"trash_restore_{paper['item_id']}", width="stretch"):
            try:
                restore_trashed_paper(client, user_id, paper)
                clear_caches()
                st.session_state["post_action_success"] = "文献を元のライブラリに復元しました。"
                st.rerun()
            except LibraryConflict as error:
                st.warning(str(error))
            except Exception:
                logger.exception("Trash restore failed")
                st.error("復元できませんでした。ゴミ箱を再読み込みしてください。")
        st.divider()


def render_history(client, user_id, paper, clear_caches, *, key_prefix):
    item_id = paper.get("item_id")
    if not item_id:
        return
    key = f"{key_prefix}_history_{item_id}"
    with st.expander("書誌情報の変更履歴", key=key, on_change="rerun") as section:
        if not section.open:
            return
        try:
            item, revisions = get_revisions(client, user_id, item_id)
            if not revisions:
                st.caption("まだ書誌情報の変更はありません。")
                return
            st.caption(f"直近{HISTORY_LIMIT}回まで ・ 復元しても添付・メモ・読書状態は変わりません。")
            options = {
                row["id"]: f"{_date(row['at'])} ・ {row['source']} ・ " +
                "、".join(FIELD_LABELS[field] for field in row["changes"])
                for row in revisions
            }
            revision_id = st.selectbox("変更履歴", list(options), format_func=options.get, key=key + "_revision")
            revision = next(r for r in revisions if r["id"] == revision_id)
            preview = revision_preview(client, item, revision)
            st.dataframe([
                {"項目": FIELD_LABELS[field], "変更前（復元先）": display_value(field, values["before"]),
                 "変更後": display_value(field, values["after"]), "現在": display_value(field, values["current"])}
                for field, values in preview.items()
            ], hide_index=True, width="stretch")
            if all(delta["before"] == delta["current"] for delta in preview.values()):
                st.caption("現在の値はすでに変更前と同じです。")
                return
            if any(delta["current"] != delta["after"] for delta in preview.values()):
                st.warning("この編集の後にも変更があります。現在の値を確認してください。")
            # Bind consent to the exact record version shown, never a later edit.
            snapshot = hashlib.sha256(json.dumps(preview, sort_keys=True).encode()).hexdigest()
            token = f"{key}_{revision_id}_{item['updated_at']}_{snapshot}"
            confirmed = st.checkbox("表にある項目だけを変更前の値に戻す", key=token + "_confirm")
            if st.button("変更前に戻す", key=token + "_restore", disabled=not confirmed):
                restore_revision(client, user_id, item_id, revision_id, item["updated_at"], preview)
                clear_caches()
                st.session_state["post_action_success"] = "書誌情報を復元しました。復元前の値も履歴に残っています。"
                st.rerun()
        except LibraryConflict as error:
            st.warning(str(error))
        except Exception:
            logger.exception("Revision history unavailable")
            st.error("変更履歴を処理できませんでした。文献を再読み込みしてください。")
