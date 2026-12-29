"""Directed links explicitly confirmed by the reader, never inferred from Word usage."""

from collections import Counter, defaultdict
from hashlib import sha256
import re

import streamlit as st

from research_crossref import reference_candidates
from research_project import Reference, paper_labels, reference_doi


def doi_index(papers):
    index = defaultdict(list)
    for key, paper in papers.items():
        if doi := reference_doi(paper.get("doi")):
            index[doi].append(key)
    return index


def resolve_references(references, papers):
    index = doi_index(papers)
    resolved = {}
    for link in references:
        matches = index.get(link.doi, [])
        if link.source not in papers:
            status = "引用元なし"
        elif len(matches) > 1:
            status = "要確認（DOI重複）"
        elif not matches:
            status = "未登録"
        elif link.source == matches[0]:
            status = "要確認（自己参照）"
        else:
            status = "登録済み"
        target = matches[0] if status == "登録済み" else None
        resolved[link.source, link.doi] = (status, target)
    return resolved


def shared_dois(resolved):
    counts = Counter(doi for (_, doi), (status, _) in resolved.items() if status in ("登録済み", "未登録"))
    return {doi for doi, count in counts.items() if count > 1}


def graph_dot(resolved, labels):
    """Stable node ids, restricted plain labels, no URLs or HTML attributes from metadata."""
    lines = ['digraph citations {', 'rankdir=LR;', 'node [shape=box,style="rounded,filled",fontname="sans-serif",'
             'fontsize=12,color="#8793a1",fontcolor="#18343f"];', 'edge [color="#178376"];']
    nodes = {}

    def node(key, label, color):
        if key not in nodes:
            nodes[key] = f"n{len(nodes)}"
            short = re.sub(r"[^\w .,:/()+-]", " ", label)[:36]
            if len(label) > 36:
                short += "..."
            lines.append(f'{nodes[key]} [label="{short}",fillcolor="{color}"];')
        return nodes[key]

    for (source, doi), (status, target) in resolved.items():
        if status not in ("登録済み", "未登録"):
            continue
        left = node(source, labels[source], "#e4f6f2")
        right = node(target, labels[target], "#e4f6f2") if target else node(doi, doi, "#ffedce")
        lines.append(f"{left} -> {right};")
    return "\n".join([*lines, "}"])


def _add_links(project, papers, labels, prefix):
    options = list(dict.fromkeys([k for k in project.selected if k in papers] + list(papers)))
    source = st.selectbox("引用元の論文", options, format_func=labels.get, key=prefix + "origin")
    if not source:
        return
    own = reference_doi(papers[source].get("doi"))
    key = f"{prefix}links_{source}_"
    if own:
        with st.expander("Crossrefの参考文献候補"):
            st.text(f"送信先：api.crossref.org　/　送信するDOI：{own}")
            if st.button("このDOIを送信して候補を取得", key=key + "fetch_" + own, icon=":material/cloud_download:"):
                st.session_state.pop("research_references", None)
                try:
                    st.session_state["research_references"] = (key, own, reference_candidates(own))
                except ValueError as exc:
                    st.warning(str(exc))
    fetched = st.session_state.get("research_references")
    choices = []
    if fetched and fetched[:2] == (key, own):
        choices = fetched[2]
        if not choices:
            st.info("DOI付きの参考文献候補がありません。")
    manually = st.text_area(
        "引用先のDOI（1行に1件）", key=key + "manual", height=86, max_chars=30000,
        placeholder="10.xxxx/…",
    )
    entries = list(dict.fromkeys(line.strip() for line in manually.splitlines() if line.strip()))
    invalid = [line for line in entries if not reference_doi(line) or reference_doi(line) == own]
    if invalid:
        st.warning(f"形式が不正か引用元と同じDOIのため除外：{len(invalid)}件")
    requested = list(dict.fromkeys(reference_doi(line) for line in entries if line not in invalid))
    existing = {link.doi for link in project.references if link.source == source}
    candidates = list(dict.fromkeys(d for d in requested + choices if d not in existing))
    if not candidates:
        if requested:
            st.caption("すでに確認済みです。")
        return
    index = doi_index(papers)

    def label(doi):
        matches = index[doi]
        description = labels[matches[0]] if len(matches) == 1 else "要確認（DOI重複）" if matches else "未登録"
        return f"{doi} ・ {description}"

    revision = sha256("\n".join(candidates).encode()).hexdigest()[:12]
    checked = st.multiselect(
        "確認した引用先", candidates, default=[d for d in requested if d not in existing], format_func=label,
        key=key + revision, placeholder="引用先を選択",
    )
    if len(checked) + len(project.references) > 2000:
        st.warning("引用関係は1プロジェクトあたり2,000件までです。")
    elif st.button("引用関係を確定", disabled=not checked, type="primary", icon=":material/add:"):
        project.references.extend(Reference(source=source, doi=d) for d in checked)
        st.session_state["research_version"] += 1
        st.rerun()


def render_map(project, papers, prefix, *, open_paper):
    labels = paper_labels(papers)
    with st.expander("引用関係を追加", expanded=not project.references):
        _add_links(project, papers, labels, prefix)
    resolved = resolve_references(project.references, papers)
    if not resolved:
        return
    shared = shared_dois(resolved)
    st.caption(f"確認済み {len(resolved)}件　・　共通の引用先 {len(shared)}件　・　"
               f"未登録 {len({d for (_, d), (s, _) in resolved.items() if s == '未登録'})}件")
    mode = st.segmented_control(
        "表示対象", ["すべて", "共通の引用先", "未登録", "要確認"], default="すべて", key=prefix + "map_filter",
    )
    visible = {}
    for pair, value in resolved.items():
        status, _ = value
        if mode == "共通の引用先" and pair[1] not in shared:
            continue
        if mode == "未登録" and status != mode:
            continue
        if mode == "要確認" and status in ("登録済み", "未登録"):
            continue
        visible[pair] = value
    if not visible:
        st.info("該当する引用関係はありません。")
        return
    offset = 0
    if len(visible) > 12:
        offset = st.selectbox("表示範囲", list(range(0, len(visible), 12)),
                              format_func=lambda n: f"{n + 1}～{min(n + 12, len(visible))}件")
    view = dict(list(visible.items())[offset:offset + 12])
    if any(status in ("登録済み", "未登録") for status, _ in view.values()):
        st.caption("引用元 → 引用先　・　緑：登録済み　橙：未登録")
        st.graphviz_chart(graph_dot(view, labels), width="stretch")
    st.subheader("引用関係の一覧")
    for (source, doi), (status, target) in view.items():
        st.divider()
        st.text(f"{labels.get(source, '引用元なし')}\n→ {labels.get(target, doi)}")
        st.text(f"{status}　{doi}" if target else status)
        token = prefix + "link_" + sha256(f"{source} {doi}".encode()).hexdigest()[:16]
        with st.container(horizontal=True):
            if source in papers and st.button("引用元", key=token + "_from", icon=":material/article:"):
                open_paper(papers[source]["id"])
            if target and st.button("引用先", key=token + "_to", icon=":material/article:"):
                open_paper(papers[target]["id"])
            with st.popover("解除", key=token + "_pop", icon=":material/link_off:"):
                if st.button("この引用関係を解除", key=token + "_remove"):
                    project.references.remove(Reference(source=source, doi=doi))
                    st.rerun()
