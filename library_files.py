"""Attachment replacements and an owner-only, read-only storage inventory."""

import logging

logger = logging.getLogger(__name__)


def stage_files(client, user_id, paper, pdf=None, supporting=None):
    from paper_utils import has_attachment_path, upload_pdf_to_storage, upload_supporting_file_to_storage

    changes = {}
    try:
        for kind, source, upload in (
            ("pdf", pdf, upload_pdf_to_storage), ("supporting", supporting, upload_supporting_file_to_storage),
        ):
            if source is None:
                continue
            previous = paper.get(kind + "_path")
            changes[kind] = {
                "path": upload(client, source, user_id),
                "previous": previous if has_attachment_path(previous) else None,
                "filename": getattr(source, "name", None), "content_type": getattr(source, "type", None),
            }
    except Exception:
        discard_staged(client, user_id, changes)
        raise
    return changes


def discard_staged(client, user_id, changes):
    """Only for new random paths before dispatch or after a confirmed rollback."""
    from paper_utils import delete_pdf_from_storage

    for change in changes.values():
        path = change["path"]
        if path.startswith(f"{user_id}/") and path != change["previous"]:
            try:
                delete_pdf_from_storage(client, path)
            except Exception:
                logger.warning("Could not clean up a staged file; check the storage report")


def storage_report(client, user_id):
    rows = []
    while True:
        page = (client.rpc("library_storage_report", {}, count="exact")
                .order("path").range(len(rows), len(rows) + 499).execute())
        if page.count is None or (not page.data and len(rows) < page.count):
            raise RuntimeError("ファイルの取得が中断されました。")
        if any(not row["path"].startswith(f"{user_id}/") for row in page.data):
            raise RuntimeError("所有者が一致しません。")
        rows.extend(page.data)
        if len(rows) >= page.count:
            return rows


def render_storage_report(client, user_id):
    import streamlit as st
    from paper_utils import create_pdf_signed_url

    with st.expander("添付ファイルの容量と未参照ファイル"):
        st.caption("本文・補足資料フォルダの集計です。差し替え前のファイルも保持されます。")
        if not st.checkbox("保存状況を読み込む", key=f"storage_audit_{user_id}"):
            return
        try:
            rows = storage_report(client, user_id)
            candidates = [row for row in rows if not row["linked"] and not row["archived"]]
            total = sum(row["bytes"] for row in rows) / 1048576
            st.write(f"合計 {total:.2f} MB（{len(rows)}件）・未参照候補 {len(candidates)}件")
            if candidates:
                st.caption("文献・統合バックアップに参照がない候補です。処理中のファイルも含まれます。自動削除はしません。")
                selected = st.selectbox("確認するファイル", candidates, format_func=lambda row:
                    f"{row['uploaded'][:10]} ・ {row['path'].split('/')[-1]} ・ {row['bytes'] / 1024:.1f} KB")
                if st.button("一時リンクを作成"):
                    url = create_pdf_signed_url(client, selected["path"], expires_in=300)
                    if url:
                        st.link_button("ファイルを開く（5分間有効）", url)
        except Exception:
            st.warning("保存状況を確認できません。接続とDBの更新状況を確認してください。")
