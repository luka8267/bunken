"""Manual, consent-gated discovery; the saved project never grants network access."""

from datetime import date, timedelta
from hashlib import sha256
import re
import unicodedata
from urllib.parse import quote

from pydantic import ValidationError
import streamlit as st

from bibliography_utils import metadata_from_crossref, title_for_match
from paper_utils import fetch_trashed_papers, normalize_text_db_value
from research_crossref import crossref_works
from research_map import resolve_references, shared_dois
from research_project import Feed, reference_doi


SHARED = "共通の引用先"
LIMIT = 25


def feed_label(feed):
    suffix = f" / 過去{feed.days}日" if feed.mode != SHARED else ""
    return f"{feed.mode}：{feed.term}{suffix}"


def lookup(feed, today):
    if feed.mode == SHARED:
        return crossref_works(doi=feed.term)
    since = today - timedelta(days=feed.days - 1)
    params = {
        "query.author" if feed.mode == "著者名" else "query.bibliographic": feed.term,
        "filter": f"type:journal-article,from-pub-date:{since},until-pub-date:{today}",
        "rows": LIMIT, "sort": "published", "order": "desc",
        "select": "DOI,title,author,container-title,issued,published-online,published-print,volume,issue,page,article-number,publisher",
    }
    return crossref_works(params=params)


def _tokens(text):
    return re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())


def _matches(feed, candidate):
    if feed.mode == SHARED:
        return candidate["doi"] == feed.term
    tokens = _tokens(feed.term)
    if not tokens:
        return False
    if feed.mode == "著者名":
        return any(
            set(tokens).issubset(_tokens(normalize_text_db_value(author)))
            for author in candidate["author_list"]
        )
    title = " ".join(_tokens(candidate["title"]))
    return all(word in title for word in tokens)


def new_candidates(feed, works, library):
    excluded = {reference_doi(p.get("doi")) for p in library}.union(feed.seen)
    without_doi = {
        (title_for_match(p.get("title")), str(p.get("year"))) for p in library if not reference_doi(p.get("doi"))
    }
    result = []
    for work in works:
        doi = reference_doi(work.get("DOI"))
        if not doi or doi in excluded:
            continue
        try:
            candidate = metadata_from_crossref(work)
        except (IndexError, KeyError, AttributeError, TypeError, ValueError):
            continue
        candidate["doi"] = doi
        if not candidate["title"] or not _matches(feed, candidate):
            continue
        if (title_for_match(candidate["title"]), str(candidate["year"])) in without_doi:
            continue
        candidate["url"] = "https://doi.org/" + quote(doi, safe="/+")
        candidate["import_author_names"] = [normalize_text_db_value(a) for a in candidate["author_list"]]
        result.append(candidate)
        excluded.add(doi)
    return result


def _feed_selector(project, shared, prefix):
    options = [""] + [feed_label(f) for f in project.feeds]
    selected = st.selectbox(
        "新着・関連論文の条件", options, format_func=lambda v: v or "新しい条件", key=prefix + "feed",
    )
    if selected:
        feed = project.feeds[options.index(selected) - 1]
        with st.popover("条件を削除", icon=":material/delete:"):
            if st.button("確認済みの履歴も削除"):
                project.feeds.remove(feed)
                st.session_state.pop("research_discovery", None)
                st.session_state["research_version"] += 1
                st.rerun()
        if feed.mode == SHARED and feed.term not in shared:
            st.info("このDOIは共通の未登録文献ではなくなりました。")
            return None
        return feed
    mode = st.radio("探し方", ["キーワード", "著者名", SHARED], horizontal=True, key=prefix + "mode")
    if mode == SHARED:
        if not shared:
            st.info("引用マップに未登録の共通引用先はありません。")
            return None
        term = st.selectbox("共通の未登録DOI", sorted(shared))
        days = 30
    else:
        col1, col2 = st.columns([3, 1])
        term = col1.text_input(mode, max_chars=120, key=prefix + mode).strip()
        days = col2.selectbox("期間", [7, 30, 90, 365], index=1, format_func=lambda n: f"過去{n}日")
    if not term or (mode != SHARED and not _tokens(term)):
        return None
    try:
        current = Feed(mode=mode, term=term, days=days)
    except ValidationError:
        st.warning("検索条件を確認してください。")
        return None
    return next((f for f in project.feeds if feed_label(f) == feed_label(current)), current)


def render_discovery(client, user_id, project, papers, prefix, *, review_import, refresh):
    resolved = resolve_references(project.references, papers)
    shared = shared_dois(resolved) & {d for (_, d), (status, _) in resolved.items() if status == "未登録"}
    feed = _feed_selector(project, shared, prefix)
    if not feed:
        return
    label = feed_label(feed)
    token = prefix + sha256(label.encode()).hexdigest()[:16]
    if feed not in project.feeds:
        if st.button("条件を保存", icon=":material/bookmark_add:", disabled=len(project.feeds) >= 50):
            project.feeds.append(feed)
            st.rerun()
    else:
        st.caption(f"保存済み　・　確認済み {len(feed.seen)}件")
    rule = {"著者名": "同じ著者の名前に全語一致", "キーワード": "タイトルに全語を含む", SHARED: "共通の引用先のDOIと一致"}
    st.text(f"照合条件：{rule[feed.mode]}\n送信先：api.crossref.org　/　{label}")
    if feed.mode != SHARED:
        st.caption(f"Crossrefの出版日順・先頭{LIMIT}件を照合")
    consent = st.checkbox("この条件でCrossrefへの送信を許可", key=token + "_consent")
    run = st.button("新着を確認" if feed.mode != SHARED else "関連論文を確認", type="primary",
                    icon=":material/search:", key=token + "_run", disabled=not consent, on_click=refresh)
    if run and consent:
        st.session_state.pop("research_discovery", None)
        try:
            trashed = fetch_trashed_papers(client, user_id, columns="id,title,doi,year")
        except Exception:
            st.warning("ゴミ箱と照合できなかったので、外部検索を中止しました。")
            return
        try:
            works = lookup(feed, date.today())
        except ValueError as exc:
            st.warning(str(exc))
            return
        matches = new_candidates(feed, works, [*papers.values(), *trashed])
        st.session_state["research_discovery"] = (project.owner, label, matches)
    previous = st.session_state.get("research_discovery")
    if not previous or previous[:2] != (project.owner, label):
        return
    existing = {reference_doi(p.get("doi")) for p in papers.values()}
    candidates = {p["doi"]: p for p in previous[2] if p["doi"] not in existing and p["doi"] not in feed.seen}
    if not candidates:
        st.info("確認した範囲に新しい候補はありません。")
        return
    st.subheader(f"新しい候補 {len(candidates)}件")
    st.dataframe(
        [{"タイトル": p["title"], "著者": p["authors"], "掲載誌": p["journal"], "年": p["year"], "DOI": p["doi"]}
         for p in candidates.values()], hide_index=True, width="stretch",
    )
    selected = st.multiselect(
        "候補を選択", list(candidates), format_func=lambda d: f"{candidates[d]['title']} / {d}",
        key=token + "_selection", placeholder="論文名またはDOI",
    )
    if not selected:
        return
    with st.container(horizontal=True):
        if st.button("インポート前に確認", icon=":material/preview:"):
            review_import([candidates[doi] for doi in selected])
        if feed in project.feeds:
            if st.button("確認済みにする", icon=":material/done:", disabled=len(feed.seen) + len(selected) > 2000):
                feed.seen.extend(selected)
                st.rerun()
