"""Saved conditions are replayed against the live library, not a list of past hits."""

from collections import OrderedDict, defaultdict
from html import escape

from pydantic import ValidationError
import streamlit as st

from library_collections import scoped_papers
from library_search import _normalize, _owned_path, _search, _text
from paper_utils import normalize_publication_pages
from research_project import SearchRule


def search_scope(rule, papers, tags, tree, memberships):
    rows = list(papers.values())
    if rule.collection:
        folders = {str(key): key for key in tree.paths}
        if rule.collection not in folders:
            raise ValueError("保存したコレクションが見つかりません。条件を選び直してください。")
        rows = scoped_papers(rows, tree.members(folders[rule.collection], memberships, recursive=True))
    result = {}
    for row in rows:
        key = str(row["id"])
        if not set(rule.tags).issubset(tags.get(key, ())):
            continue
        if rule.year_from or rule.year_to:
            year = normalize_publication_pages(row.get("year"))
            if not (year.isdecimal() and len(year) <= 4 and (rule.year_from or 1) <= int(year) <= (rule.year_to or 9999)):
                continue
        result[key] = row
    return result


def _render_grouped(results, rows, user_id, prefix, open_pdf, open_paper):
    groups = defaultdict(lambda: defaultdict(list))
    if results:
        for hit in results.hits:
            groups[hit.paper_id][hit.page].append(hit)
        if results.issues:
            st.warning(" / ".join(f"{label}: {count}件" for label, count in results.issues.items()))
        if results.pdf_issues:
            with st.expander("全文を確認できなかった文献"):
                for pid, problems in results.pdf_issues.items():
                    st.text(f"{_text(rows[pid].get('title'))} ・ {' / '.join(problems)}")
        if results.total > len(results.hits):
            st.caption(f"一致{results.total}箇所のうち先頭{len(results.hits)}箇所を表示")
    ids = [pid for pid in rows if not results or pid in groups]
    if not ids:
        st.info("検索できた範囲に一致する箇所はありません。")
        return
    st.caption(f"該当文献 {len(ids)}件 / 対象 {len(rows)}件")
    start = 0
    if len(ids) > 10:
        start = st.selectbox("検索結果", list(range(0, len(ids), 10)),
                             format_func=lambda n: f"{n + 1}～{min(n + 10, len(ids))}件")
    for pid in ids[start:start + 10]:
        paper = rows[pid]
        st.divider()
        with st.container(horizontal=True, vertical_alignment="center"):
            st.text(_text(paper.get("title")) or "無題")
            if st.button("文献を開く", key=prefix + "open_" + pid, icon=":material/article:"):
                open_paper(pid)
        for page in sorted(groups[pid], key=lambda n: n or 0):
            if page:
                if _owned_path(user_id, _text(paper.get("pdf_path"))):
                    if st.button(f"PDF p.{page} を開く", key=f"{prefix}page_{pid}_{page}"):
                        open_pdf(pid, page)
                else:
                    st.caption(f"p.{page}")
            for hit in groups[pid][page]:
                st.html(f'<div style="overflow-wrap:anywhere"><b>{escape(hit.source)}</b>　{hit.excerpt}</div>')


