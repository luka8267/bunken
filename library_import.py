"""Keep external lookups and PDF inspection local to the current import preview."""

from hashlib import sha256
from urllib.parse import quote

import requests
import streamlit as st

from bibliography_utils import metadata_from_crossref
from paper_utils import DOI_RE, extract_doi_from_pdf_bytes, extract_title_from_pdf_bytes, normalize_doi, normalize_text_db_value


_STATE = "_import_lookup"


def _valid(doi):
    return bool(DOI_RE.fullmatch(doi) and len(doi) <= 500 and not any(s in (".", "..") for s in doi.split("/")))


def lookup_doi(doi, convert):
    doi = normalize_doi(doi)
    if not _valid(doi):
        raise ValueError("DOIの形式を確認してください")
    try:
        response = requests.get(
            "https://api.crossref.org/works/" + quote(doi, safe="/+"),
            timeout=(5, 15), allow_redirects=False, headers={"User-Agent": "bunken/1.0"},
        )
        response.raise_for_status()
    except requests.Timeout:
        raise ValueError("Crossrefの応答がタイムアウトしました") from None
    except requests.RequestException as error:
        status = getattr(error.response, "status_code", None)
        if status == 404:
            raise ValueError("Crossrefに該当するDOIがありません") from None
        if status == 429:
            raise ValueError("Crossrefの利用制限中です。時間をおいて再試行してください") from None
        raise ValueError("Crossrefに接続できませんでした") from None
    try:
        message = response.json()["message"]
        if not isinstance(message, dict) or any(
            message.get(key) and not isinstance(message[key], list) for key in ("title", "container-title", "author")
        ):
            raise ValueError
        metadata = convert(message)
        if not any(metadata.values() if isinstance(metadata, dict) else metadata):
            raise ValueError
    except (ValueError, TypeError, AttributeError, IndexError, KeyError):
        raise ValueError("Crossrefの書誌情報を読み取れませんでした") from None
    if message.get("DOI") and normalize_doi(message["DOI"]).casefold() != doi.casefold():
        raise ValueError("取得した書誌情報のDOIが一致しません")
    return metadata


def clear_import_preview():
    st.session_state.pop(_STATE, None)


def import_state(user_id):
    state = st.session_state.get(_STATE)
    if not state or state["owner"] != user_id:
        state = {"owner": user_id, "lookups": {}, "pdfs": {}, "sources": {}, "editors": {}}
        st.session_state[_STATE] = state
    return state


def doi_rows(text):
    rows, invalid, seen = [], [], set()
    repeats = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        doi = normalize_doi(line)
        if not _valid(doi):
            invalid.append(line.strip())
        elif doi.casefold() in seen:
            repeats += 1
        else:
            seen.add(doi.casefold())
            rows.append({"doi": doi})
    return rows, invalid, repeats


def pdf_rows(files, state):
    rows, active = [], {}
    for file in files:
        key = sha256(file.getbuffer()).hexdigest()
        if key not in state["pdfs"]:
            data = file.getvalue()
            state["pdfs"][key] = (extract_doi_from_pdf_bytes(data), extract_title_from_pdf_bytes(data))
        doi, title = active[key] = state["pdfs"][key]
        rows.append({"doi": normalize_doi(doi), "title": title or file.name, "file_key": key})
    state["pdfs"] = active
    return rows


def _retry(cache, failed):
    for key in failed:
        if cache.get(key, {}).get("import_error"):
            del cache[key]


def _import_metadata(message):
    data = metadata_from_crossref(message)
    data.pop("doi")  # Retain the submitted DOI, even when Crossref omits it.
    data["import_author_names"] = [normalize_text_db_value(a) for a in data.pop("author_list")]
    return data


def lookup_rows(rows, state, source):
    # Keep only the two live batches. Failed requests stay failed until explicit retry.
    cache = state["lookups"]
    wanted = {row["doi"].casefold(): row["doi"] for row in rows if row["doi"]}
    state["sources"][source] = set(wanted)
    live = set().union(*state["sources"].values())
    for key in cache.keys() - live:
        del cache[key]
    missing = [key for key in wanted if key not in cache]
    if missing:
        with st.spinner(f"Crossrefで書誌情報を取得中（{len(missing)}件）"):
            for key in missing:
                try:
                    cache[key] = lookup_doi(wanted[key], _import_metadata)
                except ValueError as error:
                    cache[key] = {"import_error": str(error)}
    failed = [key for key in wanted if cache[key].get("import_error")]
    if failed:
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.expander(f"取得できない理由（{len(failed)}件）"):
                for key in failed:
                    st.text(f"{wanted[key]} ・ {cache[key]['import_error']}")
            st.button("失敗したDOIだけ再取得", key=f"{source}_retry", icon=":material/refresh:",
                      on_click=_retry, args=(cache, failed))
    candidates = []
    for row in rows:
        info = cache.get(row["doi"].casefold(), {"import_error": "PDFからDOIを抽出できませんでした"})
        data = {**row, **info}
        if not data.get("title"):
            data["title"] = row.get("title", "")
        candidates.append(data)
    return candidates


def keep_preview_edits(state, key, candidates, preview, editor_key):
    """A changed data_editor input resets its edits. Rebase only onto the same source rows."""
    editors = state["editors"]
    identity = [(row["doi"].casefold(), row.get("file_key")) for row in candidates]
    previous = editors.get(key)
    if previous and identity == previous[0] and editor_key == previous[1]:
        _, _, originals, edits = previous
        if originals == preview:
            return [{**row, **edits.get(i, {})} for i, row in enumerate(preview)]
        editable = {"タイトル", "著者", "雑誌", "年", "DOI", "URL", "巻", "号", "ページ", "出版社", "重複時の処理"}
        for index, changes in st.session_state.get(editor_key, {}).get("edited_rows", {}).items():
            edits.setdefault(int(index), {}).update({k: v for k, v in changes.items() if k in editable})
        for index, changes in edits.items():
            if not 0 <= index < len(preview):
                continue
            current, old = preview[index], originals[index]
            if "DOI" in changes and normalize_doi(changes["DOI"]).casefold() != identity[index][0]:
                # A retry always concerns the submitted DOI, not the one typed in the grid.
                changes.update({**{name: old[name] for name in editable}, **changes})
                changes["取得状況"] = "DOI変更済み。元のDOIの再取得結果は反映していません"
            if (old["判定"], old["既存ID"]) != (current["判定"], current["既存ID"]):
                changes.pop("重複時の処理", None)
    else:
        edits = {}
    editors[key] = (identity, editor_key, preview, edits)
    return [{**row, **edits.get(i, {})} for i, row in enumerate(preview)]
