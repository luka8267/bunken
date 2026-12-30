"""One portable project per signed-in Streamlit session."""

import streamlit as st

from research_comparison import render_comparison
from research_discovery import render_discovery
from research_draft import render_draft, reset_writer, snapshot
from research_map import render_map
from research_notebook import render_notebook
from research_search import render_saved_search
from research_project import Project, active_papers, load_project, owner_key, paper_key


SECTIONS = ["論文比較", "研究ノート", "保存検索", "引用マップ", "新着・関連"]


def current_project(user_id):
    owner = owner_key(user_id)
    project = st.session_state.get("research_project")
    if not project or project.owner != owner:
        reset_writer()
        project = Project(owner=owner)
        _replace(project)
    return project


def _replace(project):
    st.session_state.pop("research_candidates", None)
    st.session_state.pop("research_references", None)
    st.session_state.pop("research_discovery", None)
    st.session_state.pop("research_import", None)
    st.session_state.pop("research_search_results", None)
    st.session_state.pop("research_default_search", None)
    st.session_state["research_project"] = project
    st.session_state["research_version"] = st.session_state.get("research_version", 0) + 1


def compare_selection(user_id, records):
    project = current_project(user_id)
    project.selected = list(dict.fromkeys(paper_key(row) for row in records))
    _replace(project)
    st.session_state.update(active_menu="研究", research_view="論文比較")


def _file_controls(project, user_id, prefix, papers):
    with st.popover("プロジェクト", icon=":material/folder_open:"):
        name = st.text_input("プロジェクト名", project.name, max_chars=60, key=prefix + "name")
        if name.strip() and name.isprintable():
            project.name = name.strip()
        else:
            st.warning("プロジェクト名を入力してください。")
        st.caption("端末に保存した下書きは、新規作成やファイルの読み込みでは上書きされません。")
        uploaded = st.file_uploader("研究ファイルを開く", type="json", max_upload_size=5, key=prefix + "file")
        replacement = None
        if uploaded:
            try:
                replacement = load_project(uploaded.getvalue(), user_id)
            except ValueError as error:
                st.error(str(error))
                return
            st.text(f"{replacement.name} / 比較 {len(replacement.selected)}件 / ノート {len(replacement.notes)}件")
            if set(replacement.selected).difference(papers):
                st.warning("現在のライブラリで参照できない文献を含みます。")
        confirm = st.checkbox(
            "作業中の内容を置き換える", key=prefix + "replace_" + (uploaded.file_id if uploaded else "new"),
        )
        if st.button("ファイルを読み込む" if uploaded else "新規作成", disabled=not confirm):
            reset_writer()
            _replace(replacement or Project(owner=project.owner))
            st.session_state["research_view"] = SECTIONS[0]
            st.rerun()


def _review_import(candidates):
    st.session_state.update(
        active_menu="インポート", return_to_research="インポート", research_import=candidates,
    )
    st.rerun()


def render_research(client, user_id, records, *, open_paper, open_pdf, filters, refresh):
    project = current_project(user_id)
    prefix = f"study_{st.session_state['research_version']}_"
    papers = active_papers(records, user_id)
    with st.container(horizontal=True, vertical_alignment="center", key="research_actions"):
        st.subheader("研究", width="content")
        _file_controls(project, user_id, prefix, papers)
        save = st.empty()
    with st.container(horizontal=True, vertical_alignment="center", key="draft_bar"):
        st.text(project.name, width="content")
        draft = st.empty()
    # Changing the tabs' default would give the widget a new identity on every switch.
    tab_key = prefix + "section"
    if tab_key not in st.session_state:
        st.session_state[tab_key] = st.session_state.get("research_view", SECTIONS[0])
    tabs = st.tabs(SECTIONS, key=tab_key, on_change="rerun")
    for tab, label in zip(tabs, SECTIONS):
        if not tab.open:
            continue
        st.session_state["research_view"] = label
        with tab:
            if label == "論文比較":
                render_comparison(project, papers, prefix, open_paper=open_paper, open_pdf=open_pdf)
            elif label == "研究ノート":
                render_notebook(client, user_id, project, papers, prefix, open_paper=open_paper, open_pdf=open_pdf)
            elif label == "保存検索":
                render_saved_search(
                    client, user_id, project, papers, prefix, filters=filters, refresh=refresh,
                    open_pdf=open_pdf, open_paper=open_paper,
                )
            elif label == "引用マップ":
                render_map(project, papers, prefix, open_paper=open_paper)
            elif label == "新着・関連":
                render_discovery(
                    client, user_id, project, papers, prefix, review_import=_review_import, refresh=refresh,
                )
    with draft.container():
        render_draft(project, user_id, _replace)
    # A direct download can race the focused field's blur event. Opening this
    # popover triggers a rerun before we snapshot the current inputs.
    with save.popover("研究ファイルを保存", icon=":material/save:", on_change="rerun") as output:
        if output.open:
            try:
                data = snapshot(project, user_id).encode("utf-8")
            except ValueError as error:
                st.error(str(error))
                return
            st.text(f"{project.name}\n比較 {len(project.selected)}件 ・ ノート {len(project.notes)}件")
            st.caption("抜粋や考察を含む暗号化されていないファイルです。")
            st.download_button(
                "JSONをダウンロード", data, "bunken-research.json", "application/json",
                icon=":material/download:", on_click="ignore",
            )
