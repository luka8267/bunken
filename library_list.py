"""Session-scoped helpers for the library list, outside the edit/export model."""

from pathlib import Path

import streamlit as st

from paper_utils import has_attachment_path, normalize_doi, paper_search_text


class LibraryIndex:
    def __init__(self, records, has_missing_metadata):
        self.text = {}
        self.missing_doi = set()
        self.with_pdf = set()
        self.incomplete = set()
        for row in records:
            key = row["id"]
            self.text[key] = paper_search_text(row)
            if not normalize_doi(row.get("doi")):
                self.missing_doi.add(key)
            elif has_missing_metadata(row):
                self.incomplete.add(key)
            if has_attachment_path(row.get("pdf_path")):
                self.with_pdf.add(key)


@st.cache_resource(scope="session", max_entries=1, ttl=45, show_spinner=False)
def library_index(user_id, revision, _records, _has_missing_metadata):
    # A new revision is generated on every fetch, including TTL expiry. Never
    # use a sampled dataframe hash or row count to decide if edits are visible.
    return LibraryIndex(_records, _has_missing_metadata)


def reset_list_filters():
    st.session_state.update({
        "list_keyword": "", "list_status_filter": "", "list_attachment_filter": "",
        "list_collection_filter": "すべて", "list_smart_filter": "", "list_tag_filter": "すべて",
    })


def clear_keyword():
    st.session_state["list_keyword"] = ""


def render_search_keys():
    st.components.v2.component(
        "bunken_library_keys",
        html='<span class="keys"><kbd>/</kbd> 検索　<kbd>↓</kbd> 結果へ　<kbd>Esc</kbd> 検索語を消去</span>',
        css="""
        .keys { color:var(--bunken-muted,inherit); font-size:.8rem; line-height:1.7 }
        kbd { font:inherit; border:1px solid var(--bunken-border,currentColor); border-radius:.25rem;
              background:var(--bunken-surface,transparent); padding:.03rem .32rem }
        @media (pointer:coarse), (max-width:640px) { .keys { display:none } }
        """,
        js=Path(__file__).with_name("library_keys.js").read_text(encoding="utf-8"),
    )(key="library_keys")


def _change_page(start):
    st.session_state["list_card_page"] = start


def card_page(records, criteria, page_size=20):
    """Only generate links and editing controls for the current page."""
    key = "list_card_page"
    starts = range(0, len(records), page_size)
    if st.session_state.get("_card_criteria") != criteria:
        st.session_state["_card_criteria"] = criteria
        st.session_state[key] = 0
    if len(starts) <= 1:
        return records
    if key not in st.session_state:
        st.session_state[key] = 0
    elif st.session_state[key] not in starts:
        st.session_state[key] = starts[-1]
    start = st.session_state[key]
    with st.container(horizontal=True, vertical_alignment="center", key="card_navigation", gap="small"):
        st.button("前へ", key="list_card_prev", disabled=start == 0,
                  on_click=_change_page, args=(start - page_size,))
        st.selectbox(
            "カードの表示範囲", starts, key=key, label_visibility="collapsed", width=170,
            format_func=lambda i: f"{i + 1}〜{min(i + page_size, len(records))} / {len(records)} 件",
        )
        st.button("次へ", key="list_card_next", disabled=start == starts[-1],
                  on_click=_change_page, args=(start + page_size,))
    return records[start:start + page_size]


def remember_list_view(record_id):
    state = st.session_state
    if state.get("active_menu") != "一覧":
        return
    keys = {
        "list_keyword", "list_status_filter", "list_attachment_filter", "list_collection_filter",
        "list_tag_filter", "list_smart_filter", "list_sort", "list_view_mode", "list_card_page",
        "list_bulk_selection",
    }
    saved = {key: state[key] for key in state if key in keys or key.startswith("list_recursive_")}
    saved["list_selected_paper_id"] = str(record_id)
    state["_library_return"] = saved


def restore_list_view(menu):
    if menu in ("詳細", "PDF読書"):
        return
    saved = st.session_state.pop("_library_return", None)
    if saved and menu == "一覧":
        st.session_state.update(saved)
