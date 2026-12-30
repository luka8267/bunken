"""Session-local full-text search over the current library selection."""

from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
import re
import sys
import unicodedata

import streamlit as st

try:
    import fitz
except ImportError:
    fitz = None

from paper_utils import (
    BUCKET_NAME,
    PDF_ANNOTATION_TYPES,
    download_pdf_from_storage,
    drawing_comments,
    has_attachment_path,
    normalize_text_db_value,
)


_STATE = "_library_search"
_MAX_PDF_BYTES = 50 * 1024 * 1024
_CACHE_BYTES = 16 * 1024 * 1024
_MAX_EXCERPTS = 1000
_OCR_LIMIT = 12
_OCR_DPI = 160
_PER_PAGE = 10
_ANNOTATION_PAGE = 250
_CJK = r"一-鿿ぁ-ヿ々ー"


def _text(value):
    return normalize_text_db_value(value).strip()


def _normalize(text):
    text = unicodedata.normalize("NFKC", text)
    # Japanese line wrapping need not indicate a word boundary.
    text = re.sub(rf"(?<=[{_CJK}])[^\S\n]*\n\s*(?=[{_CJK}])", "", text)
    return " ".join(text.split())


def _excerpt(text, pattern):
    match = pattern.search(text)
    if not match:
        return ""
    start = max(0, match.start() - 60)
    end = min(len(text), match.end() + 100)
    chunks = ["..." if start else ""]
    for found in pattern.finditer(text, start, end):
        chunks.extend((escape(text[start:found.start()]), "<mark>", escape(found[0]), "</mark>"))
        start = found.end()
    chunks.append(escape(text[start:end]))
    if end < len(text):
        chunks.append("...")
    return "".join(chunks)


@dataclass
class _Hit:
    paper_id: str
    source: str
    excerpt: str
    page: int | None


@dataclass
class _Results:
    pattern: re.Pattern
    hits: list[_Hit] = field(default_factory=list)
    total: int = 0
    issues: Counter = field(default_factory=Counter)
    pdf_issues: dict[str, list[str]] = field(default_factory=dict)
    cached: int = 0
    ocr_pages: int = 0
    remaining: int = 0

    def check(self, paper_id, source, text, page=None):
        if len(self.hits) >= _MAX_EXCERPTS:
            self.total += bool(self.pattern.search(text))
            return
        excerpt = _excerpt(text, self.pattern)
        if excerpt:
            self.total += 1
            self.hits.append(_Hit(paper_id, source, excerpt, page))


def _search_notes(results, paper_id, notes):
    # Same storage format as app.combine_structured_notes; importing app runs the UI.
    before, _, citation = notes.partition("--- 引用予定メモ ---")
    base, _, reading = before.partition("--- 読書メモ ---")
    results.check(paper_id, "基本メモ", _normalize(base))
    results.check(paper_id, "読書メモ", _normalize(reading))
    for page, text in citation_passages(citation):
        results.check(paper_id, "引用予定メモ", _normalize(text), page)


def citation_passages(citation):
    # Only the copied annotation line carries a page, not subsequent free-form notes.
    start = 0
    for line in re.finditer(r"(?m)^(?:- )?p\.([1-9]\d{0,6}) / .*", citation):
        if before := citation[start:line.start()].strip():
            yield None, before
        yield int(line[1]), line[0]
        start = line.end()
    if tail := citation[start:].strip():
        yield None, tail


def _search_annotations(supabase, user_id, paper_ids, results):
    for paper_id, number, label, quote, note in annotation_passages(supabase, user_id, paper_ids, results.issues):
        text = _normalize(" / ".join(filter(None, (quote, note))))
        results.check(paper_id, f"PDF注釈・{label}", text, number)


