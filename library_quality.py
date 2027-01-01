"""Offline bibliography checks and user-scoped, deferred exports."""

import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from functools import partial

import streamlit as st

import bibliography_utils as bibliography
import paper_utils as papers
from library_protection import LibraryConflict, read_item, write_item


_LABELS = {
    "title": "タイトル", "authors": "著者", "journal": "雑誌名", "year": "出版年",
    "doi": "DOI", "volume": "巻", "issue": "号", "pages": "ページ / 論文番号",
    "publisher": "出版社", "url": "URL",
}
_SITE_SUFFIX = re.compile(
    r"(?:[|｜]|\s[-–—]\s|\()\s*(?:Wiley Online Library|ACS Publications|"
    r"ScienceDirect|Springer(?: Nature)?\s*Link|PubMed(?: Central)?|PMC|"
    r"Google Scholar|Google Chrome|Microsoft Edge|Mozilla Firefox|ResearchGate|"
    r"Taylor & Francis Online|Oxford Academic|J-STAGE|CiNii Research|Nature(?:\s.+)?|"
    r"MDPI|RSC Publishing|IEEE Xplore|JSTOR|De Gruyter|SAGE Journals|ACM Digital Library)\)?$",
    re.IGNORECASE,
)
_ORGANIZATION = re.compile(
    r"\b(?:university|institute|association|society|committee|consortium|group|"
    r"collaboration|organi[sz]ation|agency|team|centers?|department|council|foundation|"
    r"laboratories|inc|ltd|corporation|ministry|office|bank)\b",
    re.IGNORECASE,
)
_INITIALS = re.compile(r"(?:[A-Z](?:\.[ -]?|[ -])){0,2}[A-Z]\.?")
_NAME = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’\-]+")
_PLACEHOLDERS = {"nan", "none", "null", "<na>", "nat", "n/a"}