def render_saved_search(client, user_id, project, papers, prefix, *, filters, refresh, open_pdf, open_paper):
    tree, memberships, tags = filters()
    folders = {"": "すべて", **{str(k): v for k, v in tree.paths.items()}}
    options = sorted({t for values in tags.values() for t in values})
    previous = st.session_state.get("research_search_results")
    presets = [""] + list(project.searches)
    last_name = st.session_state.pop("research_default_search", "")
    if previous and previous[0][0] == prefix:
        last_name = previous[0][1]
    chosen = st.selectbox(
        "保存した条件", presets, format_func=lambda s: s or "新しい検索",
        index=presets.index(last_name) if last_name in presets else 0,
        key=prefix + "preset",
    )
    if previous and (chosen != last_name or previous[0][0] != prefix):
        st.session_state.pop("research_search_results", None)
        previous = None
    rule = previous[0][2] if previous else project.searches.get(chosen)
    key = prefix + "query_" + chosen + "_"
    if rule and rule.collection not in folders:
        folders[rule.collection] = "見つからないコレクション"
    if rule and set(rule.tags).difference(options):
        st.warning("現在使用されていないタグが条件に含まれています。")
        options = sorted(set(options).union(rule.tags))
    phrase = st.text_input(
        "完全一致フレーズ", rule.phrase if rule else "", max_chars=160, key=key + "phrase",
        placeholder="タイトル・著者・掲載誌・DOI・メモ・注釈・PDF本文", icon=":material/search:",
    )
    left, right = st.columns(2)
    selected_tags = left.multiselect("タグ（すべて一致）", options, default=rule.tags if rule else [],
                                     key=key + "tags", max_selections=20, placeholder="指定なし")
    folder = right.selectbox(
        "コレクション（下位を含む）", list(folders), format_func=folders.get,
        index=list(folders).index(rule.collection) if rule else 0, key=key + "collection",
    )
    lower = left.number_input("出版年（開始）", 1, 9999, value=rule.year_from if rule else None,
                              key=key + "year_from", placeholder="指定なし")
    upper = right.number_input("出版年（終了）", 1, 9999, value=rule.year_to if rule else None,
                               key=key + "year_to", placeholder="指定なし")
    pdf = st.checkbox("添付PDFの本文・ファイル内注釈を含める", rule.include_pdf if rule else True, key=key + "pdf")
    with st.container(horizontal=True, vertical_alignment="center"):
        run = st.button("検索を実行", type="primary", icon=":material/search:", on_click=refresh)
        with st.popover("条件を保存", icon=":material/bookmark_add:"):
            name = st.text_input("検索名", chosen, max_chars=60, key=key + "name").strip()
            save = st.button("上書き保存" if name in project.searches else "保存", disabled=not name)
        if chosen:
            with st.popover("削除", icon=":material/delete:"):
                if st.button("この検索条件を削除"):
                    del project.searches[chosen]
                    st.session_state["research_version"] += 1
                    st.rerun()
    try:
        current = SearchRule(phrase=phrase, tags=selected_tags, collection=folder,
                             year_from=lower, year_to=upper, include_pdf=pdf)
        rows = search_scope(current, papers, tags, tree, memberships)
    except ValidationError:
        if run or save or (lower and upper and lower > upper):
            st.warning("語句か絞り込み条件を指定し、出版年の範囲を確認してください。")
        return
    except ValueError as error:
        st.warning(str(error))
        return
    if save:
        if name not in project.searches and len(project.searches) >= 100:
            st.warning("保存できる検索条件は100件までです。")
        elif not name.isprintable():
            st.warning("検索名を確認してください。")
        else:
            project.searches[name] = current
            st.session_state.pop("research_search_results", None)
            st.session_state["research_default_search"] = name
            st.session_state["research_version"] += 1
            st.session_state["post_action_success"] = "検索条件を研究プロジェクトに保存しました。"
            st.rerun()
    if not rows:
        st.info("この条件に該当する文献はありません。")
        return
    scope = (prefix, chosen, current, [(pid, row.get("updated_at"), row.get("pdf_path"), row.get("notes"))
                                      for pid, row in rows.items()])
    if run:
        results = None
        if current.phrase:
            progress = st.progress(0, text="書誌情報・注釈を検索中")
            try:
                results = _search(client, user_id, rows, _normalize(current.phrase), pdf,
                                  OrderedDict(), progress.progress, bibliography=True)
            finally:
                progress.empty()
        st.session_state["research_search_results"] = (scope, results)
    previous = st.session_state.get("research_search_results")
    if previous and previous[0] == scope:
        _render_grouped(previous[1], rows, user_id, prefix, open_pdf, open_paper)