def annotation_passages(supabase, user_id, paper_ids, issues):
    # Load potentially large drawings separately, only for pages that have them.
    for first in range(0, len(paper_ids), 40):
        batch = paper_ids[first:first + 40]
        offset = 0
        while True:
            try:
                response = (
                    supabase.table("pdf_annotations")
                    .select("id,user_id,paper_id,page_number,annotation_type,selected_text,note", count="exact")
                    .eq("user_id", user_id)
                    .in_("paper_id", batch)
                    .order("paper_id").order("page_number").order("id")
                    .range(offset, offset + _ANNOTATION_PAGE - 1)
                    .execute()
                )
                rows = response.data or []
                if response.count is None or (offset < response.count and not rows):
                    raise RuntimeError("PDF注釈の取得が途中で停止しました。")
            except Exception:
                issues["PDF注釈の取得失敗"] += len(batch)
                break
            drawings = {}
            for row in rows:
                paper_id = _text(row.get("paper_id"))
                if _text(row.get("user_id")) != user_id or paper_id not in batch:
                    continue
                page = _text(row.get("page_number"))
                number = int(page) if re.fullmatch(r"[1-9]\d{0,8}", page) else None
                if row.get("annotation_type") == "drawing" and row.get("id"):
                    drawings[row["id"]] = (paper_id, number)
                label = PDF_ANNOTATION_TYPES.get(row.get("annotation_type"), "注釈")
                quote, note = _text(row.get("selected_text")), _text(row.get("note"))
                if quote or note or row.get("annotation_type") != "drawing":
                    yield paper_id, number, label, quote, note
            yield from _drawing_passages(supabase, user_id, drawings, issues)
            offset += len(rows)
            if offset >= response.count:
                break


def _drawing_passages(supabase, user_id, drawings, issues):
    ids = list(drawings)
    for start in range(0, len(ids), 8):
        batch = ids[start:start + 8]
        try:
            rows = (supabase.table("pdf_annotations").select("id,user_id,paper_id,drawing_data")
                    .eq("user_id", user_id).eq("annotation_type", "drawing")
                    .in_("id", batch).execute().data or [])
        except Exception:
            issues["マーカーコメントの取得失敗"] += len(batch)
            continue
        seen = set()
        for row in rows:
            key = row.get("id")
            if key not in batch or row.get("user_id") != user_id or key in seen:
                continue
            paper_id, number = drawings[key]
            if _text(row.get("paper_id")) != paper_id:
                continue
            seen.add(key)
            drawing = row.get("drawing_data")
            for comment in drawing_comments(drawing):
                yield paper_id, number, "マーカーコメント", "", comment
            if isinstance(drawing, dict) and isinstance(drawing.get("objects"), list) and any(
                isinstance(obj, dict) and obj.get("type") in ("marker", "pen") for obj in drawing["objects"]
            ):
                yield paper_id, number, "手書き注釈", "", ""
        if len(seen) != len(batch):
            issues["マーカーコメントの取得失敗"] += len(batch) - len(seen)


def _owned_path(user_id, path):
    return (
        path.startswith(user_id + "/")
        and not re.search(r"[\\%?#\x00-\x1f]", path)
        and all(part not in {"", ".", ".."} for part in path.split("/"))
    )


def _pdf_size(supabase, path):
    bucket = supabase.storage.from_(BUCKET_NAME)
    if not hasattr(bucket, "info"):
        return 0
    info = bucket.info(path)
    if isinstance(info, list):
        info = info[0] if info else {}
    if not isinstance(info, dict):
        return 0
    return int((info.get("metadata") or {}).get("size") or info.get("size") or 0)


def _download_pdf(supabase, path, issues):
    too_large = f"PDFが{_MAX_PDF_BYTES // (1024 * 1024)}MB超"
    if fitz is None:
        issues["PDF読取機能が利用できません"] += 1
        return None
    if _pdf_size(supabase, path) > _MAX_PDF_BYTES:
        issues[too_large] += 1
        return None
    data = download_pdf_from_storage(supabase, path)
    if not data:
        issues["PDF取得失敗"] += 1
        return None
    if len(data) > _MAX_PDF_BYTES:
        issues[too_large] += 1
        return None
    return data


def _page_fields(document, index):
    # Return readable content even if another part of this page is damaged.
    try:
        page = document.load_page(index)
    except Exception:
        yield "PDF本文", None
        return
    try:
        yield "PDF本文", _normalize(page.get_text("text"))
    except Exception:
        yield "PDF本文", None
    try:
        for annotation in page.annots():
            yield "PDF内注釈", _normalize(_text(annotation.info.get("content")))
    except Exception:
        yield "PDF内注釈", None


