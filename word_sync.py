"""Read-only checks on the last Word records received by bunken."""

from collections import Counter, defaultdict

import streamlit as st

from library_protection import TRASH_STATUS
from paper_utils import document_check_rows, get_paper_reference_ids


CONTEXT = "引用文なし"
MISSING = "引用先不明"
EMPTY = "文献指定なし"
ORDER = "引用順の重複・不正"
UNKNOWN = "照合できず"


def paper_index(records, user_id):
    index = {}
    for row in records:
        if not user_id or row.get("user_id") != user_id or row.get("status") == TRASH_STATUS:
            continue
        for key in set(str(x) for x in get_paper_reference_ids(row) if x):
            index[key] = row if key not in index else None
    return {key: row for key, row in index.items() if row is not None}


def citation_order(row):
    value = row.get("sort_order")
    return value if type(value) is int and 0 < value < 2**31 else None


def checked_citations(rows, papers):
    counts = Counter(map(citation_order, rows))
    checked = []
    for row in rows:
        problems = []
        if not (row.get("context_text") or "").strip():
            problems.append(CONTEXT)
        order = citation_order(row)
        if not order or counts[order] > 1:
            problems.append(ORDER)
        items = row.get("citation_items")
        if not isinstance(items, list):
            items = []
        valid = [item for item in items if isinstance(item, dict) and item.get("paperId")]
        if not valid or len(valid) != len(items):
            problems.append(EMPTY)
        if valid and papers is None:
            problems.append(UNKNOWN)
        elif any(str(item["paperId"]) not in papers for item in valid):
            problems.append(MISSING)
        checked.append({**row, "citation_items": valid, "issues": problems})
    return checked


def repeated_count(rows, papers):
    counts = Counter()
    for row in rows:
        for item in row["citation_items"]:
            key = str(item["paperId"])
            paper = papers.get(key)
            counts[str(paper["id"]) if paper else key] += 1
    return sum(count > 1 for count in counts.values())


def _summary(rows, papers):
    counts = Counter(issue for row in checked_citations(rows, papers) for issue in row["issues"])
    if not rows:
        return "引用記録なし"
    return " / ".join(f"{label} {n}" for label, n in counts.items()) or "要確認なし"


def _select_document(key, doc_id):
    st.session_state[key] = doc_id
    st.session_state["word_overview"] = False


def choose_document(client, documents, papers):
    by_id = {doc["id"]: doc for doc in documents}
    labels = {doc["id"]: f"{i}. {doc.get('title') or '無題'} / {doc.get('citation_style') or '-'}"
              for i, doc in enumerate(documents, 1)}
    key = "word_selected_document"
    if st.session_state.get(key) not in by_id:
        st.session_state.pop(key, None)
    with st.expander(f"全{len(documents)}文書の同期状況", key="word_overview", on_change="rerun") as overview:
        if overview.open:
            st.caption("受信済みの記録を確認します。Wordから届かなかった変更や通信エラーはアドインで確認してください。")
            grouped = defaultdict(list)
            try:
                for row in document_check_rows(client, list(by_id)):
                    grouped[row["document_id"]].append(row)
            except Exception:
                st.error("同期状況を読み込めませんでした。文書の選択と個別の確認は引き続き行えます。")
            else:
                only_issues = st.toggle("要確認の文書のみ", key="word_issues_only")
                summaries = {doc_id: _summary(grouped[doc_id], papers) for doc_id in by_id}
                visible = [doc_id for doc_id, summary in summaries.items() if not only_issues or summary != "要確認なし"]
                if not visible:
                    st.caption("要確認の文書はありません。")
                start = 0
                if len(visible) > 10:
                    start = st.selectbox(
                        "文書の表示範囲", range(0, len(visible), 10),
                        format_func=lambda i: f"{i + 1}～{min(i + 10, len(visible))}件",
                    )
                for doc_id in visible[start:start + 10]:
                    doc = by_id[doc_id]
                    st.divider()
                    with st.container(horizontal=True, vertical_alignment="center"):
                        st.text(labels[doc_id])
                        st.button("開く", key=f"word_show_{doc_id}", on_click=_select_document,
                                  args=(key, doc_id), icon=":material/arrow_forward:")
                    st.caption(f"引用 {len(grouped[doc_id])}件 ・ {summaries[doc_id]}")
                    if doc.get("updated_at"):
                        st.caption(f"最終更新：{doc['updated_at']}")
    selected = st.selectbox("文書", list(by_id), format_func=labels.get, key=key)
    return by_id[selected]


def check_and_filter(rows, papers, document_id):
    checked = checked_citations(rows, papers)
    counts = Counter(issue for row in checked for issue in row["issues"])
    count = sum(bool(row["issues"]) for row in checked)
    repeated = repeated_count(checked, papers or {})
    st.caption(f"引用 {len(rows)}件　・　要確認 {count}件　・　複数回引用した文献 {repeated}件")
    if not count:
        return checked
    if any(issue in counts for issue in (MISSING, EMPTY, CONTEXT, ORDER)):
        st.info("Wordで引用先と本文を確認し、アドインの「参考文献を更新」後に再読み込みしてください。")
    options = {"すべて": len(rows), "要確認": count, **counts}
    selected = st.selectbox(
        "確認項目", list(options), format_func=lambda s: f"{s}（{options[s]}件）",
        key=f"word_issues_{document_id}",
    )
    if selected == "すべて":
        return checked
    return [row for row in checked if row["issues"] and (selected == "要確認" or selected in row["issues"])]
