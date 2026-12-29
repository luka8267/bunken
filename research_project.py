"""Portable, session-local research data. Never resolve file contents as storage paths."""

from hashlib import sha256
import re
from typing import Annotated, Literal
from urllib.parse import unquote

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from library_protection import TRASH_STATUS
from paper_utils import normalize_doi, normalize_publication_pages


MAX_BYTES = 5 * 1024 * 1024
MAX_PAPERS = 100
DEFAULT_FIELDS = ("研究手法", "基底関数", "測定値", "単位")
BIB_FIELDS = {"タイトル": "title", "著者": "authors", "掲載誌": "journal", "年": "year",
              "巻": "volume", "号": "issue", "ページ・論文番号": "pages", "DOI": "doi"}
PAGE_LABEL = "根拠ページ"
PaperKey = Annotated[str, StringConstraints(max_length=132, pattern=r"^(item|paper):[\w.-]+$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60,
                                        pattern=r"^[^\p{Cc}\uFFFE\uFFFF]+$")]
Text = Annotated[str, StringConstraints(max_length=20000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\uFFFE\uFFFF]*$")]
Page = Annotated[int, Field(ge=1, le=99999)]


def reference_doi(raw):
    """Only a single DOI or DOI URL, never a title extracted from prose."""
    if not isinstance(raw, str) or len(raw) > 1000:
        return ""
    raw = raw.strip()
    if not re.match(r"^(?:(?:https?://)?(?:dx\.)?doi\.org/|doi:\s*|10\.)", raw, re.I):
        return ""
    value = normalize_doi(raw).casefold()
    # Some older DOI suffixes end with balanced parentheses.
    original = unquote(re.split(r"[?#]", raw, maxsplit=1)[0]).rstrip(".,;]")
    if original.endswith(")"):
        closing = len(original) - len(original.rstrip(")"))
        value += ")" * min(closing, max(0, value.count("(") - value.count(")")))
    if len(value) > 300 or not re.fullmatch(r"10\.\d{4,9}/[a-z0-9._;()/:+~!$&'*=@,-]+", value):
        return ""
    if any(part in ("..", ".") for part in value.split("/")):
        return ""
    return value


def _valid_doi(value):
    if not (doi := reference_doi(value)):
        raise ValueError("invalid DOI")
    return doi


Doi = Annotated[str, AfterValidator(_valid_doi)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Measurement(Model):
    values: dict[Name, Annotated[str, StringConstraints(max_length=500, pattern=r"^[^\p{Cc}]*$")]] = Field(
        default_factory=dict, max_length=14
    )
    page: Page | None = None


class Note(Model):
    paper: PaperKey
    title: Text
    doi: Annotated[Text, Field(max_length=500)] = ""
    source: Name
    page: Page | None = None
    quote: Text = ""
    comment: Text = ""
    observation: Text = ""


class SearchRule(Model):
    phrase: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160, pattern=r"^[^\p{Cc}]*$")]
    tags: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=20)
    collection: Annotated[str, StringConstraints(max_length=128)] = ""
    year_from: Annotated[int, Field(ge=1, le=9999)] | None = None
    year_to: Annotated[int, Field(ge=1, le=9999)] | None = None
    include_pdf: bool = True

    @model_validator(mode="after")
    def valid_filters(self):
        if self.year_from and self.year_to and self.year_from > self.year_to:
            raise ValueError("invalid year range")
        if not (self.phrase or self.tags or self.collection or self.year_from or self.year_to):
            raise ValueError("empty search")
        return self


class Reference(Model):
    source: PaperKey
    doi: Doi


class Feed(Model):
    mode: Literal["キーワード", "著者名", "共通の引用先"]
    term: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\p{Cc}]+$")]
    days: Literal[7, 30, 90, 365] = 30
    seen: list[Doi] = Field(default_factory=list, max_length=2000)

    @model_validator(mode="after")
    def valid_term(self):
        if self.mode == "共通の引用先":
            self.term = _valid_doi(self.term)
        elif len(self.term) > 120:
            raise ValueError("invalid query length")
        return self


class Project(Model):
    format: Literal["bunken-research-v1"] = "bunken-research-v1"
    owner: str
    name: Name = "研究プロジェクト"
    selected: list[PaperKey] = Field(default_factory=list, max_length=MAX_PAPERS)
    fields: list[Name] = Field(default_factory=lambda: list(DEFAULT_FIELDS), max_length=14)
    measurements: dict[PaperKey, Measurement] = Field(default_factory=dict, max_length=1000)
    notes: list[Note] = Field(default_factory=list, max_length=500)
    searches: dict[Name, SearchRule] = Field(default_factory=dict, max_length=100)
    references: list[Reference] = Field(default_factory=list, max_length=2000)
    feeds: list[Feed] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def check_consistency(self):
        names = [n.casefold() for n in (*BIB_FIELDS, PAGE_LABEL, *self.fields)]
        if len(set(names)) != len(names) or len(set(self.selected)) != len(self.selected):
            raise ValueError("duplicate field or paper")
        if any(set(row.values).difference(self.fields) for row in self.measurements.values()):
            raise ValueError("unknown field")
        if len({(r.source, r.doi) for r in self.references}) != len(self.references):
            raise ValueError("duplicate references")
        if len({(f.mode, f.term, f.days) for f in self.feeds}) != len(self.feeds):
            raise ValueError("duplicate feeds")
        return self


def owner_key(user_id):
    return sha256(f"bunken-project:{user_id}".encode()).hexdigest()


def load_project(data, user_id):
    if not data or len(data) > MAX_BYTES:
        raise ValueError("ファイルは5 MB以内の研究ファイルを選んでください。")
    try:
        project = Project.model_validate_json(data)
        if "format" not in project.model_fields_set:
            raise ValueError
    except ValueError:
        raise ValueError("研究ファイルの形式または内容が正しくありません。") from None
    if project.owner != owner_key(user_id):
        raise ValueError("このアカウントの研究ファイルではありません。")
    return project


def paper_key(row):
    item = normalize_publication_pages(row.get("item_id"))
    return "item:" + item if item else "paper:" + str(row["id"])


def active_papers(records, user_id):
    # Only live, unambiguous rows can be followed. Never fall back to a similar DOI/title.
    papers = {}
    for row in records:
        if row.get("status") == TRASH_STATUS or str(row.get("user_id")) != str(user_id) or not user_id:
            continue
        key = paper_key(row)
        papers[key] = row if key not in papers else None
    return {k: row for k, row in papers.items() if row is not None}


def paper_labels(papers):
    return {
        k: f"{i}. {normalize_publication_pages(row.get('title')) or '無題'}"
           f" ({normalize_publication_pages(row.get('year')) or '-'})"
        for i, (k, row) in enumerate(papers.items(), 1)
    }