@dataclass
class _PdfText:
    parts: list[tuple[str, str, int]] = field(default_factory=list)
    size: int = 512
    has_text: bool = False
    pending: deque[int] = field(default_factory=deque)
    has_ocr: bool = False
    ocr_failed: int = 0

    def add(self, source, text, number):
        # Bound retained text, never the number of pages searched.
        self.has_text |= source == "PDF本文"
        self.has_ocr |= source == "画像の文字認識"
        self.size += sys.getsizeof(text) + 128
        if self.size <= _CACHE_BYTES:
            self.parts.append((source, text, number))
        else:
            self.parts.clear()

    def store(self, cache, key):
        cache.pop(key, None)
        if self.size > _CACHE_BYTES:
            return
        used = sum(pdf.size for pdf in cache.values())
        while cache and used + self.size > _CACHE_BYTES:
            used -= cache.popitem(last=False)[1].size
        cache[key] = self


def _scan_pdf(data, paper_id, results, progress):
    pdf = _PdfText()
    failed = False
    with fitz.open(stream=data, filetype="pdf") as document:
        if document.needs_pass:
            results.issues["パスワード付きPDF"] += 1
            return None
        for number in range(1, document.page_count + 1):
            if number % 25 == 0:
                progress(number, document.page_count)
            for source, text in _page_fields(document, number - 1):
                if text is None:
                    failed = True
                elif text:
                    results.check(paper_id, source, text, number)
                    pdf.add(source, text, number)
                elif source == "PDF本文":
                    pdf.pending.append(number)
                    pdf.size += 40
    if failed:
        results.issues["読取失敗ページあり"] += 1
        return None
    return pdf


def _ocr_text(page, tessdata):
    # Bound the raster before PyMuPDF renders the full page.
    w, h = page.rect.width * _OCR_DPI / 72, page.rect.height * _OCR_DPI / 72
    if w * h > 6_000_000 or max(w, h) > 6000:
        raise ValueError("OCR page too large")
    text_page = page.get_textpage_ocr(language="eng+jpn", dpi=_OCR_DPI, full=True, tessdata=tessdata)
    return _normalize(page.get_text("text", textpage=text_page))


def _ocr_data():
    try:
        path = fitz.get_tessdata()
        if all((Path(path) / f"{lang}.traineddata").is_file() for lang in ("eng", "jpn")):
            return path
    except (AttributeError, OSError, RuntimeError, TypeError):
        pass
    return None


def _read_images(data, pdf, paper_id, results, progress, tessdata):
    with fitz.open(stream=data, filetype="pdf") as doc:
        while pdf.pending and results.ocr_pages < _OCR_LIMIT:
            number = pdf.pending[0]
            results.ocr_pages += 1
            progress(number, doc.page_count)
            try:
                text = _ocr_text(doc.load_page(number - 1), tessdata)
            except Exception:
                # Don't let damaged pages exhaust each subsequent batch.
                pdf.ocr_failed += 1
            else:
                if text:
                    results.check(paper_id, "画像の文字認識", text, number)
                    pdf.add("画像の文字認識", text, number)
            pdf.pending.popleft()
    results.remaining += len(pdf.pending)