def _has_placeholder(value):
    if isinstance(value, dict):
        return any(_has_placeholder(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_placeholder(v) for v in value)
    return value is not None and str(value).strip().casefold() in _PLACEHOLDERS


def _clean_authors(value):
    # Clean components before the existing formatters evaluate them as booleans (pd.NA).
    if isinstance(value, (list, tuple)):
        return [name for author in value if (name := _clean_authors(author))]
    if isinstance(value, dict):
        return {k: text for k, v in value.items() if (text := bibliography.clean_text(v))}
    return bibliography.clean_text(value)


def _has_site_suffix(title, journal, publisher):
    if _SITE_SUFFIX.search(title):
        return True
    parts = re.split(r"\s*[|｜]\s*|\s+[-–—]\s+", title)
    if len(parts) < 2 or not parts[-1]:
        return False
    suffix = parts[-1].casefold()
    return suffix in {journal.casefold(), publisher.casefold()} or bool(
        re.search(r"[|｜]\s*[^|｜]*\b(?:journal|publications|library|press)\b", title, re.I)
    )


def _author_issues(record):
    structured = record.get("author_list")
    authors = _clean_authors(structured) if isinstance(structured, list) else None
    authors = authors or _clean_authors(record.get("authors"))
    if isinstance(authors, str):
        authors = [
            name for part in re.split(r"[;|]", authors)
            for name in ([part] if _ORGANIZATION.search(part) else re.split(r"\s+and\s+", part))
        ]
    elif not isinstance(authors, (list, tuple)):
        authors = [authors]

    issues = {}
    found = False
    for author in authors:
        name = bibliography.clean_text(author)
        if not name:
            continue
        found = True
        if _ORGANIZATION.search(name) or re.search(r"[ぁ-ヿ一-鿿々]", name):
            continue
        if isinstance(author, dict) and not author.get("literal"):
            family = bibliography.clean_text(author.get("family"))
            given = bibliography.clean_text(author.get("given"))
        else:
            # A standalone literal may be an institution or a mononym.
            if isinstance(author, dict) and " " not in name and "," not in name:
                continue
            family, _, given = (part.strip() for part in name.partition(","))
            if " " in family and not _INITIALS.fullmatch(family):
                family, given = family.rsplit(" ", 1)
                if _NAME.fullmatch(family) and _INITIALS.fullmatch(given):
                    issues.setdefault("著者の姓名順", f"「{family} {given}」の姓と名の順序を確認してください。")
                continue
        if not given and _NAME.fullmatch(family) and (family.istitle() or family.islower()):
            issues.setdefault("著者の省略", f"「{family}」は姓だけの可能性があります。")
        elif _INITIALS.fullmatch(family) and _NAME.fullmatch(given) and not given.isupper():
            issues.setdefault("著者の姓名順", f"「{name}」の姓と名が逆の可能性があります。")
    if not found:
        issues["著者"] = "著者が未入力です。"
    return issues


def normalization_proposal(record):
    """Only propose changes for individual creator rows, never a flattened author string."""
    if not record.get("item_id") or not record.get("updated_at"):
        return {}
    proposal = {}
    journal = bibliography.clean_text(record.get("journal"))
    full = papers.normalize_journal_title(journal)
    if full and full != journal:
        proposal["publication_title"] = full
    authors = record.get("author_list")
    if not isinstance(authors, list) or not all(isinstance(author, dict) for author in authors):
        return proposal
    next_authors = []
    for author in authors:
        raw = bibliography.clean_text(author.get("literal"))
        if raw and not _ORGANIZATION.search(raw):
            # Do not guess how to split institutions, initials, surnames with
            # particles or names that already have separate family/given fields.
            parts = raw.split()
            if len(parts) == 2 and all(_NAME.fullmatch(p) and p.istitle() for p in parts):
                next_authors.append({"family": parts[1], "given": parts[0]})
                continue
        next_authors.append(author)
    if authors != next_authors:
        proposal["authors"] = next_authors
    return proposal


def apply_normalization(client, user_id, record):
    changes = normalization_proposal(record)
    if not changes:
        raise LibraryConflict("変更対象を再確認してください。")
    item = read_item(client, user_id, record["item_id"], expected_version=record["updated_at"])
    authors = changes.pop("authors", None)
    if authors:
        authors = bibliography.author_rows(authors)
    write_item(client, item, changes, authors=authors, source="書誌情報の正規化")


def _suspect_pages(pages):
    interval = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", pages)
    if interval:
        start, end = interval.groups()
        # A shorter endpoint can be legitimate shorthand, e.g. 123-9.
        return len(start) == len(end) and end < start
    if re.fullmatch(r"[ivxlcdm]+(?:\s*[-–—]\s*[ivxlcdm]+)?", pages, re.I):
        return False
    return not re.search(r"\d", pages) or pages.endswith(("-", "–", "—"))


def diagnose_paper(record):
    """Return one non-destructive review message per applicable category."""
    values = {field: bibliography.clean_text(record.get(field))
              for field in ("title", "journal", "publisher", "year", "doi")}
    issues = {}
    placeholders = [
        label for field, label in _LABELS.items()
        if _has_placeholder(record.get(field)) or (field == "authors" and _has_placeholder(record.get("author_list")))
    ]
    if placeholders:
        issues["欠損値"] = f"{'・'.join(placeholders)} に nan などの欠損値があります。"
    if not values["title"]:
        issues["タイトル"] = "タイトルが未入力です。"
    elif _has_site_suffix(values["title"], values["journal"], values["publisher"]):
        issues["タイトル末尾"] = "タイトル末尾にサイト名や雑誌名が残っている可能性があります。"
    issues.update(_author_issues(record))
    if not values["year"]:
        issues["出版年"] = "出版年が未入力です。"
    if values["doi"] and not papers.DOI_RE.fullmatch(papers.normalize_doi(record["doi"])):
        issues["DOI形式"] = f"DOI「{values['doi']}」の形式を確認してください。"

    kind = bibliography.clean_text(record.get("item_type"))
    article = kind == "journalArticle" or (not kind and bool(values["journal"]))
    if article and not values["journal"]:
        issues["雑誌名"] = "雑誌名が未入力です。"
    pages = papers.normalize_publication_pages(record.get("pages"))
    if not pages and (article or kind == "bookSection"):
        issues["ページ / 論文番号"] = "ページまたは論文番号が未入力です。"
    elif pages and _suspect_pages(pages):
        issues["ページ / 論文番号"] = f"ページまたは論文番号「{pages}」を確認してください。"
    if not values["publisher"] and (article or kind in {"book", "bookSection", "report"}):
        issues["出版社"] = "出版社名が未入力です。"
    return issues


_REVIEW_FIELDS = (*bibliography.FIELDS, "url", "author_list", "item_type", "id", "item_id", "user_id", "updated_at")
_FORMATS = {
    "Word": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "Word（APA）": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "RIS": ("ris", "application/x-research-info-systems"),
    "BibTeX": ("bib", "application/x-bibtex"),
}


def _review(records, key_prefix):
    # Keep notes, attachment paths and other unrelated data out of the download closure.
    if isinstance(records, dict):
        records = [records]
    rows = [{k: row[k] for k in _REVIEW_FIELDS if k in row} for row in records]
    if not rows:
        st.caption("対象の文献はありません。")
        return None
    owners = {bibliography.clean_text(row.get("user_id")) for row in rows}
    if len(owners - {""}) > 1:
        st.error("複数ユーザーの文献が混在しています。対象を確認してください。")
        return None

    # Streamlit retains keyed widgets across reruns, even for a different selection.
    signature = json.dumps([key_prefix, rows], ensure_ascii=False, sort_keys=True, default=str)
    key = "bibliography_" + hashlib.sha256(signature.encode()).hexdigest()
    flagged = []
    for number, row in enumerate(rows, 1):
        issues = diagnose_paper(row)
        if issues:
            flagged.append((number, row, issues))
    return rows, flagged, key


def _show_issues(flagged, key, open_paper=None):
    page_size = 5
    total = len(flagged)
    if total > page_size:
        start = st.selectbox(
            "確認する文献", range(0, total, page_size),
            format_func=lambda i: f"{i + 1}〜{min(i + page_size, total)}件目 / {total}件",
            key=key + "_page",
        )
        flagged = flagged[start:start + page_size]
    for number, row, issues in flagged:
        title = bibliography.clean_text(row.get("title")) or "無題"
        st.text(f"{number}. {title}", width="stretch")
        st.text("\n".join(f"・{reason}" for reason in issues.values()), width="stretch")
        record_id = bibliography.clean_text(row.get("id"))
        if open_paper is not None and record_id:
            if st.button("修正画面を開く", key=f"{key}_edit_{number}", icon=":material/edit:"):
                open_paper(record_id)


def render_quality_report(records, *, open_paper, key_prefix):
    """Review a single user's records. open_paper receives the paper ID, not item_id."""
    review = _review(records, f"{key_prefix}:report")
    if not review:
        return
    rows, flagged, key = review
    st.caption(f"書誌情報の診断：{len(rows)}件中、要確認 {len(flagged)}件")
    if not flagged:
        return
    counts = Counter(category for _, _, issues in flagged for category in issues)
    total = len(flagged)
    category = st.selectbox(
        "確認項目", ["すべて", *sorted(counts)],
        format_func=lambda label: f"{label}（{counts.get(label, total)}件）", key=key + "_filter",
    )
    if category != "すべて":
        flagged = [entry for entry in flagged if category in entry[2]]
    _show_issues(flagged, f"{key}_{category}", open_paper)


def _export_data(file_format, snapshot):
    """Runs on the Streamlit download worker, without session or UI access."""
    rows = []
    for record in snapshot:
        row = dict(record)
        for field in ("authors", "author_list"):
            if field in row:
                row[field] = _clean_authors(row[field])
        for field in _LABELS:
            if field in row and field != "authors" and (row[field] is None or _has_placeholder(row[field])):
                row[field] = ""
        if file_format in ("Word", "Word（APA）"):
            row["title"] = bibliography.clean_text(row.get("title"))
            row["authors"] = bibliography.clean_text(row.get("authors") or row.get("author_list"))
        rows.append(row)
    if file_format == "Word（APA）":
        from apa_document import ApaDocument
        items = [dict(papers.paper_to_csl_json(row), id=str(i)) for i, row in enumerate(rows)]
        return papers.export_to_word_bytes(rows, apa=ApaDocument(items, papers.get_csl_style_path("APA"))).getvalue()
    if file_format == "Word":
        return papers.export_to_word_bytes(rows).getvalue()
    if file_format == "RIS":
        return papers.export_to_ris_text(rows).encode("utf-8")
    return papers.export_to_bibtex_text(rows).encode("utf-8")


def render_checked_exports(records, *, key_prefix):
    """Use a distinct key_prefix per signed-in user and UI scope (list, selection, detail)."""
    review = _review(records, f"{key_prefix}:export")
    if not review:
        return
    rows, flagged, key = review
    st.caption(f"出力前チェック：{len(rows)}件中、要確認 {len(flagged)}件")
    file_format = st.selectbox("出力形式", list(_FORMATS), key=key + "_format")
    key = f"{key}_{file_format}"
    if flagged:
        _show_issues(flagged, key)
        if not st.checkbox("確認事項を了承してこのまま出力する", key=key + "_confirm"):
            return
    extension, mime = _FORMATS[file_format]
    st.download_button(
        f"{file_format} をダウンロード",
        data=partial(_export_data, file_format, deepcopy(rows)),
        file_name=f"references.{extension}", mime=mime,
        key=key + "_download", on_click="ignore", width="stretch",
    )
