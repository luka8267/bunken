"""Manual registration: each successful insert starts an independent draft."""

import logging

import streamlit as st

import paper_utils as papers
from library_collections import CollectionTree
from library_files import stage_files
from library_protection import LibraryConflict, TRASH_STATUS


logger = logging.getLogger(__name__)

_METADATA = ("title", "authors", "journal", "year", "volume", "issue", "pages", "publisher")


def _prefill(draft, source, lookup, normalize_url):
    value = st.session_state[draft + source]
    if source == "doi" and not papers.DOI_RE.fullmatch(papers.normalize_doi(value)):
        st.error("DOIの形式を確認してください。例：10.1234/example")
        return
    try:
        result = lookup(value)
    except Exception:
        logger.exception("Could not look up manual entry metadata")
        result = None
    if not result or not any(result):
        st.error(f"{source.upper()}から文献情報を取得できませんでした。入力内容を確認してください。")
        return
    fields = _METADATA if source == "doi" else (*_METADATA, "doi")
    for field, candidate in zip(fields, result):
        if field == "year":
            text = str(candidate).strip()
            candidate = int(text) if len(text) == 4 and text.isdecimal() and text != "0000" else None
        if candidate:
            st.session_state[draft + field] = candidate
    if source == "url":
        st.session_state[draft + "url"] = normalize_url(value)


def _destinations(user_id, draft, get_collections):
    key = draft + "collections"
    previous = st.session_state.get(key, [])
    try:
        paths = CollectionTree(get_collections(user_id)).paths
    except Exception:
        logger.exception("Could not load collection options")
        if previous:
            st.error("選択した追加先を確認できません。もう一度お試しください。")
            st.session_state[key] = previous
            st.button("追加先を再読み込み", key=draft + "reload", icon=":material/refresh:")
            return None, False
        st.warning("追加先を読み込めませんでした。コレクションを指定せずに追加できます。")
        return [], False
    if any(item not in paths for item in previous):
        st.session_state[key] = [item for item in previous if item in paths]
        st.warning("選択していた追加先がなくなりました。追加先を確認してください。")
        st.button("追加先を再読み込み", key=draft + "reload", icon=":material/refresh:")
        return None, False
    if not paths:
        return [], False
    selected = st.multiselect(
        "追加先コレクション", list(paths), format_func=paths.get, key=key,
        placeholder="指定なし",
    )
    keep = st.checkbox("次の文献も同じ追加先にする", key="add_keep_destinations")
    return selected, keep


def _open_match(row, draft, open_paper):
    if row.get("status") == TRASH_STATUS:
        if st.button("ゴミ箱を開く", key=draft + "trash", icon=":material/delete_outline:"):
            st.session_state["active_menu"] = "ゴミ箱"
            st.rerun()
    elif st.button("登録済みの文献を開く", key=draft + "existing", icon=":material/article:"):
        open_paper(row["id"])


def _review(review, draft, open_paper):
    rows = review["matches"]
    is_doi = review["kind"] == "doi"
    if is_doi:
        if rows[0].get("status") == TRASH_STATUS:
            st.warning("このDOIの文献はゴミ箱にあります。ゴミ箱から復元できます。")
        else:
            st.warning("このDOIの文献はすでに登録されています。")
    else:
        st.warning(f"同じタイトルの文献が{len(rows)}件あります。別の文献か確認してください。")
    for row in rows[:3]:
        parts = ["ゴミ箱" if row.get("status") == TRASH_STATUS else "登録済み",
                 row.get("title") or "無題", row.get("year"), row.get("doi")]
        st.text("  /  ".join(str(value) for value in parts if value))
    with st.container(horizontal=True, vertical_alignment="center"):
        _open_match(rows[0], draft, open_paper)
        if not is_doi:
            return st.button("別の文献として追加", key=draft + "confirm_match", icon=":material/add:")
    return False


def _receipt(client, user_id, draft, clear_caches, open_paper):
    receipt = st.session_state.get("last_added_paper")
    if not receipt or receipt["user_id"] != user_id:
        return
    paper = receipt["paper"]
    st.text("直前の追加： " + receipt["label"])
    if receipt["failed"]:
        st.warning("・".join(receipt["failed"]) + "を保存できませんでした。追加した文献の詳細から設定してください。")
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        if st.button("詳細を見る", icon=":material/article:", key=draft + "view"):
            open_paper(paper["id"], edit=bool(receipt["failed"]))
        if not paper.get("item_id") or not paper.get("updated_at"):
            return
        undo = st.button("追加を取り消す", icon=":material/undo:", key=draft + "undo",
                         help="直前の1件をゴミ箱に移動します。ゴミ箱から復元できます。")
    if undo:
        try:
            papers.delete_paper(client, user_id, paper)
        except (LibraryConflict, papers.CitedPaperError) as error:
            st.warning(str(error))
            return
        except Exception:
            logger.exception("Could not undo registration")
            st.error("追加を取り消せませんでした。文献の状態を確認し、もう一度お試しください。")
            return
        st.session_state.pop("last_added_paper", None)
        st.session_state.pop("add_match_review", None)
        st.session_state["add_feedback"] = "追加を取り消しました。ゴミ箱から復元できます。"
        clear_caches()
        st.rerun()