def _search_pdf(supabase, user_id, paper_id, record, cache, results, progress, *, ocr=False, tessdata=None):
    path = _text(record.get("pdf_path"))
    if not has_attachment_path(path):
        results.issues["PDFなし"] += 1
        return
    if not _owned_path(user_id, path):
        results.issues["PDF保存先を確認できません"] += 1
        return

    key = (user_id, paper_id, path, _text(record.get("updated_at")))
    data = None
    changed = key not in cache
    if not changed:
        cache.move_to_end(key)
        pdf = cache[key]
        results.cached += 1
        for source, text, page in pdf.parts:
            if ocr or source != "画像の文字認識":
                results.check(paper_id, source, text, page)
    else:
        try:
            data = _download_pdf(supabase, path, results.issues)
            if data is None:
                return
            pdf = _scan_pdf(data, paper_id, results, progress)
        except Exception:
            results.issues["PDF取得・読取失敗"] += 1
            return
        if pdf is None:
            return
    if ocr and pdf.pending:
        if not tessdata:
            results.issues["OCRの言語データがありません"] += 1
        elif results.ocr_pages >= _OCR_LIMIT:
            results.remaining += len(pdf.pending)
        else:
            try:
                data = data or _download_pdf(supabase, path, results.issues)
                if data:
                    changed = True
                    _read_images(data, pdf, paper_id, results, progress, tessdata)
            except Exception:
                results.issues["画像PDFの読取失敗"] += 1
    if changed:
        pdf.store(cache, key)
    if ocr and pdf.ocr_failed:
        results.issues["OCRで読み取れないページあり"] += 1
    elif not pdf.has_text and not (ocr and (pdf.has_ocr or pdf.pending)):
        results.issues["本文テキストなし（画像PDF等）"] += 1


def _search(supabase, user_id, papers, query, include_pdf, cache, progress, *, bibliography=False, ocr=False):
    results = _Results(re.compile(re.escape(query), re.IGNORECASE))
    for paper_id, paper in papers.items():
        if bibliography:
            for field_name, label in (("title", "タイトル"), ("authors", "著者"), ("journal", "掲載誌"), ("doi", "DOI")):
                results.check(paper_id, label, _normalize(_text(paper.get(field_name))))
        _search_notes(results, paper_id, _text(paper.get("notes")))
    _search_annotations(supabase, user_id, list(papers), results)
    if include_pdf:
        tessdata = _ocr_data() if ocr else None
        total = len(papers)
        for index, (paper_id, paper) in enumerate(papers.items()):
            def show_progress(page=0, count=0, index=index):
                label = f"PDF検索 {index + 1}/{total}件"
                if count:
                    label += f" ・ {page}/{count}ページ"
                progress((index + page / max(count, 1)) / total, text=label)

            show_progress()
            before = results.issues.copy()
            _search_pdf(supabase, user_id, paper_id, paper, cache, results, show_progress, ocr=ocr, tessdata=tessdata)
            if failed := list((results.issues - before).keys() - {"PDFなし"}):
                results.pdf_issues[paper_id] = failed
    progress(1.0, text="検索完了")
    return results


def session_pdf_cache(user_id):
    state = st.session_state.get(_STATE)
    if state and state["user_id"] != user_id:
        clear_library_search()
    return st.session_state.setdefault(_STATE, {"user_id": user_id, "cache": OrderedDict()})["cache"]


def clear_library_search(*, keep_pages=False):
    """Ordinary edits invalidate hits. Only version-matched pages can be reused."""
    state = st.session_state.pop(_STATE, None)
    st.session_state.pop("research_search_results", None)
    if state:
        if keep_pages:
            st.session_state[_STATE] = {"user_id": state["user_id"], "cache": state["cache"]}
        for name in ("query", "include_pdf", "ocr", "page"):
            st.session_state.pop(f"library_search_{state['user_id']}_{name}", None)


def ocr_option(key, *, value=False):
    return st.checkbox("画像ページも文字認識（OCR・日英）", key=key, value=value,
                       help=f"PDF検索時、本文を抽出できないページを対象にします。1回につき{_OCR_LIMIT}ページまで。")


def search_progress_summary(results, papers):
    if results.cached or results.ocr_pages:
        st.caption(f"本文を再利用したPDF {results.cached}件　・　OCR実行 {results.ocr_pages}ページ")
    if results.remaining:
        st.warning(f"OCR未処理：{results.remaining}ページ。同じ条件で再検索してください。"
                   "件数が減らなければ対象を絞り込んでください。")
    if results.pdf_issues:
        with st.expander("全文を確認できなかった文献"):
            for pid, problems in results.pdf_issues.items():
                st.text(f"{_text(papers[pid].get('title'))} ・ {' / '.join(problems)}")


