"""Snapshots of selected evidence. Original annotations are always read-only."""

from collections import Counter
from io import BytesIO

from docx import Document
from pydantic import TypeAdapter, ValidationError
import streamlit as st

from library_search import annotation_passages, citation_passages
from paper_utils import has_attachment_path, normalize_doi, normalize_publication_pages, normalize_text_db_value
from research_project import MAX_PAPERS, Note, Text, paper_labels, reference_doi


def _identity(note):
    return note.paper, note.page, note.source, note.quote, note.comment


def collect_notes(client, user_id, papers):
    issues = Counter()
    keys = {str(record["id"]): key for key, record in papers.items()}
    candidates = {}

    def add(key, page, source, quote, comment):
        record = papers[key]
        try:
            note = Note(
                paper=key, page=page, source=source, quote=quote, comment=comment,
                title=normalize_publication_pages(record.get("title")) or "無題",
                doi=reference_doi(record.get("doi")) or normalize_doi(record.get("doi")),
            )
        except ValidationError:
            issues["上限または書式により取り込めない注釈"] += 1
            return
        candidates[_identity(note)] = note

    for key, record in papers.items():
        citation = normalize_text_db_value(record.get("notes")).partition("--- 引用予定メモ ---")[2]
        for page, text in citation_passages(citation):
            add(key, page, "引用予定メモ", "", text)
    for paper_id, page, label, quote, comment in annotation_passages(client, user_id, list(keys), issues):
        add(keys[paper_id], page, label, quote, comment)
    return sorted(candidates.values(), key=lambda n: (n.paper, n.page or 0)), issues


def notebook_docx(project):
    document = Document()
    document.add_heading(project.name, 0)
    for index, note in enumerate(project.notes, 1):
        document.add_heading(f"{index}. {note.title}", level=2)
        source = [note.source, f"PDF p.{note.page}" if note.page else "ページ未指定", note.doi]
        document.add_paragraph(" / ".join(filter(None, source)), style="Caption")
        if note.quote:
            document.add_paragraph("原文の抜粋", style="Heading 3")
            document.add_paragraph(note.quote, style="Quote")
        if note.comment:
            document.add_paragraph("元のメモ", style="Heading 3")
            document.add_paragraph(note.comment)
        if note.observation:
            document.add_paragraph("考察", style="Heading 3")
            document.add_paragraph(note.observation)
    data = BytesIO()
    document.save(data)
    return data.getvalue()


def _import_notes(client, user_id, project, papers, prefix):
    labels = paper_labels(papers)
    selected = st.multiselect(
        "注釈・引用予定メモの取得元", labels.keys(), format_func=labels.get, max_selections=MAX_PAPERS,
        default=[key for key in project.selected if key in papers], key=prefix + "sources",
        placeholder="文献を選択",
    )
    if st.button("注釈を読み込む", icon=":material/format_quote:", disabled=not selected):
        with st.spinner("注釈・引用予定メモを取得中..."):
            candidates, issues = collect_notes(client, user_id, {key: papers[key] for key in selected})
        st.session_state["research_candidates"] = (prefix, selected, candidates, issues)
    cached = st.session_state.get("research_candidates")
    if not cached or cached[:2] != (prefix, selected):
        return
    _, _, candidates, issues = cached
    for message, count in issues.items():
        st.warning(f"{message}：{count}件")
    known = {_identity(n) for n in project.notes}
    options = {
        i: f"{i + 1}. {n.source} / {f'p.{n.page}' if n.page else 'ページ未指定'}"
           f" / {(n.quote or n.comment or '手書き')[:75]} / {n.title[:65]}"
        for i, n in enumerate(candidates) if _identity(n) not in known
    }
    if not options:
        if not issues:
            st.caption("追加できる新しい注釈はありません。")
        return
    picked = st.multiselect(
        "ノートに追加する注釈", options.keys(), format_func=options.get,
        placeholder=f"{len(options)}件から選択", key=prefix + "picked", max_selections=500,
    )
    if picked:
        with st.expander("選択した内容を確認"):
            for i in picked:
                note = candidates[i]
                st.text(options[i])
                if note.quote:
                    st.text(note.quote)
                if note.comment:
                    st.text(note.comment)
    if len(picked) + len(project.notes) > 500:
        st.warning("研究ノートは500件までです。")
    elif st.button("ノートに追加", icon=":material/add:", disabled=not picked, type="primary"):
        project.notes.extend(candidates[i].model_copy() for i in picked)
        st.session_state.pop("research_candidates", None)
        st.rerun()


def _commit_observation(note, key):
    try:
        note.observation = TypeAdapter(Text).validate_python(st.session_state[key])
    except ValidationError:
        st.session_state[key] = note.observation
        st.warning("考察の文字数または制御文字を確認してください。変更前の内容を表示します。")


def render_notebook(client, user_id, project, papers, prefix, *, open_pdf, open_paper):
    with st.expander("注釈・引用予定メモから追加", expanded=not project.notes):
        _import_notes(client, user_id, project, papers, prefix)
    if not project.notes:
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader(f"ノート {len(project.notes)}件", width="content")
        export = st.empty()
    labels = paper_labels(papers)
    available = {n.paper: n.title for n in project.notes}
    for idx, (key, title) in enumerate(available.items(), 1):
        labels.setdefault(key, f"参照元なし {idx}. {title}")
    chosen = st.selectbox(
        "文献で絞り込み", ["", *available], key=prefix + "notes_filter",
        format_func=lambda k: labels[k] if k else "すべての文献",
    )
    indices = [i for i, note in enumerate(project.notes) if not chosen or note.paper == chosen]
    start = 0
    if len(indices) > 10:
        start = st.selectbox("表示範囲", list(range(0, len(indices), 10)),
                             format_func=lambda n: f"{n + 1}～{min(n + 10, len(indices))} / {len(indices)}件")
    for i in indices[start:start + 10]:
        note = project.notes[i]
        record = papers.get(note.paper)
        token = f"{prefix}note_{i}_"
        st.divider()
        st.text(f"{i + 1}. {note.title}")
        with st.container(horizontal=True, vertical_alignment="center"):
            st.text(note.source + (f"　・　PDF p.{note.page}" if note.page else "　・　ページ未指定"))
            if record:
                if note.page and has_attachment_path(record.get("pdf_path")):
                    if st.button(f"p.{note.page} を開く", icon=":material/open_in_new:", key=token + "pdf"):
                        open_pdf(record["id"], note.page)
                if st.button("書誌情報", icon=":material/article:", key=token + "paper"):
                    open_paper(record["id"])
            else:
                st.caption("参照元の文献が見つかりません。保存時の内容です。")
            with st.popover("削除", icon=":material/delete:", key=token + "remove"):
                if st.button("研究ノートから削除", key=token + "delete"):
                    project.notes.pop(i)
                    # Invalidate widget keys so the next note never inherits the deleted one's text.
                    st.session_state["research_version"] += 1
                    st.rerun()
        if note.quote:
            st.caption("原文の抜粋")
            st.text(note.quote)
        if note.comment:
            st.caption("元のメモ")
            st.text(note.comment)
        st.text_area(
            "考察", note.observation, key=token + "observation", max_chars=20000, height=90,
            on_change=_commit_observation, args=(note, token + "observation"),
        )
    with export.popover("Word出力（全件）", icon=":material/download:", on_change="rerun") as output:
        if output.open:
            st.download_button(
                "Wordをダウンロード", notebook_docx(project), "bunken-notes.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                icon=":material/download:", on_click="ignore",
            )