def _can_register(client, user_id, identity, selected, review, clear_caches):
    title, year, doi = identity
    if not title and not doi:
        st.warning("タイトルまたはDOIを入力してください。")
        return False
    if doi and not papers.DOI_RE.fullmatch(doi):
        st.warning("DOIの形式を確認してください。例：10.1234/example")
        return False
    try:
        if selected:
            current = {row["id"] for row in papers.fetch_user_collections(client, user_id).data}
            if not current.issuperset(selected):
                clear_caches()
                st.error("追加先が変更されました。コレクションを選び直してください。")
                return False
        kind, matches = papers.find_registration_matches(client, user_id, *identity)
    except Exception:
        logger.exception("Could not check registration")
        st.error("追加先または重複を確認できないため、保存を中止しました。再度お試しください。")
        return False
    if matches:
        checked = {"owner": user_id, "identity": identity, "kind": kind, "matches": matches}
        if kind == "doi" or checked != review:
            st.session_state["add_match_review"] = checked
            st.rerun()
    return True


def _organize(client, user_id, paper, tags, collections):
    failed = []
    if tags.strip():
        try:
            if paper.get("item_id"):
                papers.save_tags_for_item(client, user_id, paper["item_id"], tags)
            else:
                papers.save_tags_for_paper(client, user_id, paper["id"], tags)
        except Exception:
            logger.exception("Failed to save tags for new paper")
            failed.append("タグ")
    if collections:
        try:
            papers.set_paper_collections(
                client, paper["id"], collections, item_id=paper.get("item_id"), add_only=True,
            )
        except Exception:
            logger.exception("Failed to set collections for new paper")
            failed.append("追加先コレクション")
    return failed


def render_add_paper(client, user_id, *, fetch_doi, fetch_url, normalize_url, file_types,
                     get_collections, clear_caches, open_paper):
    st.header("文献追加")
    # Rotate all widget keys on success, including both non-assignable file uploaders.
    revision = st.session_state.get("add_paper_revision", 0)
    draft = f"add_paper_{revision}_"
    with st.container(key="add_identifiers"):
        for source, lookup in (("doi", fetch_doi), ("url", fetch_url)):
            with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
                st.text_input(source.upper(), key=draft + source)
                st.button(f"{source.upper()}で候補を取得", on_click=_prefill, key=draft + "fetch_" + source,
                          args=(draft, source, lookup, normalize_url))
    doi = papers.normalize_doi(st.session_state[draft + "doi"])
    url = normalize_url(st.session_state[draft + "url"])
    title = st.text_input("タイトル", key=draft + "title").strip()
    authors = st.text_input("著者", key=draft + "authors")
    journal_col, year_col = st.columns([3, 1])
    journal = journal_col.text_input("雑誌", key=draft + "journal")
    year = year_col.number_input("年", min_value=1, max_value=9999, value=None, step=1,
                                 key=draft + "year", placeholder="出版年")
    with st.expander("巻・号・ページ・出版社", key=draft + "details"):
        first, second = st.columns(2)
        volume = first.text_input("巻", key=draft + "volume")
        issue = second.text_input("号", key=draft + "issue")
        pages = first.text_input("ページ / 論文番号", key=draft + "pages")
        publisher = second.text_input("出版社", key=draft + "publisher")
    with st.expander("PDF・サポーティング資料", key=draft + "files"):
        first, second = st.columns(2)
        pdf = first.file_uploader("PDFアップロード", type=["pdf"], key=draft + "pdf")
        supporting = second.file_uploader("サポーティング資料アップロード", type=file_types, key=draft + "supporting")
    selected, keep = _destinations(user_id, draft, get_collections)
    with st.expander("タグ・読書ステータス・抄録メモ", key=draft + "reading"):
        first, second = st.columns([3, 1])
        tags = first.text_input("タグ（カンマ区切り）", key=draft + "tags")
        status = second.selectbox("読書ステータス", papers.READING_STATUSES, key=draft + "status")
        notes = st.text_area("抄録メモ", height=120, key=draft + "notes")

    identity = (title, year, doi)
    review = st.session_state.get("add_match_review")
    if review and (review["identity"] != identity or review["owner"] != user_id):
        st.session_state.pop("add_match_review")
        review = None
    feedback = st.session_state.pop("add_feedback", None)
    if feedback:
        st.success(feedback)
    with st.container(key="add_actions"):
        message = st.empty()
        if review:
            with message.container():
                submit = _review(review, draft, open_paper)
        else:
            submit = st.button("文献を追加", type="primary", key=draft + "submit", disabled=selected is None)
        if not submit:
            _receipt(client, user_id, draft, clear_caches, open_paper)
            return
        if selected is None:
            return
        with message.container():
            if not _can_register(client, user_id, identity, selected, review, clear_caches):
                return

        failed = []
        try:
            order = papers.get_next_display_order(client, user_id)
            files = stage_files(client, user_id, {}, pdf, supporting)
            pdf_path = files.get("pdf", {}).get("path")
            supporting_path = files.get("supporting", {}).get("path")
            paper = papers.create_user_paper(
                client, user_id, title, authors, journal, year, doi, url, pdf_path, supporting_path,
                status, notes, order, volume, issue, pages, publisher,
            )
        except papers.PartialPaperCreation as error:
            logger.exception("Some related data of the new item could not be saved")
            paper, failed = error.paper, error.failed_fields
        except Exception:
            logger.exception("Failed to add paper")
            clear_caches()
            message.error("文献の保存を確認できませんでした。一覧で登録状況を確認してから、もう一度お試しください。")
            return

        failed.extend(_organize(client, user_id, paper, tags, selected))
        st.session_state["last_added_paper"] = {
            "user_id": user_id, "paper": paper, "label": title or doi, "failed": failed,
        }
        st.session_state.pop("add_match_review", None)
        st.session_state["add_feedback"] = "文献を追加しました。"
        st.session_state["add_paper_revision"] = revision + 1
        if selected and keep:
            st.session_state[f"add_paper_{revision + 1}_collections"] = selected
        clear_caches()
        st.rerun()