def _render_results(results, papers, user_id, key, open_paper, open_pdf):
    search_progress_summary(results, papers)
    if results.issues:
        st.caption(" / ".join(f"{label}: {count}件" for label, count in results.issues.items()))
    if not results.total:
        st.info("検索できた範囲に一致する箇所はありません。")
        return

    shown = len(results.hits)
    summary = f"一致 {results.total}件"
    if results.total > shown:
        summary += f"（先頭{shown}件を表示）"
    st.caption(summary)
    start = 0
    if shown > _PER_PAGE:
        start = st.selectbox(
            "検索結果",
            range(0, shown, _PER_PAGE),
            format_func=lambda i: f"{i + 1}～{min(i + _PER_PAGE, shown)}件",
            key=key + "_page",
        )
    for i, hit in enumerate(results.hits[start:start + _PER_PAGE], start):
        paper = papers[hit.paper_id]
        title = escape(_text(paper.get("title")) or "無題")
        page = f" ・ p.{hit.page}" if hit.page else ""
        content, detail, pdf = st.columns([4, 1, 1], vertical_alignment="center")
        with content:
            # No Markdown links, remote images or interactive content from search data.
            st.html(
                '<div style="overflow-wrap:anywhere">'
                f"<strong>{title}</strong> ・ {escape(hit.source)}{page}<br>{hit.excerpt}</div>"
            )
        if detail.button("文献を開く", key=f"{key}_paper_{i}", width="stretch"):
            open_paper(hit.paper_id)
        if (
            hit.page and _owned_path(user_id, _text(paper.get("pdf_path")))
            and pdf.button(f"PDF p.{hit.page} を開く", key=f"{key}_pdf_{i}", width="stretch")
        ):
            open_pdf(hit.paper_id, hit.page)


def render_library_search(supabase, user_id, records, *, open_paper, open_pdf):
    """Render inside the parent's expander, after applying all list filters."""
    user_id = _text(user_id)
    if not user_id:
        clear_library_search()
        return
    session_pdf_cache(user_id)
    papers = {
        _text(row["id"]): row for row in records or []
        if _text(row.get("user_id")) == user_id and _text(row.get("id"))
    }
    state = st.session_state[_STATE]
    if not papers:
        state.pop("results", None)
        state.pop("scope", None)
        st.caption("検索対象の文献がありません。")
        return

    key = f"library_search_{user_id}"
    st.caption(f"絞り込み中の文献 {len(papers)}件 ・ 基本メモ、読書メモ、引用予定メモ、PDF注釈")
    with st.form(key + "_form", border=False):
        field_col, submit_col = st.columns([4, 1], vertical_alignment="bottom")
        query = field_col.text_input(
            "全文検索の語句", value=state.get("query", ""), max_chars=160, key=key + "_query"
        )
        with submit_col:
            submitted = st.form_submit_button(
                "全文検索", key=key + "_submit", type="primary", width="stretch"
            )
        include_pdf = st.checkbox(
            "添付PDFの本文・ファイル内注釈を含める", value=state.get("include_pdf", True),
            key=key + "_include_pdf",
        )
        ocr = ocr_option(key + "_ocr", value=state.get("ocr", False))

    if not submitted and "results" not in state:
        return
    scope = {
        paper_id: tuple(_text(row.get(k)) for k in ("pdf_path", "updated_at", "notes"))
        for paper_id, row in papers.items()
    }
    if submitted or state.get("scope") != scope:
        state.pop("results", None)
        state.pop("scope", None)
        st.session_state.pop(key + "_page", None)
    if submitted:
        query = _normalize(query)
        if not query:
            st.warning("検索する語句を入力してください。")
            return
        progress = st.progress(0, text="メモ・PDF注釈を検索中")
        try:
            results = _search(
                supabase, user_id, papers, query, include_pdf, state["cache"], progress.progress, ocr=ocr
            )
        finally:
            progress.empty()
        state.update(scope=scope, results=results, query=query, include_pdf=include_pdf, ocr=ocr)

    if "results" in state:
        _render_results(state["results"], papers, user_id, key, open_paper, open_pdf)
        st.button("検索結果とキャッシュをクリア", key=key + "_clear", on_click=clear_library_search)
