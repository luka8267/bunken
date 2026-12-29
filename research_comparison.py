"""Compare structured observations without modifying library records."""

import csv
from html import escape
from io import StringIO
import re

import streamlit as st
from pydantic import TypeAdapter

from paper_utils import has_attachment_path, normalize_doi, normalize_publication_pages
from research_project import BIB_FIELDS, MAX_PAPERS, PAGE_LABEL, Measurement, Name, paper_labels, reference_doi


def comparison_rows(project, papers):
    rows = []
    for key in project.selected:
        if key not in papers:
            continue
        record = papers[key]
        row = {label: normalize_publication_pages(record.get(field)) for label, field in BIB_FIELDS.items()}
        row["DOI"] = reference_doi(row["DOI"]) or normalize_doi(row["DOI"])
        measurement = project.measurements.get(key, Measurement())
        row.update({name: measurement.values.get(name, "") for name in project.fields})
        row[PAGE_LABEL] = str(measurement.page or "")
        rows.append(row)
    return rows


def _csv_text(value):
    # Preserve signed measurements, but don't let metadata run spreadsheet formulas.
    if value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) and not re.fullmatch(
        r"[+-](?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value.strip()
    ):
        return "'" + value
    return value


def comparison_csv(rows):
    output = StringIO(newline="")
    writer = csv.writer(output)
    if rows:
        writer.writerow(map(_csv_text, rows[0]))
        for row in rows:
            writer.writerow(map(_csv_text, row.values()))
    return output.getvalue().encode("utf-8-sig")


def _edit_fields(project, prefix):
    with st.popover("比較項目", icon=":material/tune:"):
        with st.form(prefix + "add_field", clear_on_submit=True):
            new = st.text_input("項目名", max_chars=60, placeholder="例：温度 (K)")
            if st.form_submit_button("項目を追加", disabled=len(project.fields) >= 14):
                try:
                    name = TypeAdapter(Name).validate_python(new)
                    names = (*BIB_FIELDS, PAGE_LABEL, *project.fields)
                    if name.casefold() in {label.casefold() for label in names}:
                        raise ValueError
                except ValueError:
                    st.warning("重複しない項目名を入力してください。")
                else:
                    project.fields.append(name)
        if project.fields:
            column = st.selectbox("削除する項目", project.fields, key=prefix + "remove_field")
            has_data = any(row.values.get(column) for row in project.measurements.values())
            confirmed = not has_data or st.checkbox(
                "選択外の文献を含め、この列の入力値を削除", key=prefix + "confirm_" + column
            )
            if st.button("項目を削除", icon=":material/delete:", disabled=not confirmed):
                project.fields.remove(column)
                for row in project.measurements.values():
                    row.values.pop(column, None)
                st.rerun()


def _commit_measurement(project, key, prefix):
    # Input blur and navigation can arrive in the same rerun. Persist the old
    # column before the next tab, selection or page replaces its widgets.
    values = {name: value for name in project.fields if (value := st.session_state.get(prefix + "value_" + name))}
    page = st.session_state.get(prefix + "page")
    if page or values:
        try:
            project.measurements[key] = Measurement(values=values, page=page)
        except ValueError:
            st.warning("入力値を保持できません。ページ番号・文字数・制御文字を確認してください。")
    else:
        project.measurements.pop(key, None)


def _render_column(project, key, record, index, prefix, open_pdf, open_paper):
    title = normalize_publication_pages(record.get("title")) or "無題"
    line = " · ".join(filter(None, (normalize_publication_pages(record.get(col)) for col in ("journal", "year"))))
    st.html(
        f'<div class="research-source"><strong>{index}. {escape(title)}</strong>'
        f'<div>{escape(line)}</div></div>'
    )
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        if st.button("書誌情報", key=prefix + "detail", icon=":material/article:"):
            open_paper(record["id"])
        if has_attachment_path(record.get("pdf_path")):
            if st.button("PDF", key=prefix + "pdf", icon=":material/open_in_new:", help="根拠ページを開く"):
                open_pdf(record["id"], st.session_state.get(prefix + "page") or 1)
        else:
            st.caption("PDFなし")
    row = project.measurements.get(key, Measurement())
    if key not in project.measurements and len(project.measurements) >= 1000:
        st.warning("記録上限の1,000件に達しました。別のプロジェクトで記録してください。")
        return
    for name in project.fields:
        label = re.sub(r"([\\\[\]*_~$<>\x60])", r"\\\1", name)
        st.text_input(
            label, row.values.get(name, ""), max_chars=500, key=prefix + "value_" + name,
            on_change=_commit_measurement, args=(project, key, prefix),
        )
    st.number_input(
        PAGE_LABEL, min_value=1, max_value=99999, value=row.page, step=1, placeholder="PDFのページ番号",
        key=prefix + "page", on_change=_commit_measurement, args=(project, key, prefix),
    )


def render_comparison(project, papers, prefix, *, open_pdf, open_paper):
    labels = paper_labels(papers)
    missing = [key for key in project.selected if key not in papers]
    if missing:
        st.warning(f"参照できない文献が{len(missing)}件あります。入力値は保持し、比較表示・CSVから除外します。")
        if st.button("参照できない文献を比較対象から外す"):
            project.selected = [key for key in project.selected if key in papers]
            st.rerun()
        if len(missing) == MAX_PAPERS:
            return
    selected = st.multiselect(
        "比較する文献", labels.keys(), default=[key for key in project.selected if key in papers],
        format_func=labels.get, key=prefix + "selection", max_selections=MAX_PAPERS - len(missing),
        placeholder="タイトルで文献を選択",
    )
    project.selected = selected + missing
    with st.container(horizontal=True, vertical_alignment="center"):
        _edit_fields(project, prefix)
        download = st.empty()
        if len(selected) > 3:
            start = st.selectbox(
                "表示範囲", list(range(0, len(selected), 3)),
                format_func=lambda n: f"{n + 1}～{min(n + 3, len(selected))} / {len(selected)}件",
                label_visibility="collapsed", width=160, key=prefix + "start",
            )
        else:
            start = 0
    if not selected:
        st.info("比較する文献が選択されていません。")
        return
    visible = selected[start:start + 3]
    for i, (column, key) in enumerate(zip(st.columns(len(visible)), visible), start + 1):
        with column:
            _render_column(project, key, papers[key], i, f"{prefix}{key}_", open_pdf, open_paper)
    rows = comparison_rows(project, papers)
    with download.popover("CSV出力", icon=":material/download:", on_change="rerun") as output:
        if output.open:
            st.download_button(
                f"CSVをダウンロード（{len(rows)}件）", comparison_csv(rows), "bunken-comparison.csv", "text/csv",
                icon=":material/download:", on_click="ignore",
            )
    with st.expander(f"比較表全体 ({len(rows)}件)"):
        st.dataframe(rows, hide_index=True, width="stretch")
