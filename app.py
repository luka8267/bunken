import base64
from collections import Counter
import hashlib
import ipaddress
import io
import json
import logging
import os
import re
import socket
import uuid
import zipfile
import html
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
from supabase import Client

st.set_page_config(
    page_title="bunken",
    page_icon="📚",
    layout="wide",
    initial_sidebar_state="auto",
)

try:
    import fitz
except ImportError:
    fitz = None

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None
    ImageDraw = None

from auth_utils import (  # noqa: E402
    AUTH_SESSION_KEYS,
    MIN_PASSWORD_LENGTH,
    build_supabase_client,
    get_current_user_id,
    login_user,
    normalize_email,
    normalize_username,
    register_user,
    request_password_reset,
    set_authenticated_user,
    sign_out_user,
    store_auth_session,
    update_password,
    verify_password_reset_token,
)
import paper_utils as paper_utils_module  # noqa: E402

# Refresh an older cached module when Streamlit hot-reloads this release.
if any(not hasattr(paper_utils_module, name) for name in (
    "normalize_paper_metadata_edit", "normalize_publication_pages", "attach_author_lists",
    "CitedPaperError", "update_reading_status", "fetch_trashed_papers", "fill_publication_gaps",
    "author_rows_for_input", "drawing_comments", "find_registration_matches", "PartialPaperCreation",
    "document_check_rows", "spreadsheet_csv",
)):
    import importlib

    importlib.reload(paper_utils_module)

from bibliography_ui import render_bibliography_review  # noqa: E402
from library_add_ui import render_add_paper  # noqa: E402
from library_import import (  # noqa: E402
    clear_import_preview, doi_rows, import_state, keep_preview_edits, lookup_doi, lookup_rows, pdf_rows,
)
from library_collections import CollectionTree, load_memberships, scoped_papers, visible_counts  # noqa: E402
from library_protection import LibraryConflict, read_item
from import_batch import apply_rows, batch_key
from library_files import stage_files  # noqa: E402
from library_protection_ui import render_history, render_trash  # noqa: E402
from library_quality import (  # noqa: E402
    apply_normalization, normalization_proposal, render_checked_exports, render_quality_report,
)
from library_list import (  # noqa: E402
    card_page, clear_keyword, library_index, remember_list_view, render_search_keys,
    reset_list_filters, restore_list_view,
)
from library_search import clear_library_search, render_library_search  # noqa: E402
from research_draft import save_on_exit  # noqa: E402
from research_project import MAX_PAPERS  # noqa: E402
from research_ui import compare_selection, render_research  # noqa: E402
from word_addin_ui import show_word_setup  # noqa: E402
from word_sync import check_and_filter, choose_document, citation_order, paper_index  # noqa: E402

from paper_utils import (  # noqa: E402
    READING_STATUSES,
    SORT_OPTIONS,
    build_document_citation_export_rows,
    build_pdf_download_zip,
    create_collection,
    create_user_paper,
    create_pdf_signed_url,
    delete_collection,
    delete_paper,
    delete_pdf_annotation,
    delete_user_document,
    fetch_pdf_annotations,
    fetch_document_citations,
    fetch_paper_collection_ids,
    describe_duplicate_group,
    fetch_user_papers,
    fetch_user_collections,
    fetch_user_documents,
    fetch_duplicate_merge_backups,
    filter_document_citations,
    filter_papers,
    find_duplicate_paper_groups,
    get_document_citation_usage_map,
    get_next_display_order,
    list_available_csl_styles,
    get_tag_map_for_papers,
    make_bibtex_entry,
    make_ris_entry,
    make_word_citation,
    CSL_STYLE_OPTIONS,
    PDF_ANNOTATION_TYPES,
    merge_duplicate_paper,
    move_paper,
    normalize_doi,
    normalize_paper_metadata_edit,
    normalize_title_for_match,
    paper_has_document_citation_refs,
    parse_bibtex_entries,
    parse_ris_entries,
    replace_tags_for_paper,
    restore_keeper_from_merge_backup,
    save_pdf_drawing_annotation,
    save_tags_for_paper,
    save_tags_for_item,
    set_paper_collections,
    sort_papers_dataframe,
    update_collection,
    update_pdf_annotation,
    update_paper_details,
    upload_pdf_to_storage,
)

PDF_DRAWING_COMPONENT_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "pdf_drawing_component",
)
pdf_drawing_canvas = components.declare_component(
    "pdf_drawing_canvas",
    path=PDF_DRAWING_COMPONENT_DIR,
)


SUPPORTING_FILE_TYPES = [
    "pdf",
    "zip",
    "docx",
    "xlsx",
    "xls",
    "csv",
    "txt",
    "png",
    "jpg",
    "jpeg",
]
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
MAX_METADATA_REDIRECTS = 3
METADATA_FETCH_BYTES = 300000
READING_NOTE_MARKER = "--- 読書メモ ---"
CITATION_NOTE_MARKER = "--- 引用予定メモ ---"
IMPORT_REQUIRED_FIELDS = (
    ("title", "タイトル"),
    ("authors", "著者"),
    ("year", "年"),
    ("doi", "DOI"),
)

CHROME_EXTENSION_FILES = (
    "manifest.json",
    "popup.html",
    "popup.css",
    "extractor.js",
    "popup.js",
    "README.md",
)
CHROME_EXTENSION_RAW_BASE = (
    "https://raw.githubusercontent.com/luka8267/word_addin/main/chrome_extension"
)
CHROME_EXTENSION_GITHUB_URL = (
    "https://github.com/luka8267/word_addin/tree/main/chrome_extension"
)

supabase: Client = build_supabase_client(SUPABASE_URL, SUPABASE_KEY)
logger = logging.getLogger(__name__)


def apply_app_shell_styles():
    st.markdown(
        """
        <style>
        /* Streamlit sets color-scheme on .stApp, which can differ from the OS.
           On older browsers keep native widget surfaces and system text colors. */
        .stApp {
            --bunken-surface: Canvas;
            --bunken-panel: Canvas;
            --bunken-border: #8793a1;
            --bunken-text: CanvasText;
            --bunken-muted: CanvasText;
            --bunken-accent: CanvasText;
            --bunken-accent-soft: Canvas;
            --bunken-warning: #85500c;
            --bunken-warning-soft: #fff6db;
            --bunken-danger: #b42318;
            --bunken-danger-soft: #fee7e7;
            --bunken-primary: #0f766e;
        }
        @supports (color: light-dark(white, black)) {
            .stApp {
                --bunken-surface: light-dark(#ffffff, #191e27);
                --bunken-panel: light-dark(#fbfcfe, #232a35);
                --bunken-border: light-dark(#d9dee7, #454e5e);
                --bunken-text: light-dark(#17202a, #f2f5f8);
                --bunken-muted: light-dark(#5b6675, #bdc8d6);
                --bunken-accent: light-dark(#0f766e, #79e0d1);
                --bunken-accent-soft: light-dark(#e6f4f1, #163c3c);
                --bunken-warning: light-dark(#85500c, #ffdb86);
                --bunken-warning-soft: light-dark(#fff6db, #413218);
                --bunken-danger: light-dark(#b42318, #ffb3ad);
                --bunken-danger-soft: light-dark(#fee7e7, #492326);
                background: light-dark(#f7f8fa, #0e1117);
                color: var(--bunken-text);
            }
            section[data-testid="stSidebar"] {
                background: var(--bunken-surface);
                color: var(--bunken-text);
            }
        }
        .stMain .block-container {
            max-width: 1480px;
            padding: 4rem 1.6rem 2rem;
            padding-bottom: 2rem;
        }
        section[data-testid="stSidebar"] {
            border-right: 1px solid var(--bunken-border);
        }
        section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] {
            opacity: 1;
        }
        section[data-testid="stSidebar"] a[href^="mailto:"] {
            color: var(--bunken-accent);
            overflow-wrap: anywhere;
        }
        .stApp h1, .stApp h2, .stApp h3 {
            letter-spacing: 0;
            overflow-wrap: anywhere;
        }
        .stApp h1 {
            font-size: 1.55rem;
            color: var(--bunken-accent);
            margin: 0;
        }
        .stApp h2 {
            font-size: 1.25rem;
            margin-top: 0.25rem;
        }
        .stApp h3 {
            font-size: 1.1rem;
            padding-block: 0.4rem;
            line-height: 1.4;
        }
        .st-key-library_filters, .st-key-library_toolbar, .st-key-research_actions,
        .st-key-add_actions, .st-key-add_identifiers {
            row-gap: 0.5rem;
        }
        .stApp .st-key-library_query {
            flex-wrap: nowrap;
            align-items: center;
            gap: .25rem;
        }
        .st-key-library_query:has(input:placeholder-shown) .st-key-list_clear_keyword {
            display: none;
        }
        .stApp :is(.st-key-library_hints, .st-key-library_heading) [data-testid="stCaptionContainer"] p {
            color: var(--bunken-muted);
            opacity: 1;
        }
        .stApp :is(.st-key-library_hints, .st-key-library_heading) [data-testid="stCaptionContainer"] {
            opacity: 1;
        }
        .st-key-pane_navigation > :has(.bunken-jump),
        .st-key-pane_detail_heading > :has(.bunken-jump) {
            display: none;
        }
        .stApp .st-key-library_hints {
            margin-block: -.45rem;
            row-gap: 0;
        }
        .st-key-list_active_filters [data-testid="stText"] {
            overflow-wrap: anywhere;
        }
        .st-key-pane_navigation, .st-key-card_navigation {
            justify-content: center;
        }
        .stApp .bunken-jump {
            display: none;
        }
        .st-key-add_actions [data-testid="stText"] {
            overflow-wrap: anywhere;
        }
        .st-key-word_citation_header {
            row-gap: 0.25rem;
            justify-content: space-between;
        }
        /* Dialogs render outside .stApp and cannot inherit its theme variables. */
        [data-testid="stDialog"]:has(.st-key-download_word_manifest) {
            --bunken-border: #8793a1;
            --bunken-surface: transparent;
            --bunken-accent-soft: #0f766e;
            --bunken-accent: #ffffff;
        }
        .st-key-download_word_manifest div[data-testid="stDownloadButton"] > button {
            --bunken-primary: #0f766e;
            min-height: 2.75rem;
        }
        .st-key-download_word_manifest div[data-testid="stDownloadButton"] > button:hover {
            --bunken-primary: #115e59;
        }
        [data-testid="stDialog"]:has(.st-key-download_word_manifest) :is(li code, p code) {
            color: inherit;
            font-size: 0.9em;
            overflow-wrap: anywhere;
        }
        [data-testid="stDialog"]:has(.st-key-download_word_manifest) .stTabs [data-baseweb="tab"] {
            min-height: 2.75rem;
        }
        .research-source {
            padding: 0.5rem 0;
            border-top: 2px solid var(--bunken-accent);
            overflow-wrap: anywhere;
        }
        .research-source strong {
            display: block;
            height: 4.5em;
            overflow-y: auto;
            line-height: 1.5;
        }
        .research-source > div {
            color: var(--bunken-muted);
            font-size: 0.875rem;
            white-space: nowrap;
            text-overflow: ellipsis;
            overflow: hidden;
        }
        .st-key-list_pane_section [data-baseweb="tab"] {
            padding-inline: 0.25rem;
        }
        .st-key-list_pane_section [data-baseweb="tab-list"] {
            gap: 0.12rem;
        }
        .st-key-list_pane_section [data-baseweb="tab"] p {
            font-size: 0.82rem;
        }
        .stApp .st-key-library_toolbar button[kind="segmented_controlActive"],
        .stApp .st-key-library_toolbar button[aria-pressed="true"] {
            color: var(--bunken-accent);
            border-color: var(--bunken-accent);
            background: var(--bunken-accent-soft);
        }
        [class*="st-key-libcard_"] {
            position: relative;
        }
        [class*="st-key-libcard_"] [data-testid="stElementContainer"]:has(button) {
            position: absolute;
            inset: 0;
            z-index: 1;
            height: 100%;
            width: 100%;
        }
        [class*="st-key-libcard_"] [data-testid="stButton"],
        [class*="st-key-libcard_"] [data-testid="stButton"] > button {
            width: 100%;
            height: 100%;
        }
        .stApp [class*="st-key-libcard_"] [data-testid="stButton"] > button {
            background: transparent;
            border-color: transparent;
        }
        [class*="st-key-libcard_"] button p {
            position: absolute;
            width: 1px;
            height: 1px;
            clip-path: inset(50%);
            overflow: hidden;
        }
        .stApp [class*="st-key-libcard_"] [data-testid="stButton"] > button:is(:hover, :focus-visible) {
            border-color: var(--bunken-accent);
            outline: 2px solid var(--bunken-accent);
            outline-offset: -2px;
        }
        .stApp [class*="st-key-list_pane_bulk_select_"] [data-testid="stButton"] > button {
            min-height: 1.7rem;
            padding: 0.18rem 0.5rem;
        }
        div[data-testid="stVerticalBlockBorderWrapper"] {
            border-color: var(--bunken-border);
            border-radius: 8px;
            background: var(--bunken-surface);
        }
        div[data-testid="stButton"] > button,
        div[data-testid="stDownloadButton"] > button,
        div[data-testid="stLinkButton"] > a {
            border-radius: 7px;
            border-color: var(--bunken-border);
            min-height: 2.15rem;
            font-weight: 600;
        }
        div[data-testid="stButton"] > button[kind="primary"],
        div[data-testid="stDownloadButton"] > button[kind="primary"] {
            background: var(--bunken-primary);
            border-color: var(--bunken-primary);
            color: #ffffff;
        }
        .stTabs [data-baseweb="tab-list"] {
            gap: 0.35rem;
            border-bottom: 1px solid var(--bunken-border);
        }
        .stTabs [data-baseweb="tab"] {
            border: 1px solid var(--bunken-border);
            border-bottom: none;
            border-radius: 7px 7px 0 0;
            background: var(--bunken-surface);
            color: var(--bunken-text);
            padding: 0.35rem 0.75rem;
            height: 2.2rem;
            font-size: 0.86rem;
        }
        .stTabs [aria-selected="true"] {
            background: var(--bunken-accent-soft);
            color: var(--bunken-accent);
            border-color: #a7dcd3;
        }
        div[data-testid="stDataFrame"],
        div[data-testid="stDataEditor"] {
            border: 1px solid var(--bunken-border);
            border-radius: 8px;
            overflow: hidden;
        }
        .bunken-panel-title {
            font-size: 1.05rem;
            font-weight: 700;
            color: var(--bunken-text);
            margin: 0 0 0.15rem 0;
        }
        .bunken-subtle {
            color: var(--bunken-muted);
            font-size: 0.82rem;
            line-height: 1.45;
        }
        .bunken-list-card {
            border: 1px solid var(--bunken-border);
            background: var(--bunken-surface);
            border-radius: 8px;
            padding: 0.65rem 0.75rem;
            overflow-wrap: anywhere;
        }
        .bunken-list-card-selected {
            border-color: #80c9bd;
            background: var(--bunken-accent-soft);
        }
        .bunken-paper-title {
            font-weight: 750;
            color: var(--bunken-text);
            font-size: 0.9rem;
            line-height: 1.25;
            margin-bottom: 0.2rem;
        }
        .bunken-pill {
            display: inline-block;
            border: 1px solid var(--bunken-border);
            border-radius: 999px;
            padding: 0.12rem 0.48rem;
            margin: 0.15rem 0.15rem 0 0;
            font-size: 0.72rem;
            font-weight: 650;
            color: var(--bunken-muted);
            background: var(--bunken-panel);
        }
        .bunken-pill-accent {
            color: var(--bunken-accent);
            background: var(--bunken-accent-soft);
            border-color: #a7dcd3;
        }
        .bunken-pill-warning {
            color: var(--bunken-warning);
            background: var(--bunken-warning-soft);
            border-color: #f3d37a;
        }
        .bunken-pill-danger {
            color: var(--bunken-danger);
            background: var(--bunken-danger-soft);
            border-color: #f5b8b8;
        }
        .bunken-kpi {
            border: 1px solid var(--bunken-border);
            background: var(--bunken-surface);
            border-radius: 8px;
            padding: 0.65rem 0.75rem;
        }
        .bunken-kpi-label {
            color: var(--bunken-muted);
            font-size: 0.76rem;
        }
        .bunken-kpi-value {
            color: var(--bunken-text);
            font-size: 1.15rem;
            font-weight: 750;
        }
        .bunken-multiline-text {
            white-space: pre-wrap;
            word-break: break-word;
            margin: 0.2rem 0 0.65rem 0;
            line-height: 1.5;
        }
        .stApp .st-key-draft_flush, .stApp .st-key-mobile_switch {
            display: none;
        }
        .st-key-draft_bar, .st-key-library_heading {
            row-gap: 0.25rem;
        }
        .st-key-draft_bar [data-testid="stText"] {
            overflow-wrap: anywhere;
        }
        @media (max-width: 900px) {
            .stMain .block-container {
                padding-left: 0.75rem;
                padding-right: 0.75rem;
            }
            .stApp :is([data-testid="stTextInputRootElement"],
                       [data-testid="stNumberInputContainer"],
                       [data-testid="stTextAreaRootElement"],
                       [data-baseweb="select"] > div:first-child):not(:focus-within) {
                border-color: light-dark(#828d9b, #737f90);
            }
            [data-testid="stColumn"]:has(.st-key-list_pane_all_library) {
                display: none;
            }
            .stApp .st-key-pane_records,
            .stApp [data-testid="stLayoutWrapper"]:has(> .st-key-pane_records) {
                max-height: 42svh;
            }
            .st-key-pane_navigation > :has(.bunken-jump),
            .st-key-pane_detail_heading > :has(.bunken-jump) {
                display: flex;
            }
            .stApp .bunken-jump {
                display: inline-flex;
                align-items: center;
                min-height: 2.75rem;
                color: var(--bunken-accent);
                font-size: .9rem;
            }
            .stApp [id^="bunken-jump-"] {
                scroll-margin-top: 5rem;
            }
            .stApp .st-key-library_filters > :has(> .st-key-library_query) {
                flex: 1 0 100%;
                min-width: 0;
            }
            .stApp .st-key-pane_detail_heading {
                gap: .35rem;
                justify-content: space-between;
            }
            .stApp .st-key-library_toolbar > .st-key-list_sort {
                flex: 1 1 8rem;
                min-width: 7rem;
            }
            .st-key-library_query input {
                min-height: 2.75rem;
            }
            .st-key-library_hints .st-key-library_keys {
                display: none;
            }
            .stApp .st-key-card_navigation {
                flex-wrap: nowrap;
                gap: .35rem;
            }
            .st-key-card_navigation button {
                white-space: nowrap;
            }
            .stApp .st-key-mobile_switch {
                display: flex;
                flex-wrap: nowrap;
                align-items: center;
                gap: 0.6rem;
            }
            .stApp:has([data-testid="stSidebar"][aria-expanded="true"]) .st-key-mobile_switch {
                display: none;
            }
            .st-key-mobile_switch .bunken-panel-title {
                font-size: 1.15rem;
                color: var(--bunken-accent);
            }
            .st-key-library_heading > :has([data-testid="stCaptionContainer"]) {
                order: 3;
                flex-basis: 100%;
            }
            .st-key-library_heading .st-key-refresh_list {
                margin-inline-start: auto;
            }
            .st-key-library_toolbar, .st-key-library_filters, .st-key-research_actions,
            .st-key-word_citation_header, .st-key-pane_navigation {
                gap: 0.4rem;
            }
            .stApp [data-testid="stButton"] > button,
            .stApp [data-testid="stLinkButton"] > a,
            .stApp [data-testid="stPopoverButton"],
            .stApp [data-testid="stDownloadButton"] > button,
            .stApp [class*="st-key-list_pane_bulk_select_"] [data-testid="stButton"] > button,
            .stApp [data-baseweb="tab"], .stApp summary {
                min-height: 2.75rem;
            }
            .stApp :is(input, textarea, [data-baseweb="select"] input) {
                font-size: 1rem;
            }
            .stApp .st-key-draft_bar {
                align-items: flex-start;
            }
            .stApp .st-key-list_pane_section [data-baseweb="tab"] {
                flex: 1 0 auto;
            }
            .st-key-list_pane_section [data-baseweb="tab-list"] {
                gap: 0;
            }
            [class*="st-key-study_"].stTabs [data-baseweb="tab-list"] {
                gap: 0.1rem;
            }
            [class*="st-key-study_"].stTabs [data-baseweb="tab"] {
                min-height: 2.6rem;
                padding-inline: 0.2rem;
                flex: 1 0 auto;
            }
            [class*="st-key-study_"].stTabs [data-baseweb="tab"] p {
                font-size: 0.8rem;
            }
            .research-source strong {
                height: auto;
            }
            .research-source > div {
                white-space: normal;
            }
        }
        @media (max-width: 640px) {
            .stMain .block-container {
                padding-top: 4.1rem;
                padding-bottom: calc(3.5rem + env(safe-area-inset-bottom));
            }
            .stMain .block-container > [data-testid="stVerticalBlock"] {
                gap: 0.7rem;
            }
            .stApp .st-key-draft_bar {
                display: grid;
                grid-template-columns: minmax(0, 1fr);
                gap: 0.25rem;
            }
            .stApp .st-key-list_no_missing_doi {
                display: none;
            }
            .stApp .st-key-library_toolbar button[kind^="segmented_control"],
            .stApp .st-key-library_toolbar button[aria-pressed] {
                min-height: 2.75rem;
            }
            .st-key-library_toolbar button p {
                font-size: 0.85rem;
            }
            .st-key-library_toolbar [data-testid="stPopoverButton"] {
                padding-inline: 0.45rem;
            }
            .st-key-library_toolbar [data-testid="stPopoverButton"] [data-testid="stIconMaterial"] {
                font-size: 1.1rem;
            }
            .st-key-list_pane_section [data-baseweb="tab-list"] {
                overflow-x: auto;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_section_header(title, subtitle=None):
    st.markdown(
        f"<div class='bunken-panel-title'>{html.escape(str(title))}</div>",
        unsafe_allow_html=True,
    )
    if subtitle:
        st.markdown(
            f"<div class='bunken-subtle'>{html.escape(str(subtitle))}</div>",
            unsafe_allow_html=True,
        )


def render_kpi(label, value):
    safe_label = html.escape(str(label))
    safe_value = html.escape(str(value))
    st.markdown(
        f"""
        <div class="bunken-kpi">
          <div class="bunken-kpi-label">{safe_label}</div>
          <div class="bunken-kpi-value">{safe_value}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def make_status_pill(label, kind="normal"):
    safe_label = html.escape(str(label or "").strip())
    class_name = {
        "accent": "bunken-pill bunken-pill-accent",
        "warning": "bunken-pill bunken-pill-warning",
        "danger": "bunken-pill bunken-pill-danger",
    }.get(kind, "bunken-pill")
    return f"<span class='{class_name}'>{safe_label}</span>"


def render_compact_paper_card(record, is_selected, marker_html):
    title = html.escape(str(record.get("title") or "無題"))
    authors = html.escape(str(record.get("authors") or "著者不明"))
    journal = html.escape(str(record.get("journal") or "雑誌未設定"))
    year = html.escape(str(record.get("year") or "-"))
    status = html.escape(str(record.get("status") or "未設定"))
    selected_class = " bunken-list-card-selected" if is_selected else ""
    st.markdown(
        f"""
        <div class="bunken-list-card{selected_class}">
          <div class="bunken-paper-title">{title}</div>
          <div class="bunken-subtle">{authors} / {journal} / {year}</div>
          <div>{make_status_pill(status, "warning" if status in ("未読", "引用予定") else "normal")}{marker_html}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_csl_style_selector(key, label="引用スタイル", default_style=None):
    style_labels = list(CSL_STYLE_OPTIONS.keys()) + ["CSL IDを指定", "CSLスタイルを検索"]
    normalized_default = (default_style or "").strip()
    default_label = next(
        (
            option_label
            for option_label, option_value in CSL_STYLE_OPTIONS.items()
            if option_value == normalized_default
        ),
        "CSL IDを指定" if normalized_default else style_labels[0],
    )
    selected_label = st.selectbox(
        label,
        style_labels,
        index=style_labels.index(default_label),
        key=f"{key}_label",
    )
    if selected_label == "CSLスタイルを検索":
        search_query = st.text_input(
            "CSLスタイル検索",
            value=st.session_state.get(f"{key}_search", ""),
            placeholder="例: nature, american-chemical-society, angewandte",
            key=f"{key}_search",
        )
        style_options = list_available_csl_styles(search_query)
        if not style_options:
            st.caption("一致するCSLスタイルが見つかりません。CSL IDを直接指定してください。")
            return "CSL IDを指定", normalized_default or "apa"
        selected_style = st.selectbox(
            "候補",
            style_options,
            key=f"{key}_search_result",
        )
        return selected_style, selected_style
    if selected_label == "CSL IDを指定":
        custom_style = st.text_input(
            "CSLスタイルID",
            value=st.session_state.get(f"{key}_custom", normalized_default or "apa"),
            help="例: apa, nature, vancouver, american-chemical-society, ieee",
            key=f"{key}_custom",
        )
        return custom_style.strip() or "apa", custom_style.strip() or "apa"
    return selected_label, CSL_STYLE_OPTIONS[selected_label]



def update_document_citation_compat(
    supabase_client,
    user_id,
    citation_id,
    rendered_text=None,
    context_text=None,
    sort_order=None,
):
    helper = getattr(paper_utils_module, "update_document_citation", None)
    if helper:
        return helper(
            supabase_client,
            user_id,
            citation_id,
            rendered_text=rendered_text,
            context_text=context_text,
            sort_order=sort_order,
        )
    fields = {}
    if rendered_text is not None:
        fields["rendered_text"] = rendered_text
    if context_text is not None:
        fields["context_text"] = context_text
    if sort_order is not None:
        fields["sort_order"] = int(sort_order)
    if not fields:
        return None
    return supabase_client.table("document_citations").update(fields).eq("id", citation_id).execute()


def delete_document_citation_compat(supabase_client, citation_id):
    helper = getattr(paper_utils_module, "delete_document_citation", None)
    if helper:
        return helper(supabase_client, citation_id)
    return supabase_client.table("document_citations").delete().eq("id", citation_id).execute()


def update_user_document_style_compat(
    supabase_client,
    user_id,
    document_id,
    citation_style,
    locale=None,
):
    helper = getattr(paper_utils_module, "update_user_document_style", None)
    if helper:
        return helper(
            supabase_client,
            user_id,
            document_id,
            citation_style,
            locale=locale,
        )
    normalized_style = str(citation_style or "").strip() or "vancouver"
    fields = {"citation_style": normalized_style}
    if locale is not None:
        fields["locale"] = str(locale or "").strip() or None
    return (
        supabase_client.table("documents")
        .update(fields)
        .eq("id", document_id)
        .eq("user_id", user_id)
        .execute()
    )


def restore_duplicate_from_merge_backup_compat(supabase_client, user_id, backup):
    helper = getattr(paper_utils_module, "restore_duplicate_from_merge_backup", None)
    if helper:
        return helper(supabase_client, user_id, backup)
    snapshot = backup.get("duplicate_snapshot") or {}
    if not snapshot:
        raise ValueError("復元できる統合元スナップショットがありません。")
    created = create_user_paper(
        supabase_client,
        user_id,
        snapshot.get("title") or "",
        snapshot.get("authors") or "",
        snapshot.get("journal") or "",
        snapshot.get("year") or 0,
        normalize_doi(snapshot.get("doi")) or None,
        snapshot.get("url") or None,
        snapshot.get("pdf_path") or None,
        snapshot.get("supporting_path") or None,
        snapshot.get("status") or "未読",
        snapshot.get("notes") or "",
        get_next_display_order(supabase_client, user_id),
        snapshot.get("volume") or "",
        snapshot.get("issue") or "",
        snapshot.get("pages") or "",
        snapshot.get("publisher") or "",
        snapshot.get("item_type") or "journalArticle",
    )
    return {
        "restored_table": "items" if created.get("item_id") else "papers",
        "restored_id": created["id"],
    }


def promote_url_fragment_to_query_params():
    components.html(
        """
        <script>
        const hash = window.parent.location.hash;
        if (hash && hash.includes("access_token")) {
            const params = new URLSearchParams(hash.substring(1));
            const url = new URL(window.parent.location.href);
            params.forEach((value, key) => url.searchParams.set(key, value));
            url.hash = "";
            window.parent.location.replace(url.toString());
        }
        </script>
        """,
        height=0,
    )


def get_query_param(name):
    value = st.query_params.get(name)
    if isinstance(value, list):
        return value[0] if value else None
    return value


def get_password_reset_redirect_url():
    return st.secrets.get("PASSWORD_RESET_REDIRECT_URL")


def show_password_reset_request_form():
    st.title("パスワード再設定")
    st.write("登録済みのメールアドレスに、パスワード再設定リンクを送信します。")

    with st.form("password_reset_request_form"):
        email = st.text_input("メールアドレス")
        submitted = st.form_submit_button("再設定メールを送信")

    if submitted:
        normalized_email = normalize_email(email)
        if not normalized_email:
            st.error("メールアドレスを入力してください。")
            return

        try:
            request_password_reset(
                supabase,
                normalized_email,
                redirect_to=get_password_reset_redirect_url(),
            )
            st.success("再設定メールを送信しました。メール内のリンクから新しいパスワードを設定してください。")
        except Exception:
            logger.exception("Failed to request password reset")
            st.error("再設定メールを送信できませんでした。メールアドレスを確認して、もう一度お試しください。")


def show_password_update_form():
    st.title("新しいパスワード")

    token_hash = get_query_param("token_hash")
    reset_type = get_query_param("type")
    access_token = get_query_param("access_token")
    refresh_token = get_query_param("refresh_token")

    if token_hash and reset_type == "recovery" and not st.session_state.get("password_reset_verified"):
        try:
            response = verify_password_reset_token(supabase, token_hash)
            if getattr(response, "session", None):
                store_auth_session(response.session)
            st.session_state["password_reset_verified"] = True
        except Exception:
            logger.exception("Failed to verify password reset token")
            st.error("再設定リンクを確認できませんでした。もう一度パスワード再設定を行ってください。")
            return

    if access_token and refresh_token and not st.session_state.get("password_reset_verified"):
        try:
            response = supabase.auth.set_session(access_token, refresh_token)
            if getattr(response, "session", None):
                store_auth_session(response.session)
            st.session_state["password_reset_verified"] = True
        except Exception:
            logger.exception("Failed to restore password reset session")
            st.error("再設定リンクの有効期限が切れています。もう一度パスワード再設定を行ってください。")
            return

    with st.form("password_update_form"):
        password = st.text_input("新しいパスワード", type="password")
        password_confirm = st.text_input("新しいパスワード（確認）", type="password")
        submitted = st.form_submit_button("パスワードを更新")

    if submitted:
        if not password or len(password) < MIN_PASSWORD_LENGTH:
            st.error(f"パスワードは{MIN_PASSWORD_LENGTH}文字以上で入力してください。")
            return
        if password != password_confirm:
            st.error("確認用パスワードが一致しません。")
            return

        try:
            update_password(supabase, password)
            st.session_state.pop("password_reset_verified", None)
            st.query_params.clear()
            sign_out_user(supabase)
            st.success("パスワードを更新しました。新しいパスワードでログインしてください。")
        except Exception:
            logger.exception("Failed to update password")
            st.error("パスワードを更新できませんでした。時間をおいてもう一度お試しください。")


class MetadataParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.in_title = False
        self.title_parts = []

    def handle_starttag(self, tag, attrs):
        attrs_dict = {key.lower(): value for key, value in attrs if value is not None}
        if tag.lower() == "title":
            self.in_title = True
        if tag.lower() != "meta":
            return

        key = (
            attrs_dict.get("name")
            or attrs_dict.get("property")
            or attrs_dict.get("itemprop")
        )
        content = attrs_dict.get("content")
        if key and content:
            self.meta.setdefault(key.lower(), []).append(content.strip())

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data.strip())

    @property
    def page_title(self):
        return " ".join(part for part in self.title_parts if part).strip()


def normalize_url(url):
    if not isinstance(url, str):
        return ""

    normalized_url = url.strip()
    if normalized_url and not re.match(r"^https?://", normalized_url, re.IGNORECASE):
        normalized_url = f"https://{normalized_url}"
    return normalized_url


def get_paper_tag_list(tag_map, paper):
    tags = tag_map.get(str(paper.get("id")), [])
    item_id = clean_optional_id(paper.get("item_id"))
    if item_id:
        tags = tags + tag_map.get(str(item_id), [])
    return list(dict.fromkeys(tags))


def get_paper_usage_entries(citation_usage_map, paper):
    if not citation_usage_map:
        return []
    entries = []
    seen = set()
    for reference_id in (paper.get("id"), clean_optional_id(paper.get("item_id"))):
        if reference_id is None:
            continue
        for entry in citation_usage_map.get(str(reference_id), []):
            key = (
                entry.get("document_title"),
                entry.get("citation_text"),
                entry.get("context_text"),
                entry.get("reference_number"),
                entry.get("locator"),
            )
            if key in seen:
                continue
            seen.add(key)
            entries.append(entry)
    return entries


def get_citation_usage_map_for_display(user_id, papers):
    try:
        refs = tuple(str(ref) for row in papers for ref in paper_utils_module.get_paper_reference_ids(row))
        return get_citation_usage_map_for_refs_cached(user_id, refs)
    except Exception:
        logger.exception("Failed to fetch document citation usage")
        st.warning("Word引用情報の取得に失敗しました。文献一覧は表示します。")
        return {}


@st.cache_data(ttl=45, scope="session", show_spinner=False)
def fetch_library_snapshot(user_id):
    return fetch_user_papers(supabase, user_id).data or [], uuid.uuid4().hex


def fetch_list_records_cached(user_id):
    return fetch_library_snapshot(user_id)[0]


@st.cache_data(ttl=60, scope="session", show_spinner=False)
def fetch_collections_cached(user_id):
    return fetch_user_collections(supabase, user_id).data or []


@st.cache_data(ttl=45, scope="session", show_spinner=False)
def fetch_memberships_cached(user_id, collection_ids):
    return load_memberships(supabase, collection_ids)


# Hash each complete sequence of database IDs in one pass. Streamlit's
# recursive tuple hashing otherwise dominates navigation in large libraries.
@st.cache_data(ttl=45, scope="session", show_spinner=False, hash_funcs={tuple: json.dumps})
def fetch_tag_map_cached(user_id, references):
    return get_tag_map_for_papers(supabase, [{"id": key, "item_id": item} for key, item in references])


@st.cache_data(ttl=300, scope="session", max_entries=300, show_spinner=False)
def attachment_link(user_id, path):
    if not has_attachment_path(path):
        return None
    try:
        return create_pdf_signed_url(supabase, path, 3600)
    except Exception as error:
        # The storage exception may include a signed URL.
        logger.warning("Attachment link unavailable: %s", type(error).__name__)
        return None


def show_attachment_state(paper, signed_url, supporting_url):
    labels = [
        label if link else label + "（リンク取得失敗）"
        for label, field, link in (("PDF", "pdf_path", signed_url), ("資料", "supporting_path", supporting_url))
        if has_attachment_path(paper.get(field))
    ]
    if labels:
        st.caption("添付: " + " / ".join(labels))


@st.cache_data(ttl=45, scope="session", show_spinner=False, hash_funcs={tuple: json.dumps})
def get_citation_usage_map_for_refs_cached(user_id, reference_ids):
    return get_document_citation_usage_map(
        supabase, user_id, [{"id": reference_id} for reference_id in reference_ids],
    )


def clear_library_caches(*, keep_pages=False):
    clear_library_search(keep_pages=keep_pages)
    for key in ("missing_doi_candidates", "doi_metadata_candidates"):
        st.session_state.pop(key, None)
    fetch_library_snapshot.clear()
    library_index.clear()
    fetch_collections_cached.clear()
    fetch_memberships_cached.clear()
    fetch_tag_map_cached.clear()
    attachment_link.clear()
    get_citation_usage_map_for_refs_cached.clear()
    render_pdf_page_png.clear()
    fetch_preview_pdf.clear()


@st.cache_data(ttl=300, show_spinner=False)
def build_chrome_extension_zip(package_version="0.3.1"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_name in CHROME_EXTENSION_FILES:
            response = requests.get(
                f"{CHROME_EXTENSION_RAW_BASE}/{file_name}?v={package_version}-{uuid.uuid4().hex}",
                timeout=15,
            )
            response.raise_for_status()
            archive.writestr(f"bunken-web-importer/{file_name}", response.content)
    return buffer.getvalue()


def get_chrome_extension_zip_version(extension_zip: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(extension_zip)) as archive:
        manifest = json.loads(
            archive.read("bunken-web-importer/manifest.json").decode("utf-8-sig")
        )
    return str(manifest.get("version") or "")


def render_chrome_extension_download_sidebar():
    with st.sidebar.expander("Chrome拡張", key="extension_package", on_change="rerun") as downloads:
        if not downloads.open:
            return
        st.caption("論文ページからbunkenへ直接保存する拡張機能です。")
        try:
            extension_zip = build_chrome_extension_zip()
            extension_version = get_chrome_extension_zip_version(extension_zip)
            if extension_version:
                st.caption(f"ダウンロード版: v{extension_version}")
            st.download_button(
                "拡張機能をダウンロード",
                data=extension_zip,
                file_name="bunken-web-importer.zip",
                mime="application/zip",
                use_container_width=True,
            )
        except Exception:
            logger.exception("Failed to build Chrome extension zip")
            st.warning("拡張機能zipを取得できませんでした。GitHubから取得してください。")
        st.link_button(
            "GitHubで開く",
            CHROME_EXTENSION_GITHUB_URL,
            use_container_width=True,
        )
        st.caption("ダウンロード後、展開して chrome://extensions の Load unpacked で読み込んでください。")


def set_list_filters(collection_label=None, tag_label=None, smart_filter=None):
    if collection_label is not None:
        st.session_state["list_collection_filter"] = collection_label
    if tag_label is not None:
        st.session_state["list_tag_filter"] = tag_label
    if smart_filter is not None:
        st.session_state["list_smart_filter"] = smart_filter


def change_view(key):
    st.session_state["active_menu"] = st.session_state[key]


def open_list_paper(record_id):
    st.session_state["list_selected_paper_id"] = str(record_id)


def jump_to_paper_page(paper_ids):
    open_list_paper(paper_ids[st.session_state["list_pane_page"]])


def change_pane_status(user_id, record, key):
    try:
        paper_utils_module.update_reading_status(supabase, user_id, record, st.session_state[key])
    except Exception:
        logger.exception("Failed to change reading status")
        st.session_state.pop(key, None)
        st.session_state["post_action_warning"] = "読書状態を更新できませんでした。文献をご確認ください。"
    clear_library_caches()


def select_library_detail(record_id, *, edit=False):
    remember_list_view(record_id)
    if st.session_state.get("active_menu") == "研究":
        st.session_state["return_to_research"] = "詳細"
    st.session_state.update({
        "active_menu": "詳細", "detail_selected_paper_id": str(record_id),
        "detail_keyword": "", "detail_status_filter": "", "detail_attachment_filter": "",
        "detail_collection_filter": "すべて", "detail_section": "編集" if edit else "概要",
        "requested_detail": str(record_id),
    })


def open_library_detail(record_id, *, edit=False):
    select_library_detail(record_id, edit=edit)
    st.rerun()


def open_library_pdf(record_id, page_number):
    remember_list_view(record_id)
    if st.session_state.get("active_menu") == "研究":
        st.session_state["return_to_research"] = "PDF読書"
    st.session_state.update({
        "active_menu": "PDF読書", "pdf_reading_selected_paper_id": str(record_id),
        "pdf_reading_status_filter": "すべて", f"pdf_reading_pdf_page_{record_id}": page_number,
        f"pdf_reading_pdf_embed_{record_id}": True, "requested_pdf": str(record_id),
    })
    st.rerun()


def toggle_bulk_selection(record_id):
    selected_ids = list(st.session_state.get("list_bulk_selection", []))
    if record_id in selected_ids:
        selected_ids.remove(record_id)
    else:
        selected_ids.append(record_id)
    st.session_state["list_bulk_selection"] = selected_ids


def stop_collection_load():
    st.error("コレクションを読み込めませんでした。対象文献を確認できないため操作を停止しました。")
    if st.button("再読み込み", key="retry_collection_load"):
        clear_library_caches()
        st.rerun()
    st.stop()


def run_bulk_action(records, operation, label):
    completed = 0
    try:
        for record in records:
            operation(record)
            completed += 1
    except Exception:
        logger.exception("Bulk action failed: %s", label)
        st.session_state["post_action_warning"] = (
            f"{label}を途中で停止しました。完了 {completed}/{len(records)}件。"
            "最後に処理した文献を確認してから再実行してください。"
        )
    else:
        st.session_state["post_action_success"] = f"{label}が完了しました（{completed}件）。"
    clear_library_caches()
    st.rerun()


def clean_optional_id(value):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    text = str(value).strip()
    return text or None


def clean_display_text(value):
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.casefold() in {"none", "null", "nan", "na", "n/a"}:
        return ""
    return text


def render_multiline_text(value):
    text = clean_display_text(value)
    if not text:
        return
    escaped = html.escape(text)
    st.markdown(
        f"<div class='bunken-multiline-text'>{escaped}</div>",
        unsafe_allow_html=True,
    )


def has_attachment_path(value):
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except TypeError:
        pass
    text = str(value).strip()
    if not text:
        return False
    return text.casefold() not in {"none", "null", "nan", "na", "n/a", "[]", "{}"}


def split_structured_notes(notes):
    text = clean_display_text(notes)
    reading = ""
    citation = ""
    base = text
    if READING_NOTE_MARKER in base:
        base, reading_part = base.split(READING_NOTE_MARKER, 1)
        if CITATION_NOTE_MARKER in reading_part:
            reading, citation = reading_part.split(CITATION_NOTE_MARKER, 1)
        else:
            reading = reading_part
    elif CITATION_NOTE_MARKER in base:
        base, citation = base.split(CITATION_NOTE_MARKER, 1)
    return {
        "base": base.strip(),
        "reading": reading.strip(),
        "citation": citation.strip(),
    }


def combine_structured_notes(base_note, reading_note="", citation_note=""):
    parts = []
    base_text = clean_display_text(base_note)
    reading_text = clean_display_text(reading_note)
    citation_text = clean_display_text(citation_note)
    if base_text:
        parts.append(base_text)
    if reading_text:
        parts.append(f"{READING_NOTE_MARKER}\n{reading_text}")
    if citation_text:
        parts.append(f"{CITATION_NOTE_MARKER}\n{citation_text}")
    return "\n\n".join(parts)


def get_citation_planned_note(paper):
    return split_structured_notes(paper.get("notes")).get("citation", "")


def build_annotation_citation_note(annotation):
    page = annotation.get("page_number") or "-"
    selected_text = (annotation.get("selected_text") or "").strip()
    note = (annotation.get("note") or "").strip()
    parts = [f"p.{page}"]
    if selected_text:
        parts.append(selected_text)
    if note:
        parts.append(f"メモ: {note}")
    return " / ".join(parts)


def append_annotation_to_citation_note(paper, user_id, annotation):
    annotation_note = build_annotation_citation_note(annotation)
    if not annotation_note.strip():
        raise ValueError("引用予定メモに追加できる注釈本文がありません。")

    row_dict = dict(paper)
    notes_parts = split_structured_notes(row_dict.get("notes"))
    current_citation_note = notes_parts["citation"]
    next_citation_note = current_citation_note
    if annotation_note not in current_citation_note:
        next_citation_note = "\n".join(
            part for part in [current_citation_note, f"- {annotation_note}"] if part.strip()
        )

    next_notes = combine_structured_notes(
        notes_parts["base"],
        notes_parts["reading"],
        next_citation_note,
    )
    next_status = row_dict.get("status") or "引用予定"
    if next_status in ("未読", "読書中", "読了", ""):
        next_status = "引用予定"

    update_paper_details(
        supabase, user_id, row_dict["id"], next_status, next_notes,
        item_id=clean_optional_id(row_dict.get("item_id")), expected_version=row_dict.get("updated_at"),
    )
    clear_library_caches()


def render_annotation_to_citation_button(paper, user_id, annotation, key_prefix):
    if annotation_is_in_citation_note(paper, annotation):
        st.button(
            "引用予定メモに追加済み",
            key=f"{key_prefix}_annotation_to_citation_done_{annotation['id']}",
            disabled=True,
            use_container_width=True,
        )
        return

    if st.button(
        "引用予定メモに追加",
        key=f"{key_prefix}_annotation_to_citation_{annotation['id']}",
        use_container_width=True,
    ):
        try:
            append_annotation_to_citation_note(paper, user_id, annotation)
            st.success("注釈を引用予定メモに追加しました。")
            st.rerun()
        except Exception:
            logger.exception("Failed to append annotation to citation note")
            st.error("引用予定メモに追加できませんでした。時間をおいてもう一度お試しください。")


def annotation_is_in_citation_note(paper, annotation):
    annotation_note = build_annotation_citation_note(annotation)
    if not annotation_note.strip():
        return False
    notes_parts = split_structured_notes(paper.get("notes"))
    return annotation_note in notes_parts.get("citation", "")


def filter_annotations_by_keyword(annotations, keyword, annotation_type=""):
    query = clean_display_text(keyword).casefold()
    type_filter = clean_display_text(annotation_type)
    if not query and not type_filter:
        return annotations
    if not query:
        return [
            annotation
            for annotation in annotations or []
            if annotation.get("annotation_type") == type_filter
        ]
    filtered = []
    for annotation in annotations or []:
        if type_filter and annotation.get("annotation_type") != type_filter:
            continue
        haystack = " ".join(
            clean_display_text(value)
            for value in (
                annotation.get("selected_text"),
                annotation.get("note"),
                annotation.get("annotation_type"),
                annotation.get("page_number"),
                *paper_utils_module.drawing_comments(annotation.get("drawing_data")),
            )
        ).casefold()
        if query in haystack:
            filtered.append(annotation)
    return filtered


def render_marker_comments(paper, user_id, annotation, key_prefix):
    for index, comment in enumerate(paper_utils_module.drawing_comments(annotation.get("drawing_data"))):
        st.text(comment)
        render_annotation_to_citation_button(
            paper, user_id, {**annotation, "note": comment}, f"{key_prefix}_marker_{index}",
        )


def render_pdf_annotation_summary(paper, user_id, key_prefix="paper"):
    paper_id = str(paper.get("id"))
    try:
        annotations = fetch_pdf_annotations(supabase, user_id, paper_id)
    except Exception:
        logger.exception("Failed to fetch PDF annotation summary")
        st.warning("PDF注釈を取得できませんでした。")
        return

    st.markdown("#### PDF注釈")
    if not annotations:
        st.info("この文献にはPDF注釈がまだありません。")
        return

    filter_col1, filter_col2 = st.columns([2, 1])
    with filter_col1:
        search_keyword = st.text_input(
            "注釈を検索",
            key=f"{key_prefix}_annotation_summary_search_{paper_id}",
            placeholder="本文、メモ、ページ番号で検索",
        )
    with filter_col2:
        type_label_by_value = {value: label for value, label in PDF_ANNOTATION_TYPES.items()}
        selected_type_label = st.selectbox(
            "種類",
            ["すべて", *type_label_by_value.values()],
            key=f"{key_prefix}_annotation_summary_type_{paper_id}",
        )
    selected_type = ""
    if selected_type_label != "すべて":
        selected_type = {
            label: value
            for value, label in PDF_ANNOTATION_TYPES.items()
        }.get(selected_type_label, "")
    visible_annotations = filter_annotations_by_keyword(
        annotations,
        search_keyword,
        selected_type,
    )
    st.caption(f"{len(visible_annotations)} / {len(annotations)}件の注釈")
    if not visible_annotations:
        st.info("条件に一致する注釈はありません。")
        return

    for annotation in visible_annotations:
        label = PDF_ANNOTATION_TYPES.get(
            annotation.get("annotation_type"),
            annotation.get("annotation_type") or "注釈",
        )
        with st.container():
            st.markdown(f"**p.{annotation.get('page_number') or '-'} / {label}**")
            if annotation.get("selected_text"):
                st.write(annotation["selected_text"])
            if annotation.get("note"):
                st.caption(f"メモ: {annotation['note']}")
            if has_attachment_path(paper.get("pdf_path")) and st.button(
                "このページへ移動",
                key=f"{key_prefix}_summary_go_page_{annotation['id']}",
                use_container_width=True,
            ):
                open_library_pdf(paper["id"], int(annotation.get("page_number") or 1))
            if annotation.get("annotation_type") == "drawing":
                render_marker_comments(paper, user_id, annotation, key_prefix)
            else:
                render_annotation_to_citation_button(paper, user_id, annotation, f"{key_prefix}_summary")
            st.divider()


def render_paper_summary(paper, tag_map=None, show_id=False, citation_usage_map=None):
    paper_url = normalize_url(paper.get("url"))
    signed_url = attachment_link(get_current_user_id(), paper.get("pdf_path"))
    supporting_url = attachment_link(get_current_user_id(), paper.get("supporting_path"))

    ref_no = paper.get("ref_no")
    heading_prefix = f"[{ref_no}] " if ref_no else ""
    title = clean_display_text(paper.get("title")) or "無題"
    authors = clean_display_text(paper.get("authors"))
    journal = clean_display_text(paper.get("journal"))
    year = clean_display_text(paper.get("year"))
    volume = clean_display_text(paper.get("volume"))
    issue_value = clean_display_text(paper.get("issue"))
    pages = paper_utils_module.normalize_publication_pages(paper.get("pages"))
    publisher = clean_display_text(paper.get("publisher"))

    st.markdown(f"### {heading_prefix}{title}")
    if show_id:
        st.caption(f"ID: {paper.get('id')}")
    if authors:
        st.write(f"著者: {authors}")
    if journal or year:
        st.write(f"雑誌: {journal} ({year or '-'})")
    publication_parts = []
    if volume:
        issue = f"({issue_value})" if issue_value else ""
        publication_parts.append(f"{volume}{issue}")
    if pages:
        publication_parts.append(f"pp. {pages}")
    if publisher:
        publication_parts.append(publisher)
    if publication_parts:
        st.caption(" / ".join(publication_parts))
    missing_metadata_text = format_missing_publication_metadata(paper)
    if missing_metadata_text:
        st.warning(f"メタデータ補完待ち: {missing_metadata_text}")
    if paper.get("doi"):
        st.write(f"DOI: {paper.get('doi')}")
    if paper.get("status"):
        st.write(f"ステータス: {paper.get('status')}")
    if paper.get("notes"):
        notes_parts = split_structured_notes(paper.get("notes"))
        if notes_parts["base"]:
            st.write("メモ:")
            render_multiline_text(notes_parts["base"])
        if notes_parts["reading"]:
            st.write("読書メモ:")
            render_multiline_text(notes_parts["reading"])
        if notes_parts["citation"]:
            st.write("引用予定メモ:")
            render_multiline_text(notes_parts["citation"])

    show_attachment_state(paper, signed_url, supporting_url)

    if tag_map:
        tags_list = get_paper_tag_list(tag_map, paper)
        if tags_list:
            st.write("タグ:", ", ".join(tags_list))

    usage_entries = get_paper_usage_entries(citation_usage_map, paper)
    if usage_entries:
        with st.expander(f"Word引用 ({len(usage_entries)}件)"):
            for entry in usage_entries:
                heading = entry.get("document_title") or "無題"
                citation_text = entry.get("citation_text")
                if citation_text:
                    heading += f" / {citation_text}"
                st.markdown(f"**{heading}**")
                if entry.get("context_text"):
                    st.write(entry["context_text"])
                details = []
                if entry.get("reference_number"):
                    details.append(f"参考文献番号: {entry['reference_number']}")
                if entry.get("locator"):
                    details.append(f"位置: {entry['locator']}")
                if entry.get("updated_at"):
                    details.append(f"更新: {entry['updated_at']}")
                if details:
                    st.caption(" / ".join(details))

    with st.container(horizontal=True, gap="small"):
        if signed_url:
            st.link_button("PDF", signed_url, key=f"summary_pdf_{paper['id']}", icon=":material/picture_as_pdf:")
        if supporting_url:
            st.link_button("資料", supporting_url, key=f"summary_support_{paper['id']}")
        if paper_url:
            st.link_button("Webページ", paper_url, key=f"summary_web_{paper['id']}")


def library_folders(user_id):
    try:
        tree = CollectionTree(fetch_collections_cached(user_id))
        links = fetch_memberships_cached(user_id, tuple(tree.rows))
    except Exception:
        logger.exception("Failed to load collection tree")
        stop_collection_load()
    return tree, links


def research_filters(user_id, records):
    tree, links = library_folders(user_id)
    tags = fetch_tag_map_cached(user_id, tuple((row["id"], row.get("item_id")) for row in records))
    return tree, links, {str(row["id"]): get_paper_tag_list(tags, row) for row in records}


def collection_scope(tree, links, papers, label, key):
    if label == "すべて":
        return papers
    folder_id = next((k for k, path in tree.paths.items() if path == label), None)
    if folder_id is None:
        stop_collection_load()
    recursive = bool(tree.children[folder_id]) and st.checkbox(
        "子コレクションを含める", key=f"{key}_recursive_{folder_id}"
    )
    return scoped_papers(papers, tree.members(folder_id, links, recursive=recursive))


def render_paper_edit_form(
    paper,
    user_id,
    collections=None,
    collection_label_by_id=None,
    collection_id_by_label=None,
    key_prefix="paper",
):
    row_dict = dict(paper)
    if row_dict.get("updated_at"):
        key_prefix = f"{key_prefix}_{row_dict['updated_at']}"
    item_id = clean_optional_id(row_dict.get("item_id"))
    pdf_path = row_dict.get("pdf_path")
    supporting_path = row_dict.get("supporting_path")
    paper_url = normalize_url(row_dict.get("url"))
    collections = collections or []
    collection_label_by_id = collection_label_by_id or {}
    collection_id_by_label = collection_id_by_label or {}

    edit_title = st.text_area(
        "タイトル",
        value=paper_utils_module.normalize_text_db_value(row_dict.get("title")),
        height=100,
        key=f"{key_prefix}_title_{row_dict['id']}",
    )
    structured = row_dict.get("author_list")
    if not isinstance(structured, list):
        structured = []
    authors_text = (
        "\n".join(paper_utils_module.normalize_text_db_value(author) for author in structured)
        if structured else paper_utils_module.normalize_text_db_value(row_dict.get("authors"))
    )
    edit_authors = st.text_area(
        "著者（1人1行・姓, 名）" if structured else "著者（カンマ区切り）",
        value=authors_text,
        height=80,
        key=f"{key_prefix}_authors_{row_dict['id']}",
    )
    edit_journal = st.text_input(
        "雑誌名",
        value=paper_utils_module.normalize_text_db_value(row_dict.get("journal")),
        key=f"{key_prefix}_journal_{row_dict['id']}",
    )
    edit_year = st.text_input(
        "出版年",
        value=str(normalize_import_year(row_dict.get("year")) or ""),
        key=f"{key_prefix}_year_{row_dict['id']}",
    )

    current_status = row_dict.get("status")
    status_index = (
        READING_STATUSES.index(current_status)
        if current_status in READING_STATUSES
        else 0
    )
    edit_status = st.selectbox(
        "読書ステータス",
        READING_STATUSES,
        index=status_index,
        key=f"{key_prefix}_status_{row_dict['id']}",
    )
    edit_notes = st.text_area(
        "抄録メモ",
        value=row_dict.get("notes") or "",
        height=180,
        key=f"{key_prefix}_notes_{row_dict['id']}",
    )
    edit_url = st.text_input(
        "URL",
        value=paper_url,
        key=f"{key_prefix}_url_{row_dict['id']}",
    )
    edit_doi = st.text_input(
        "DOI",
        value=row_dict.get("doi") or "",
        key=f"{key_prefix}_doi_{row_dict['id']}",
    )
    edit_meta_col1, edit_meta_col2 = st.columns(2)
    with edit_meta_col1:
        edit_volume = st.text_input(
            "巻",
            value=row_dict.get("volume") or "",
            key=f"{key_prefix}_volume_{row_dict['id']}",
        )
        edit_pages = st.text_input(
            "ページ / 論文番号",
            value=paper_utils_module.normalize_publication_pages(row_dict.get("pages")),
            key=f"{key_prefix}_pages_{row_dict['id']}",
        )
    with edit_meta_col2:
        edit_issue = st.text_input(
            "号",
            value=row_dict.get("issue") or "",
            key=f"{key_prefix}_issue_{row_dict['id']}",
        )
        edit_publisher = st.text_input(
            "出版社",
            value=row_dict.get("publisher") or "",
            key=f"{key_prefix}_publisher_{row_dict['id']}",
        )

    selected_collection_labels = []
    if collections:
        try:
            current_collection_ids = fetch_paper_collection_ids(
                supabase,
                row_dict["id"],
                item_id,
            )
        except Exception:
            logger.exception("Failed to fetch paper collections")
            st.error("現在のコレクションを確認できません。再読み込みしてから編集してください。")
            return
        selected_collection_labels = st.multiselect(
            "コレクション",
            options=list(collection_id_by_label.keys()),
            default=[
                collection_label_by_id[collection_id]
                for collection_id in current_collection_ids
                if collection_id in collection_label_by_id
            ],
            key=f"{key_prefix}_collections_{row_dict['id']}",
        )

    new_pdf_file = st.file_uploader(
        "PDFを追加・差し替え",
        type=["pdf"],
        key=f"{key_prefix}_pdf_upload_{row_dict['id']}",
    )
    new_supporting_file = st.file_uploader(
        "サポーティング資料を追加・差し替え",
        type=SUPPORTING_FILE_TYPES,
        key=f"{key_prefix}_supporting_upload_{row_dict['id']}",
    )

    if st.button("変更を保存", key=f"{key_prefix}_save_{row_dict['id']}"):
        try:
            metadata_edits = normalize_paper_metadata_edit(
                title=edit_title, authors=edit_authors, journal=edit_journal, year=edit_year,
            )
        except ValueError as error:
            st.error(str(error))
            return
        metadata_changes = {}
        for field, value in metadata_edits.items():
            if field == "authors" and structured:
                if value != authors_text.strip():
                    metadata_changes["authors"] = value.splitlines()
                continue
            current = (
                paper_utils_module.normalize_optional_db_value(row_dict.get(field))
                if field == "year"
                else paper_utils_module.normalize_text_db_value(row_dict.get(field)).strip()
            )
            if value != current:
                metadata_changes[field] = "" if field == "year" and value is None else value
        try:
            changes = {}
            if new_pdf_file or new_supporting_file:
                if item_id:
                    read_item(supabase, user_id, item_id, expected_version=row_dict.get("updated_at"))
                changes = stage_files(supabase, user_id, row_dict, new_pdf_file, new_supporting_file)
            collection_changes = None
            if collections:
                selected = [collection_id_by_label[label] for label in selected_collection_labels]
                if set(current_collection_ids) != set(selected):
                    collection_changes = selected
            normalized_edit_url = normalize_url(edit_url) or ""
            current_url = normalize_url(row_dict.get("url")) or ""
            normalized_edit_doi = normalize_doi(edit_doi)
            current_doi = normalize_doi(row_dict.get("doi"))
            if (
                metadata_changes or changes or (item_id and collection_changes is not None)
                or edit_status != (row_dict.get("status") or "")
                or edit_notes != (row_dict.get("notes") or "")
                or normalized_edit_url != current_url
                or normalized_edit_doi != current_doi
                or edit_volume != (row_dict.get("volume") or "")
                or edit_issue != (row_dict.get("issue") or "")
                or edit_pages != paper_utils_module.normalize_publication_pages(row_dict.get("pages"))
                or edit_publisher != (row_dict.get("publisher") or "")
            ):
                update_paper_details(
                    supabase,
                    user_id,
                    row_dict["id"],
                    edit_status,
                    edit_notes,
                    normalized_edit_url,
                    item_id=item_id,
                    doi=normalized_edit_doi,
                    volume=edit_volume,
                    issue=edit_issue,
                    pages=edit_pages,
                    publisher=edit_publisher,
                    expected_version=row_dict.get("updated_at"),
                    files=changes, collections=collection_changes, **metadata_changes,
                )
            if not item_id and collection_changes is not None:
                set_paper_collections(supabase, row_dict["id"], collection_changes)
            clear_library_caches()
            st.session_state["post_action_success"] = "文献情報を保存しました。"
            st.rerun()
        except paper_utils_module.LibraryConflict as error:
            clear_library_caches()
            st.warning(str(error))
        except Exception:
            logger.exception("Failed to update paper")
            st.error("保存できませんでした。入力内容を確認して、もう一度お試しください。")


def render_paper_delete_control(paper, user_id, key_prefix="paper"):
    row_dict = dict(paper)
    paper_id = row_dict.get("id")
    if not paper_id:
        return

    render_history(supabase, user_id, row_dict, clear_library_caches, key_prefix=key_prefix)
    with st.expander("ゴミ箱に移動", key=f"{key_prefix}_trash_{paper_id}", on_change="rerun"):
        st.caption("PDF・注釈・タグは残り、ゴミ箱から復元できます。Word引用中の文献は移動できません。")
        confirm = st.text_input(
            "確認のため「削除」と入力",
            key=f"{key_prefix}_delete_confirm_{paper_id}",
        )
        if st.button(
            "ゴミ箱に移動",
            key=f"{key_prefix}_delete_button_{paper_id}",
            disabled=confirm != "削除",
            use_container_width=True,
        ):
            try:
                delete_paper(supabase, user_id, row_dict)
                clear_library_caches()
                st.session_state["post_action_success"] = "文献をゴミ箱に移動しました。"
                for key in ("list_selected_paper_id", "detail_selected_paper_id"):
                    if str(st.session_state.get(key, "")) == str(paper_id):
                        st.session_state.pop(key, None)
                st.rerun()
            except (paper_utils_module.CitedPaperError, LibraryConflict) as error:
                clear_library_caches()
                st.error(str(error))
            except Exception:
                logger.exception("Failed to delete paper")
                st.error("削除できませんでした。時間をおいてもう一度お試しください。")


def render_paper_tag_editor(paper, user_id, tag_map, key_prefix="paper"):
    row_dict = dict(paper)
    current_tags = ", ".join(get_paper_tag_list(tag_map, row_dict))
    tags_text = st.text_input(
        "タグ（カンマ区切り）",
        value=current_tags,
        key=f"{key_prefix}_tags_{row_dict['id']}",
    )
    if st.button("タグを保存", key=f"{key_prefix}_save_tags_{row_dict['id']}"):
        try:
            replace_tags_for_paper(
                supabase,
                user_id,
                row_dict["id"],
                clean_optional_id(row_dict.get("item_id")),
                tags_text,
            )
            clear_library_caches()
            st.success("タグを保存しました。")
            st.rerun()
        except Exception:
            logger.exception("Failed to update paper tags")
            st.error("タグを保存できませんでした。入力内容を確認して、もう一度お試しください。")


@st.cache_data(ttl=900, max_entries=6, scope="session", show_spinner=False)
def render_pdf_page_png(pdf_bytes, page_number, zoom_percent, quality_multiplier=2.4):
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed")
    document = fitz.open(stream=pdf_bytes, filetype="pdf")
    page_count = document.page_count
    safe_page_number = min(max(int(page_number or 1), 1), max(page_count, 1))
    page = document.load_page(safe_page_number - 1)
    zoom = max(float(zoom_percent or 100) / 100.0, 0.5)
    quality = min(max(float(quality_multiplier or 2.4), 1.2), 3.5)
    matrix = fitz.Matrix(zoom * quality, zoom * quality)
    pixmap = page.get_pixmap(matrix=matrix, alpha=False)
    return page_count, safe_page_number, pixmap.tobytes("png")


def render_annotation_preview_image(page_image, annotations, pending_rect=None):
    if ImageDraw is None:
        return page_image
    preview = page_image.convert("RGBA")
    overlay = Image.new("RGBA", preview.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    for annotation in annotations or []:
        try:
            x = float(annotation.get("rect_x"))
            y = float(annotation.get("rect_y"))
            rect_width = float(annotation.get("rect_width"))
            rect_height = float(annotation.get("rect_height"))
        except (TypeError, ValueError):
            continue
        left = x * preview.width
        top = y * preview.height
        right = left + rect_width * preview.width
        bottom = top + rect_height * preview.height
        draw.rectangle((left, top, right, bottom), fill=(255, 246, 219, 95), outline=(183, 121, 31, 220), width=3)
    if pending_rect:
        try:
            x = float(pending_rect.get("x"))
            y = float(pending_rect.get("y"))
            rect_width = float(pending_rect.get("width"))
            rect_height = float(pending_rect.get("height"))
        except (TypeError, ValueError):
            pending_rect = None
        if pending_rect:
            left = x * preview.width
            top = y * preview.height
            right = left + rect_width * preview.width
            bottom = top + rect_height * preview.height
            draw.rectangle((left, top, right, bottom), fill=(230, 244, 241, 90), outline=(25, 118, 109, 230), width=4)
    return Image.alpha_composite(preview, overlay).convert("RGB")


def render_pdf_drawing_editor(
    paper_id,
    user_id,
    page_number,
    page_image_bytes,
    current_page_annotations,
    key_prefix,
    display_percent=100,
):
    if not page_image_bytes or Image is None:
        st.info("PDF上への手書き注釈は、PDFをアプリ内表示したときに利用できます。")
        return

    drawing_annotation = next(
        (
            annotation
            for annotation in current_page_annotations
            if annotation.get("annotation_type") == "drawing"
        ),
        None,
    )
    try:
        with Image.open(io.BytesIO(page_image_bytes)) as page_image:
            source_width, source_height = page_image.size
    except Exception:
        logger.exception("Failed to inspect PDF page image")
        st.warning("PDF描画画面を準備できませんでした。")
        return

    canvas_width = min(max(int(source_width), 1080), 2600)
    canvas_height = max(int(canvas_width * source_height / max(source_width, 1)), 320)
    encoded_png = base64.b64encode(page_image_bytes).decode("ascii")
    component_key = f"{key_prefix}_pdf_drawing_{paper_id}_{page_number}"
    result = pdf_drawing_canvas(
        background_data_url=f"data:image/png;base64,{encoded_png}",
        initial_drawing=(drawing_annotation or {}).get("drawing_data") or {},
        width=canvas_width,
        height=canvas_height,
        display_percent=display_percent,
        canvas_key=f"{paper_id}:{page_number}",
        key=component_key,
        default=None,
    )
    if not isinstance(result, dict) or not result.get("save_id"):
        return

    processed_key = f"{component_key}_processed_save_id"
    if st.session_state.get(processed_key) == result["save_id"]:
        return
    st.session_state[processed_key] = result["save_id"]
    try:
        save_pdf_drawing_annotation(
            supabase,
            user_id,
            paper_id,
            page_number,
            result.get("drawing"),
            annotation_id=(drawing_annotation or {}).get("id"),
        )
        clear_library_caches()
        st.session_state["post_action_success"] = "PDF上の描画を保存しました。"
        st.rerun()
    except Exception:
        logger.exception("Failed to save PDF drawing annotation")
        st.error("PDF上の描画を保存できませんでした。時間をおいてもう一度お試しください。")


def render_pdf_page_navigation(page_state_key, page_number, page_count, key_prefix, paper_id):
    if not page_state_key or not page_count:
        return

    input_key = f"{page_state_key}_input"
    st.session_state[input_key] = int(page_number or 1)

    def set_page(next_page):
        safe_next_page = min(max(int(next_page or 1), 1), int(page_count))
        st.session_state[page_state_key] = safe_next_page

    def on_page_input():
        set_page(st.session_state[input_key])

    previous_col, page_col, next_col = st.columns([1, 2, 1])
    with previous_col:
        st.button(
            "前のページ",
            key=f"{key_prefix}_pdf_previous_{paper_id}",
            disabled=page_number <= 1,
            use_container_width=True,
            on_click=set_page, args=(page_number - 1,),
        )
    with page_col:
        st.number_input(
            "PDFページ",
            min_value=1,
            max_value=int(page_count),
            step=1,
            key=input_key,
            label_visibility="collapsed",
            on_change=on_page_input,
        )
        st.caption(f"ページ {page_number} / {page_count}")
    with next_col:
        st.button(
            "次のページ",
            key=f"{key_prefix}_pdf_next_{paper_id}",
            disabled=page_number >= page_count,
            use_container_width=True,
            on_click=set_page, args=(page_number + 1,),
        )


def render_paper_pdf_annotations(
    paper,
    user_id,
    page_number,
    key_prefix="paper",
    page_state_key=None,
    page_image_bytes=None,
    page_count=None,
    display_percent=100,
):
    paper_id = str(paper.get("id"))
    try:
        annotations = fetch_pdf_annotations(supabase, user_id, paper_id)
    except Exception:
        logger.exception("Failed to fetch PDF annotations")
        st.warning("PDF注釈を取得できませんでした。時間をおいてもう一度お試しください。")
        annotations = []

    current_page_annotations = [
        annotation
        for annotation in annotations
        if int(annotation.get("page_number") or 1) == int(page_number or 1)
    ]
    type_labels = {label: key for key, label in PDF_ANNOTATION_TYPES.items()}
    st.caption(
        f"注釈：このページ {len(current_page_annotations)}件 / 全体 {len(annotations)}件"
    )
    render_pdf_drawing_editor(
        paper_id,
        user_id,
        page_number,
        page_image_bytes,
        current_page_annotations,
        key_prefix,
        display_percent,
    )
    render_pdf_page_navigation(
        page_state_key,
        int(page_number or 1),
        page_count,
        key_prefix,
        paper_id,
    )

    if not annotations:
        st.info("このPDFにはまだ注釈がありません。")
        return

    annotation_tabs = st.tabs(["このページ", "全ページ"])
    for tab, visible_annotations in (
        (annotation_tabs[0], current_page_annotations),
        (annotation_tabs[1], annotations),
    ):
        with tab:
            tab_scope = "page" if visible_annotations is current_page_annotations else "all"
            annotation_filter_cols = st.columns([2, 1])
            with annotation_filter_cols[0]:
                annotation_search_keyword = st.text_input(
                    "注釈を検索",
                    key=f"{key_prefix}_annotation_search_{paper_id}_{page_number}_{tab_scope}",
                    placeholder="本文、メモ、ページ番号で検索",
                )
            with annotation_filter_cols[1]:
                selected_annotation_type_label = st.selectbox(
                    "種類",
                    ["すべて", *type_labels.keys()],
                    key=f"{key_prefix}_annotation_type_filter_{paper_id}_{page_number}_{tab_scope}",
                )
            selected_annotation_type = ""
            if selected_annotation_type_label != "すべて":
                selected_annotation_type = type_labels.get(selected_annotation_type_label, "")
            visible_annotations = filter_annotations_by_keyword(
                visible_annotations,
                annotation_search_keyword,
                selected_annotation_type,
            )
            if not visible_annotations:
                st.write("表示できる注釈はありません。")
                continue
            for annotation in visible_annotations:
                annotation_id = annotation["id"]
                annotation_key_prefix = f"{key_prefix}_{tab_scope}_{annotation_id}"
                label = PDF_ANNOTATION_TYPES.get(
                    annotation.get("annotation_type"),
                    annotation.get("annotation_type") or "注釈",
                )
                with st.expander(
                    f"p.{annotation.get('page_number')} / {label} / {annotation.get('updated_at') or annotation.get('created_at') or ''}",
                    expanded=False,
                ):
                    if annotation.get("annotation_type") == "drawing":
                        object_count = len(
                            ((annotation.get("drawing_data") or {}).get("objects") or [])
                        )
                        st.caption(f"PDF上の描画レイヤーです。描画要素: {object_count}件")
                        render_marker_comments(paper, user_id, annotation, annotation_key_prefix)
                        drawing_action_col1, drawing_action_col2 = st.columns(2)
                        with drawing_action_col1:
                            if st.button(
                                "描画を削除",
                                key=f"{annotation_key_prefix}_drawing_delete",
                                use_container_width=True,
                            ):
                                try:
                                    delete_pdf_annotation(supabase, user_id, annotation_id)
                                    clear_library_caches()
                                    st.session_state["post_action_success"] = "PDF上の描画を削除しました。"
                                    st.rerun()
                                except Exception:
                                    logger.exception("Failed to delete PDF drawing annotation")
                                    st.error("PDF上の描画を削除できませんでした。")
                        with drawing_action_col2:
                            if st.button(
                                "ページへ",
                                key=f"{annotation_key_prefix}_drawing_jump",
                                disabled=not page_state_key,
                                use_container_width=True,
                            ):
                                st.session_state[page_state_key] = int(
                                    annotation.get("page_number") or 1
                                )
                                st.rerun()
                        continue
                    edit_type_label = st.selectbox(
                        "種類",
                        list(type_labels.keys()),
                        index=list(type_labels.values()).index(
                            annotation.get("annotation_type")
                            if annotation.get("annotation_type") in type_labels.values()
                            else "page_note"
                        ),
                        key=f"{annotation_key_prefix}_annotation_type",
                    )
                    edit_selected_text = st.text_area(
                        "ハイライトした文・引用したい文",
                        value=annotation.get("selected_text") or "",
                        height=90,
                        key=f"{annotation_key_prefix}_annotation_selected",
                    )
                    edit_note = st.text_area(
                        "メモ",
                        value=annotation.get("note") or "",
                        height=100,
                        key=f"{annotation_key_prefix}_annotation_note",
                    )
                    edit_color = st.selectbox(
                        "色",
                        ["#fff6db", "#e6f4f1", "#eaf1ff", "#fee7e7"],
                        index=["#fff6db", "#e6f4f1", "#eaf1ff", "#fee7e7"].index(
                            annotation.get("color")
                            if annotation.get("color") in ["#fff6db", "#e6f4f1", "#eaf1ff", "#fee7e7"]
                            else "#fff6db"
                        ),
                        format_func={
                            "#fff6db": "黄",
                            "#e6f4f1": "緑",
                            "#eaf1ff": "青",
                            "#fee7e7": "赤",
                        }.get,
                        key=f"{annotation_key_prefix}_annotation_color",
                    )
                    action_col1, action_col2, action_col3, action_col4 = st.columns(4)
                    with action_col1:
                        if st.button(
                            "変更を保存",
                            key=f"{annotation_key_prefix}_annotation_save",
                            use_container_width=True,
                        ):
                            try:
                                update_pdf_annotation(
                                    supabase,
                                    user_id,
                                    annotation_id,
                                    type_labels[edit_type_label],
                                    edit_selected_text,
                                    edit_note,
                                    edit_color,
                                )
                                clear_library_search()
                                st.success("注釈を保存しました。")
                                st.rerun()
                            except Exception:
                                logger.exception("Failed to update PDF annotation")
                                st.error("注釈を保存できませんでした。")
                    with action_col2:
                        if st.button(
                            "削除",
                            key=f"{annotation_key_prefix}_annotation_delete",
                            use_container_width=True,
                        ):
                            try:
                                delete_pdf_annotation(supabase, user_id, annotation_id)
                                clear_library_search()
                                st.success("注釈を削除しました。")
                                st.rerun()
                            except Exception:
                                logger.exception("Failed to delete PDF annotation")
                                st.error("注釈を削除できませんでした。")
                    with action_col3:
                        render_annotation_to_citation_button(
                            paper,
                            user_id,
                            annotation,
                            annotation_key_prefix,
                        )
                    with action_col4:
                        if st.button(
                            "ページへ",
                            key=f"{annotation_key_prefix}_annotation_jump",
                            disabled=not page_state_key,
                            use_container_width=True,
                        ):
                            st.session_state[page_state_key] = int(annotation.get("page_number") or 1)
                            st.rerun()


@st.cache_data(ttl=300, max_entries=1, scope="session", show_spinner=False)
def fetch_preview_pdf(user_id, signed_url):
    response = requests.get(signed_url, timeout=20)
    response.raise_for_status()
    return response.content


def render_paper_pdf_preview(paper, key_prefix="paper", user_id=None):
    signed_url = attachment_link(user_id, paper.get("pdf_path"))
    if not signed_url:
        if has_attachment_path(paper.get("pdf_path")):
            st.warning("PDFのリンクを取得できませんでした。再読み込みしても開けない場合は、添付ファイルをご確認ください。")
        else:
            st.caption("PDFは添付されていません。編集タブから追加できます。")
        return

    page_key = f"{key_prefix}_pdf_page_{paper['id']}"
    zoom_key = f"{key_prefix}_pdf_zoom_{paper['id']}"
    quality_key = f"{key_prefix}_pdf_quality_{paper['id']}"
    display_key = f"{key_prefix}_pdf_display_size_{paper['id']}"
    height_key = f"{key_prefix}_pdf_height_{paper['id']}"
    show_key = f"{key_prefix}_pdf_embed_{paper['id']}"
    if page_key not in st.session_state:
        st.session_state[page_key] = 1
    if zoom_key not in st.session_state:
        st.session_state[zoom_key] = 110
    if quality_key not in st.session_state:
        st.session_state[quality_key] = 2.4
    if display_key not in st.session_state:
        st.session_state[display_key] = 100
    if height_key not in st.session_state:
        st.session_state[height_key] = 760

    pdf_bytes = None
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        with st.popover("表示設定", icon=":material/tune:"):
            st.session_state.setdefault(show_key, True)
            show_embed = st.toggle("アプリ内表示", key=show_key)
            st.slider("表示サイズ", 45, 100, step=5, key=display_key, format="%d%%")
            st.slider("拡大率", 60, 200, key=zoom_key, format="%d%%")
            st.select_slider(
                "画質倍率", options=[1.2, 1.6, 2.0, 2.4, 3.0, 3.5], key=quality_key,
                format_func=lambda value: f"{value:.1f}倍",
            )
            if not user_id:
                st.slider("高さ", 420, 1100, key=height_key)
        st.link_button("PDFを開く", signed_url, icon=":material/open_in_new:")
        try:
            pdf_bytes = fetch_preview_pdf(user_id, signed_url)
        except requests.RequestException:
            st.caption("PDFを取得できませんでした。「PDFを開く」をお試しください。")
        else:
            safe_title = re.sub(r"[^A-Za-z0-9._-]+", "-", paper.get("title") or "paper").strip("-")
            st.download_button(
                "ダウンロード", data=pdf_bytes, file_name=f"{safe_title or 'paper'}.pdf",
                mime="application/pdf", key=f"{key_prefix}_pdf_download_{paper['id']}",
                icon=":material/download:", on_click="ignore",
            )
        if key_prefix == "pdf_reading":
            with st.popover("読書情報・メモ", icon=":material/edit_note:", key="pdf_reader_notes",
                            on_change="rerun") as panel:
                if panel.open:
                    render_reading_workflow(paper, user_id, key_prefix="pdf_reading_workflow")
    annotations_rendered = False
    if show_embed:
        if not pdf_bytes:
            st.info("アプリ内表示用のPDFを取得できませんでした。「PDFを開く」またはダウンロードを使ってください。")
        elif fitz is None:
            st.info(
                "この環境ではPDF画像表示用のライブラリを読み込めませんでした。"
                "「PDFを開く」または「PDFをダウンロード」を使ってください。"
            )
        else:
            try:
                page_count, rendered_page, png_bytes = render_pdf_page_png(
                    pdf_bytes,
                    st.session_state[page_key],
                    st.session_state[zoom_key],
                    st.session_state[quality_key],
                )
            except Exception:
                logger.exception("Failed to render PDF page")
                st.info("PDFページ画像の生成に失敗しました。PDFを開く、またはダウンロードして確認してください。")
            else:
                if rendered_page != st.session_state[page_key]:
                    st.warning(f"指定ページがPDFの範囲外です。全{page_count}ページのうち{rendered_page}ページを表示します。")
                    st.session_state[page_key] = rendered_page
                if not user_id:
                    encoded_png = base64.b64encode(png_bytes).decode("ascii")
                    components.html(
                        f"""
                        <div style="width:100%; height:{st.session_state[height_key]}px; overflow:auto; border:1px solid #d0d7de; border-radius:8px; background:#f8fafc;">
                          <img
                            src="data:image/png;base64,{encoded_png}"
                            alt="PDF page {rendered_page}"
                            style="display:block; width:{st.session_state[display_key]}%; height:auto; margin:0 auto;"
                          />
                        </div>
                        """,
                        height=int(st.session_state[height_key]) + 20,
                    )
                st.caption(f"ページ {rendered_page} / {page_count}")
                if user_id:
                    render_paper_pdf_annotations(
                        paper,
                        user_id,
                        rendered_page,
                        key_prefix=key_prefix,
                        page_state_key=page_key,
                        page_image_bytes=png_bytes,
                        page_count=page_count,
                        display_percent=st.session_state[display_key],
                    )
                    annotations_rendered = True
    if user_id and not annotations_rendered:
        render_paper_pdf_annotations(
            paper,
            user_id,
            st.session_state[page_key],
            key_prefix=key_prefix,
            page_state_key=page_key,
        )


def render_reading_workflow(paper, user_id, key_prefix="reading"):
    row_dict = dict(paper)
    if row_dict.get("updated_at"):
        key_prefix = f"{key_prefix}_{row_dict['updated_at']}"
    notes_parts = split_structured_notes(row_dict.get("notes"))
    current_status = row_dict.get("status")
    status_index = (
        READING_STATUSES.index(current_status)
        if current_status in READING_STATUSES
        else 0
    )
    status_tab, notes_tab, citation_tab = st.tabs(["ステータス", "基本・読書メモ", "引用予定"])
    with status_tab:
        status_col1, status_col2, status_col3 = st.columns(3)
        for index, next_status in enumerate(("読書中", "読了", "引用予定")):
            with (status_col1, status_col2, status_col3)[index]:
                if st.button(
                    next_status,
                    key=f"{key_prefix}_quick_{row_dict['id']}_{next_status}",
                    disabled=current_status == next_status,
                    use_container_width=True,
                ):
                    try:
                        paper_utils_module.update_reading_status(supabase, user_id, row_dict, next_status)
                        st.session_state["post_action_success"] = f"ステータスを{next_status}にしました。"
                    except Exception:
                        logger.exception("Failed to change reading status")
                        st.session_state["post_action_warning"] = "読書状態を更新できませんでした。"
                    clear_library_caches()
                    st.rerun()

        edit_status = st.selectbox(
            "読書ステータス",
            READING_STATUSES,
            index=status_index,
            key=f"{key_prefix}_status_{row_dict['id']}",
        )
    with notes_tab:
        base_note = st.text_area(
            "基本メモ",
            value=notes_parts["base"],
            height=100,
            key=f"{key_prefix}_base_note_{row_dict['id']}",
        )
        reading_note = st.text_area(
            "PDF読書メモ",
            value=notes_parts["reading"],
            height=170,
            key=f"{key_prefix}_reading_note_{row_dict['id']}",
        )
    with citation_tab:
        citation_note = st.text_area(
            "引用予定メモ",
            value=notes_parts["citation"],
            height=150,
            key=f"{key_prefix}_citation_note_{row_dict['id']}",
        )
    if st.button(
        "読書メモを保存",
        key=f"{key_prefix}_save_{row_dict['id']}",
        use_container_width=True,
    ):
        try:
            update_paper_details(
                supabase, user_id, row_dict["id"], edit_status,
                combine_structured_notes(base_note, reading_note, citation_note),
                item_id=clean_optional_id(row_dict.get("item_id")), expected_version=row_dict.get("updated_at"),
            )
            clear_library_caches()
            st.session_state["post_action_success"] = "読書メモを保存しました。"
            st.rerun()
        except LibraryConflict as error:
            clear_library_caches()
            st.warning(str(error))
        except Exception:
            logger.exception("Failed to save reading notes")
            st.error("読書メモを保存できませんでした。")


def format_duplicate_option_label(paper):
    memo = (paper.get("notes") or "").strip().replace("\n", " ")
    memo_part = f" / メモ: {memo[:60]}" if memo else " / メモなし"
    return (
        f"{paper.get('title') or '無題'}"
        f" ({paper.get('year') or '-'})"
        f"{memo_part}"
        f" [{paper.get('id')}]"
    )


def is_public_http_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False

    hostname = parsed.hostname.strip().lower()
    if hostname in {"localhost", "localhost.localdomain"}:
        return False

    try:
        addresses = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False

    for address in {item[4][0] for item in addresses}:
        try:
            ip_address = ipaddress.ip_address(address)
        except ValueError:
            return False

        if not ip_address.is_global:
            return False

    return True


def fetch_public_url(url):
    current_url = normalize_url(url)
    if not is_public_http_url(current_url):
        return None

    session = requests.Session()
    for _ in range(MAX_METADATA_REDIRECTS + 1):
        response = session.get(
            current_url,
            headers={"User-Agent": "bunken/1.0"},
            timeout=15,
            allow_redirects=False,
        )

        if response.is_redirect:
            next_url = response.headers.get("Location")
            if not next_url:
                return None
            current_url = urljoin(current_url, next_url)
            if not is_public_http_url(current_url):
                return None
            continue

        response.raise_for_status()
        return response

    return None


def extract_doi(text):
    return paper_utils_module.extract_doi_from_text(text)



def crossref_message_to_metadata(data):
    title = data["title"][0] if data.get("title") else ""
    authors = ", ".join(
        " ".join(part for part in (author.get("given"), author.get("family")) if part)
        or author.get("name", "")
        for author in data.get("author", [])
    )
    journal = data["container-title"][0] if data.get("container-title") else ""
    volume = str(data.get("volume") or "")
    issue = str(data.get("issue") or "")
    pages = paper_utils_module.normalize_publication_pages(data.get("page"), data.get("article-number"))
    publisher = str(data.get("publisher") or "")

    issued = data.get("issued", {}).get("date-parts", [])
    year = issued[0][0] if issued and issued[0] else 0

    return title, authors, journal, year, volume, issue, pages, publisher


def fetch_doi(doi):
    try:
        return lookup_doi(doi, crossref_message_to_metadata)
    except ValueError:
        return None


def fetch_crossref_candidate_by_title(title, year=None):
    normalized_title = (title or "").strip()
    if not normalized_title:
        return None

    try:
        response = requests.get(
            "https://api.crossref.org/works",
            params={"query.title": normalized_title, "rows": 5},
            headers={"User-Agent": "bunken/1.0"},
            timeout=15,
        )
        response.raise_for_status()
    except requests.RequestException:
        return None

    requested_title = normalize_title_for_match(normalized_title)
    requested_year = int(year or 0) if str(year or "").isdigit() else 0
    best = None
    best_score = 0
    for item in response.json().get("message", {}).get("items", []):
        candidate_title = item["title"][0] if item.get("title") else ""
        candidate_year = 0
        issued = item.get("issued", {}).get("date-parts", [])
        if issued and issued[0]:
            candidate_year = int(issued[0][0] or 0)

        score = 0
        if normalize_title_for_match(candidate_title) == requested_title:
            score += 80
        elif requested_title and requested_title in normalize_title_for_match(candidate_title):
            score += 45
        if requested_year and candidate_year == requested_year:
            score += 20
        doi = normalize_doi(item.get("DOI"))
        if doi:
            score += 10

        if score > best_score:
            metadata = crossref_message_to_metadata(item)
            best = {
                "doi": doi,
                "title": metadata[0],
                "authors": metadata[1],
                "journal": metadata[2],
                "year": metadata[3],
                "volume": metadata[4],
                "issue": metadata[5],
                "pages": metadata[6],
                "publisher": metadata[7],
                "score": score,
            }
            best_score = score

    if not best or best["score"] < 80:
        return None
    return best


def refresh_candidate_scope(key, records):
    versions = {str(row["id"]): row.get("updated_at") for row in records}
    if st.session_state.get(key + "_scope") != versions:
        st.session_state.pop(key, None)
        st.session_state[key + "_scope"] = versions


def apply_publication_candidates(candidates, *, include_doi):
    updated = skipped = failed = 0
    for entry in candidates:
        try:
            if paper_utils_module.fill_publication_gaps(
                supabase, get_current_user_id(), entry["paper"], entry["candidate"],
                include_doi=include_doi,
            ):
                updated += 1
            else:
                skipped += 1
        except LibraryConflict:
            skipped += 1
        except Exception:
            logger.exception("Failed to fill publication gaps")
            failed += 1
    clear_library_caches()
    message = f"更新 {updated}件 / スキップ {skipped}件 / 失敗 {failed}件"
    if skipped or failed:
        st.session_state["post_action_warning"] = (
            message + "。重複・変更済みの文献は除外しました。対象を確認して再検索してください。"
        )
    else:
        st.session_state["post_action_success"] = message
    st.rerun()


def build_missing_doi_candidates(papers):
    candidates = []
    for paper in papers:
        if normalize_doi(paper.get("doi")):
            continue
        candidate = fetch_crossref_candidate_by_title(
            paper.get("title"),
            paper.get("year"),
        )
        if not candidate or not candidate.get("doi"):
            continue
        candidates.append({"paper": paper, "candidate": candidate})
    return candidates


PUBLICATION_METADATA_FIELDS = (
    ("volume", "巻"),
    ("issue", "号"),
    ("pages", "ページ / 論文番号"),
    ("publisher", "出版社"),
)


def get_missing_publication_metadata_fields(paper):
    return [
        (field, label)
        for field, label in PUBLICATION_METADATA_FIELDS
        if not clean_display_text(paper.get(field))
    ]


def format_missing_publication_metadata(paper):
    return " / ".join(label for _, label in get_missing_publication_metadata_fields(paper))


def build_metadata_gap_rows(papers):
    return [
        {
            "タイトル": paper.get("title") or "無題",
            "DOI": normalize_doi(paper.get("doi")) or "",
            "不足項目": format_missing_publication_metadata(paper),
        }
        for paper in papers
        if has_missing_publication_metadata(paper)
    ]


def has_missing_publication_metadata(paper):
    return bool(get_missing_publication_metadata_fields(paper))


def build_existing_doi_metadata_candidates(papers):
    candidates = []
    for paper in papers:
        doi = normalize_doi(paper.get("doi"))
        if not doi or not clean_optional_id(paper.get("item_id")):
            continue
        if not has_missing_publication_metadata(paper):
            continue
        metadata = fetch_doi(doi)
        if not metadata:
            continue
        candidate = {
            "doi": doi,
            "title": metadata[0],
            "authors": metadata[1],
            "journal": metadata[2],
            "year": metadata[3],
            "volume": metadata[4],
            "issue": metadata[5],
            "pages": metadata[6],
            "publisher": metadata[7],
        }
        if any(clean_display_text(candidate.get(field)) and not clean_display_text(paper.get(field)) for field in ("volume", "issue", "pages", "publisher")):
            candidates.append({"paper": paper, "candidate": candidate})
    return candidates


def normalize_import_year(value):
    text = str(value or "").strip()
    match = re.search(r"\d{4}", text)
    return int(match.group(0)) if match else 0


def normalize_import_candidate(candidate):
    return {
        "title": candidate.get("title") or "",
        "authors": candidate.get("authors") or "",
        "import_author_names": candidate.get("import_author_names"),
        "journal": candidate.get("journal") or "",
        "year": normalize_import_year(candidate.get("year")),
        "doi": normalize_doi(candidate.get("doi")),
        "url": normalize_url(candidate.get("url")) or "",
        "volume": candidate.get("volume") or "",
        "issue": candidate.get("issue") or "",
        "pages": paper_utils_module.normalize_publication_pages(candidate.get("pages"), candidate.get("article-number"), candidate.get("eid")),
        "publisher": candidate.get("publisher") or "",
        "import_error": candidate.get("import_error") or "",
    }


def format_import_missing_fields(candidate):
    missing = []
    for field, label in IMPORT_REQUIRED_FIELDS:
        if field == "doi":
            if not normalize_doi(candidate.get(field)):
                missing.append(label)
        elif not candidate.get(field):
            missing.append(label)
    return " / ".join(missing)


def find_import_duplicate(candidate, existing_records):
    duplicate = find_import_duplicate_details(candidate, existing_records)
    return duplicate.get("label", "") if duplicate else ""


def find_import_duplicate_details(candidate, existing_records):
    candidate_doi = normalize_doi(candidate.get("doi")).casefold()
    candidate_title = normalize_title_for_match(candidate.get("title"))
    candidate_year = normalize_import_year(candidate.get("year"))
    doi_matches = []
    title_matches = []
    for record in existing_records:
        record_doi = normalize_doi(record.get("doi")).casefold()
        if candidate_doi and record_doi == candidate_doi:
            title = record.get("title") or "無題"
            doi_matches.append({
                "label": f"登録済みの可能性が高い: DOI一致: {title}",
                "match_type": "DOI",
                "confidence": "高",
                "existing_id": str(record.get("id") or ""),
                "existing_title": title,
                "existing_year": record.get("year") or "",
            })
            continue
        if candidate_doi and record_doi:
            continue
        if (
            candidate_title
            and candidate_title == normalize_title_for_match(record.get("title"))
            and candidate_year
            and candidate_year == normalize_import_year(record.get("year"))
        ):
            title = record.get("title") or "無題"
            title_matches.append({
                "label": f"登録済みかも: タイトル+年一致: {title}",
                "match_type": "タイトル+年",
                "confidence": "中",
                "existing_id": str(record.get("id") or ""),
                "existing_title": title,
                "existing_year": record.get("year") or "",
            })
    matches = doi_matches or title_matches
    if len(matches) > 1:
        return {
            "label": f"{matches[0]['match_type']}が{len(matches)}件一致。重複確認で整理してください。",
            "match_type": "複数候補", "confidence": "要確認", "existing_id": "",
        }
    return matches[0] if matches else {}


def create_imported_paper(candidate, user_id, tags_text="", pdf_file=None):
    normalized = normalize_import_candidate(candidate)
    pdf_path = upload_pdf_to_storage(supabase, pdf_file, user_id) if pdf_file else None
    next_order = get_next_display_order(supabase, user_id)
    created_paper = create_user_paper(
        supabase,
        user_id,
        normalized["title"],
        normalized["import_author_names"] or normalized["authors"],
        normalized["journal"],
        normalized["year"],
        normalized["doi"],
        normalized["url"],
        pdf_path,
        None,
        "未読",
        "",
        next_order,
        normalized["volume"],
        normalized["issue"],
        normalized["pages"],
        normalized["publisher"],
    )
    if tags_text:
        try:
            if created_paper.get("item_id"):
                save_tags_for_item(supabase, user_id, created_paper["item_id"], tags_text)
            else:
                save_tags_for_paper(supabase, user_id, created_paper["id"], tags_text)
        except Exception as error:
            raise paper_utils_module.PartialPaperCreation(created_paper, ["タグ"]) from error
    return created_paper


def update_existing_paper_from_import(existing_record, candidate, user_id, pdf_file=None):
    normalized = normalize_import_candidate(candidate)
    item_id = clean_optional_id(existing_record.get("item_id"))
    authors = normalized["authors"]
    files = {}
    if pdf_file and not has_attachment_path(existing_record.get("pdf_path")):
        files = stage_files(supabase, user_id, existing_record, pdf_file)
    update_paper_details(
        supabase, user_id, existing_record["id"],
        existing_record.get("status") or "未読",
        existing_record.get("notes") or "",
        normalized["url"] or normalize_url(existing_record.get("url")) or None,
        item_id=item_id,
        title=normalized["title"] or existing_record.get("title"),
        authors=(normalized["import_author_names"] or authors)
        if authors and authors != existing_record.get("authors") else None,
        journal=normalized["journal"] or existing_record.get("journal") or "",
        year=normalize_import_year(normalized["year"] or existing_record.get("year")) or None,
        doi=normalized["doi"] or normalize_doi(existing_record.get("doi")) or None,
        volume=normalized["volume"] or None, issue=normalized["issue"] or None,
        pages=normalized["pages"] or None, publisher=normalized["publisher"] or None,
        expected_version=existing_record.get("updated_at"), source="インポート", files=files,
    )


def import_widget_key(name):
    revision = st.session_state.get("import_revisions", {}).get(name, 0)
    return f"{name}_{revision}" if revision else name


def render_import_candidates(candidates, existing_records, key_prefix, pdf_files=None, *, source_key=None):
    normalized_candidates = [normalize_import_candidate(candidate) for candidate in candidates]
    lookup_state = import_state(get_current_user_id()) if key_prefix in ("import_doi", "import_pdf") else None
    if not normalized_candidates:
        import_state(get_current_user_id()).get("failures", {}).pop(key_prefix, None)
        if lookup_state:
            lookup_state["editors"].pop(key_prefix, None)
        st.write("インポート候補はありません。")
        return

    duplicate_details = [
        find_import_duplicate_details(candidate, existing_records)
        for candidate in normalized_candidates
    ]
    preview_rows = []
    for index, candidate in enumerate(normalized_candidates, start=1):
        duplicate = duplicate_details[index - 1]
        preview_rows.append(
            {
                "番号": index,
                "タイトル": candidate["title"],
                "著者": candidate["authors"],
                "雑誌": candidate["journal"],
                "年": candidate["year"],
                "DOI": candidate["doi"],
                "URL": candidate["url"],
                "巻": candidate["volume"],
                "号": candidate["issue"],
                "ページ": candidate["pages"],
                "出版社": candidate["publisher"],
                "不足項目": format_import_missing_fields(candidate),
                "取得状況": candidate.get("import_error") or "OK",
                "判定": duplicate.get("label", ""),
                "信頼度": duplicate.get("confidence", ""),
                "既存ID": duplicate.get("existing_id", ""),
                "重複時の処理": "スキップ" if duplicate else "追加",
            }
        )
    editor_key = import_widget_key(f"{key_prefix}_editor")
    if lookup_state:
        preview_rows = keep_preview_edits(lookup_state, key_prefix, candidates, preview_rows, editor_key)
    edited_rows = st.data_editor(
        pd.DataFrame(preview_rows),
        hide_index=True,
        width="stretch",
        disabled=["番号", "不足項目", "取得状況", "判定", "信頼度", "既存ID"],
        column_config={
            "重複時の処理": st.column_config.SelectboxColumn(
                "重複時の処理",
                options=["スキップ", "既存を更新", "別文献として追加", "追加"],
            )
        },
        key=editor_key,
    )
    duplicate_count = sum(1 for duplicate in duplicate_details if duplicate)
    if duplicate_count:
        st.warning(
            f"{duplicate_count}件に重複候補があります。スキップ、既存を更新、別文献として追加を選べます。"
        )
        compare_rows = []
        existing_by_id = {str(record.get("id")): record for record in existing_records}
        for row in preview_rows:
            existing = existing_by_id.get(str(row.get("既存ID") or ""))
            if not existing:
                continue
            compare_rows.append(
                {
                    "番号": row["番号"],
                    "既存タイトル": existing.get("title") or "",
                    "取込タイトル": row["タイトル"],
                    "既存DOI": normalize_doi(existing.get("doi")),
                    "取込DOI": row["DOI"],
                    "既存年": existing.get("year") or "",
                    "取込年": row["年"],
                }
            )
        if compare_rows:
            with st.expander("既存文献との差分を確認"):
                st.dataframe(pd.DataFrame(compare_rows), hide_index=True, width="stretch")

    import_tags = st.text_input(
        "インポート時に追加するタグ（任意・カンマ区切り）",
        key=import_widget_key(f"{key_prefix}_tags"),
    )
    owner = get_current_user_id()
    batches = import_state(owner).setdefault("failures", {})
    identity = batch_key(key_prefix, candidates)
    previous_key, failures = batches.get(key_prefix, (None, {}))
    retry = None
    if previous_key != identity:
        batches.pop(key_prefix, None)
    if previous_key == identity and failures:
        st.warning("保存できなかった行があります。登録状況を確認してから再試行してください。")
        st.dataframe([{"番号": i + 1, "タイトル": preview_rows[i]["タイトル"], "確認事項": reason}
                      for i, reason in failures.items()], hide_index=True, width="stretch")
        selected = st.multiselect("再試行する行番号", [i + 1 for i in failures],
                                  default=[i + 1 for i in failures], key=f"{key_prefix}_retry_rows_{identity}")
        if st.button("選んだ失敗行だけ再試行", key=f"{key_prefix}_retry_save", disabled=not selected):
            retry = {i - 1 for i in selected if i - 1 in failures}
    if st.button("選択内容でインポート", key=import_widget_key(f"{key_prefix}_apply")) or retry is not None:
        user_id = get_current_user_id()
        try:
            current_records = fetch_user_papers(supabase, user_id).data or []
            trashed = paper_utils_module.fetch_trashed_papers(
                supabase, user_id, columns="id,title,doi,year",
            )
        except Exception:
            logger.warning("Failed to recheck library and trash before import")
            st.error("ライブラリ・ゴミ箱との重複を確認できません。再読み込みしてからお試しください。")
            return
        result = apply_rows(
            user_id=user_id, rows=edited_rows.to_dict(orient="records"), originals=normalized_candidates,
            duplicates=duplicate_details, before=existing_records, current=current_records, trashed=trashed,
            tags=import_tags, files=pdf_files, retry=retry, match=find_import_duplicate_details,
            update=update_existing_paper_from_import, create=create_imported_paper,
        )
        if retry is not None:
            result.failed.update({i: reason for i, reason in failures.items() if i not in retry})
        batches[key_prefix] = (identity, result.failed)
        imported_count, updated_count = result.imported, result.updated
        skipped_count, failed_count = result.skipped, len(result.failed)
        partial_rows, trash_matches = result.partial, result.trash
        clear_library_caches()
        warnings = []
        if trash_matches:
            warnings.append(
                f"ゴミ箱と一致した{trash_matches}件は追加しませんでした。ゴミ箱から復元できます。"
            )
        if partial_rows:
            warnings.append(
                "文献は追加済みです。再登録せず、詳細で次の項目を確認してください：" + "、".join(partial_rows)
            )
        if failed_count:
            warnings.append("失敗した行は、再登録の前に一覧で登録状況を確認してください。")
        if warnings:
            st.session_state["post_action_warning"] = " ".join(warnings)
        # Leave other tabs, unused pasted text and any unfinished batch intact.
        if retry is None and source_key and not (skipped_count or failed_count or partial_rows) and (imported_count or updated_count):
            revisions = st.session_state.setdefault("import_revisions", {})
            for name in (source_key, f"{key_prefix}_tags", f"{key_prefix}_editor", f"{key_prefix}_apply"):
                revisions[name] = revisions.get(name, 0) + 1
        st.session_state["post_action_success"] = (
            f"インポート完了: 追加 {imported_count}件 / 更新 {updated_count}件 / "
            f"スキップ {skipped_count}件 / 失敗 {failed_count}件"
        )
        if key_prefix == "import_research" and not failed_count:
            st.session_state.pop("research_import", None)
            st.session_state["active_menu"] = "研究"
        return True
    return False


def fetch_url_metadata(url):
    normalized_url = normalize_url(url)
    if not normalized_url or not is_public_http_url(normalized_url):
        return None

    doi_from_url = extract_doi(normalized_url)
    if doi_from_url:
        doi_result = fetch_doi(doi_from_url)
        if doi_result:
            return (*doi_result, doi_from_url)

    try:
        response = fetch_public_url(normalized_url)
    except requests.RequestException:
        return None

    if response is None:
        return None

    parser = MetadataParser()
    html_text = response.text[:METADATA_FETCH_BYTES]
    parser.feed(html_text)
    meta = parser.meta

    doi_from_page = extract_doi(response.url) or extract_doi(html_text)
    if doi_from_page:
        doi_result = fetch_doi(doi_from_page)
        if doi_result:
            return (*doi_result, doi_from_page)

    def first(*keys):
        for key in keys:
            values = meta.get(key.lower())
            if values:
                return values[0]
        return ""

    title = first("citation_title", "dc.title", "og:title") or parser.page_title
    authors = ", ".join(meta.get("citation_author", [])) or first("author", "dc.creator")
    journal = first(
        "citation_journal_title",
        "citation_conference_title",
        "dc.source",
        "og:site_name",
    )
    year_text = first(
        "citation_publication_date",
        "citation_online_date",
        "citation_date",
        "dc.date",
        "article:published_time",
    )
    year_match = re.search(r"\d{4}", year_text or "")
    year = int(year_match.group(0)) if year_match else 0
    doi = first("citation_doi", "dc.identifier")
    doi = extract_doi(doi) or doi
    volume = first("citation_volume")
    issue = first("citation_issue")
    pages = paper_utils_module.normalize_publication_pages(first("citation_firstpage"))
    last_page = paper_utils_module.normalize_publication_pages(first("citation_lastpage"))
    if pages and last_page and pages != last_page:
        pages = f"{pages}-{last_page}"
    if not pages:
        pages = paper_utils_module.normalize_publication_pages(
            first("citation_article_number"), first("citation_elocation_id"),
        )
    publisher = first("citation_publisher", "dc.publisher")

    if not any([title, authors, journal, year, doi, volume, issue, pages, publisher]):
        return None

    return title, authors, journal, year, volume, issue, pages, publisher, doi


apply_app_shell_styles()

if "user_id" not in st.session_state:
    promote_url_fragment_to_query_params()

    reset_type = get_query_param("type")
    if reset_type == "recovery" or get_query_param("access_token"):
        show_password_update_form()
        st.stop()

    st.title("ログイン")

    auth_mode = st.radio("選択", ["ログイン", "新規登録", "パスワード再設定"])

    if auth_mode == "パスワード再設定":
        show_password_reset_request_form()
        st.stop()

    with st.form("auth_form"):
        email = st.text_input("メールアドレス")
        username = ""
        if auth_mode == "新規登録":
            username = st.text_input("ユーザー名")
        password = st.text_input("パスワード", type="password")
        submit_label = "登録" if auth_mode == "新規登録" else "ログイン"
        submitted = st.form_submit_button(submit_label)

    if auth_mode == "新規登録":
        if submitted:
            normalized_email = normalize_email(email)
            normalized_username = normalize_username(username)
            if not normalized_email or not normalized_username or not password:
                st.error("メールアドレス、ユーザー名、パスワードを入力してください。")
            elif len(password) < MIN_PASSWORD_LENGTH:
                st.error(f"パスワードは{MIN_PASSWORD_LENGTH}文字以上で入力してください。")
            else:
                try:
                    response = register_user(
                        supabase,
                        normalized_email,
                        password,
                        normalized_username,
                    )
                    if getattr(response, "session", None) and getattr(response, "user", None):
                        store_auth_session(response.session)
                        set_authenticated_user(supabase, response.user, normalized_username)
                        st.success("登録完了")
                        st.rerun()
                    else:
                        st.success("登録しました。メール確認後にログインしてください。")
                except Exception:
                    logger.exception("Failed to register user")
                    st.error("登録できませんでした。メールアドレスとパスワードを確認してください。")
    else:
        if submitted:
            normalized_email = normalize_email(email)
            if not normalized_email or not password:
                st.error("メールアドレスとパスワードを入力してください。")
            else:
                try:
                    response = login_user(supabase, normalized_email, password)
                    if getattr(response, "session", None) and getattr(response, "user", None):
                        store_auth_session(response.session)
                        set_authenticated_user(supabase, response.user)
                        st.success("ログイン成功")
                        st.rerun()
                    else:
                        st.error("ログイン情報を確認してください。")
                except Exception as error:
                    error_text = str(error)
                    if "Email not confirmed" in error_text:
                        st.error("メール確認がまだ完了していません。確認メールをご確認ください。")
                    else:
                        st.error("ログインできませんでした。メールアドレスとパスワードを確認してください。")

    st.stop()


# Reauthentication after expiry can reuse a session without passing through logout.
workspace_owner = st.session_state.get("_workspace_owner")
if workspace_owner and workspace_owner != get_current_user_id():
    clear_library_caches()
    auth = {key: st.session_state[key] for key in AUTH_SESSION_KEYS if key in st.session_state}
    st.session_state.clear()
    st.session_state.update(auth)
st.session_state["_workspace_owner"] = get_current_user_id()

st.sidebar.title("bunken")
post_action_success = st.session_state.pop("post_action_success", None)
if post_action_success:
    st.success(post_action_success)
post_action_warning = st.session_state.pop("post_action_warning", None)
if post_action_warning:
    st.warning(post_action_warning)
MENU_OPTIONS = [
    "追加",
    "検索",
    "一覧",
    "詳細",
    "PDF読書",
    "研究",
    "インポート",
    "タグ検索",
    "コレクション",
    "重複確認",
    "文書引用",
    "品質診断",
    "ゴミ箱",
]
requested_item = paper_utils_module.normalize_uuid_text(get_query_param("item"))
if requested_item:
    fetch_library_snapshot.clear()
    del st.query_params["item"]
    requested_page = get_query_param("pdf_page") or ""
    if "pdf_page" in st.query_params:
        del st.query_params["pdf_page"]
    st.session_state["active_menu"] = "詳細"
    st.session_state["detail_keyword"] = ""
    st.session_state["detail_status_filter"] = ""
    st.session_state["detail_attachment_filter"] = ""
    st.session_state["detail_collection_filter"] = "すべて"
    st.session_state["detail_section"] = "概要"
if st.session_state.get("active_menu") not in MENU_OPTIONS:
    st.session_state["active_menu"] = "追加"
menu = st.session_state["active_menu"]
restore_list_view(menu)
for menu_key in ("sidebar_view", "mobile_view"):
    if st.session_state.get(menu_key) != menu:
        st.session_state[menu_key] = menu
st.sidebar.selectbox("メニュー", MENU_OPTIONS, key="sidebar_view", on_change=change_view, args=("sidebar_view",))
with st.container(horizontal=True, vertical_alignment="center", key="mobile_switch"):
    st.html('<span class="bunken-panel-title">bunken</span>', width="content")
    st.selectbox("画面を切り替え", MENU_OPTIONS, key="mobile_view", label_visibility="collapsed",
                 on_change=change_view, args=("mobile_view",))
if menu != "インポート":
    clear_import_preview()
if menu != "研究":
    save_on_exit(get_current_user_id())
if menu != "追加":
    for key in ("last_added_paper", "add_match_review", "add_feedback"):
        st.session_state.pop(key, None)

render_chrome_extension_download_sidebar()
if st.sidebar.button("Wordアドインの設定", key="sidebar_word_setup", icon=":material/description:", width="stretch"):
    show_word_setup()
st.sidebar.divider()
st.sidebar.write(st.session_state.get("username") or "ログイン中")
if st.session_state.get("email"):
    st.sidebar.caption(st.session_state["email"])
if st.sidebar.button("ログアウト", icon=":material/logout:"):
    clear_library_caches()
    sign_out_user(supabase)
    st.session_state.clear()
    st.rerun()


if st.session_state.get("return_to_research") == menu:
    if st.button("研究に戻る", icon=":material/arrow_back:"):
        st.session_state.pop("research_import", None)
        st.session_state["active_menu"] = "研究"
        st.rerun()
else:
    st.session_state.pop("return_to_research", None)
    st.session_state.pop("research_import", None)

if menu == "研究":
    user_id = get_current_user_id()
    research_records = fetch_list_records_cached(user_id)
    render_research(
        supabase, user_id, research_records, open_paper=open_library_detail, open_pdf=open_library_pdf,
        filters=lambda: research_filters(user_id, research_records), refresh=lambda: clear_library_caches(keep_pages=True),
    )

elif menu == "ゴミ箱":
    render_trash(supabase, get_current_user_id(), clear_library_caches)

elif menu == "品質診断":
    user_id = get_current_user_id()
    st.header("書誌情報の品質診断")
    render_quality_report(
        fetch_list_records_cached(user_id), key_prefix=f"quality_{user_id}",
        open_paper=lambda record_id: open_library_detail(record_id, edit=True),
    )

elif menu == "追加":
    render_add_paper(
        supabase, get_current_user_id(), fetch_doi=fetch_doi, fetch_url=fetch_url_metadata,
        normalize_url=normalize_url, file_types=SUPPORTING_FILE_TYPES,
        get_collections=fetch_collections_cached, clear_caches=clear_library_caches, open_paper=open_library_detail,
    )

elif menu == "検索":
    user_id = get_current_user_id()
    keyword = st.text_input("キーワード", placeholder="例　鈴木 2024　または DOI のURL",
                            help="空白で区切るとすべての語を含む文献を検索します。").strip()
    col1, col2 = st.columns(2)
    with col1:
        year_from = st.number_input("開始年", min_value=0, value=0, step=1)
    with col2:
        year_to = st.number_input("終了年", min_value=0, value=0, step=1)

    status_filter = st.selectbox("ステータス", [""] + READING_STATUSES)
    attachment_filter = st.selectbox(
        "添付",
        ["", "PDFあり", "補足資料あり", "添付あり", "添付なし"],
    )

    if st.button("検索"):
        result = fetch_user_papers(
            supabase,
            user_id,
            columns=(
                "id, item_id, title, authors, journal, year, doi, url, volume, issue, "
                "pages, publisher, item_type, status, notes, pdf_path, "
                "supporting_path, display_order, updated_at"
            ),
        )
        papers = filter_papers(
            result.data or [],
            keyword=keyword,
            year_from=int(year_from) if year_from else None,
            year_to=int(year_to) if year_to else None,
            status=status_filter,
            attachment_filter=attachment_filter,
        )

        if not papers:
            st.write("見つかりません")
        else:
            st.write(f"{len(papers)}件見つかりました")
            tag_map = get_tag_map_for_papers(supabase, papers)
            citation_usage_map = get_citation_usage_map_for_display(user_id, papers)
            for paper in papers:
                with st.container():
                    render_paper_summary(
                        paper,
                        tag_map=tag_map,
                        citation_usage_map=citation_usage_map,
                    )
                    st.divider()


elif menu == "一覧":
    user_id = get_current_user_id()
    all_records, revision = fetch_library_snapshot(user_id)
    index = library_index(user_id, revision, all_records, has_missing_publication_metadata)
    tree, memberships = library_folders(user_id)
    collections = [tree.rows[k] for k in tree.paths]
    collection_label_by_id = tree.paths
    collection_id_by_label = {label: key for key, label in tree.paths.items()}
    with st.container(horizontal=True, vertical_alignment="center", key="library_heading"):
        st.subheader("文献一覧", width="content")
        library_summary = st.empty()
        if st.button("", icon=":material/refresh:", help="ライブラリを再読み込み", key="refresh_list"):
            clear_library_caches()
            st.rerun()

    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="library_filters"):
        with st.container(horizontal=True, vertical_alignment="center", gap=None, key="library_query"):
            keyword = st.text_input(
                "タイトル・著者・雑誌・年・DOI・メモで検索", key="list_keyword",
                placeholder="著者・年・タイトル・DOI・メモ", icon=":material/search:", label_visibility="collapsed",
            ).strip()
            st.button("", icon=":material/close:", help="検索語を消去", key="list_clear_keyword",
                      on_click=clear_keyword)
        filters = st.popover("絞り込み", icon=":material/tune:")
        show_search = st.toggle("全文検索", key="library_search_panel")
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="library_hints"):
        st.caption("空白で複数語を検索　例  鈴木 2024", width="content")
        render_search_keys()
    with filters:
        filter_col1, filter_col2 = st.columns(2)
        with filter_col1:
            status_filter = st.selectbox(
                "ステータス",
                [""] + READING_STATUSES,
                format_func=lambda value: value or "すべて", key="list_status_filter",
            )
        with filter_col2:
            attachment_filter = st.selectbox(
                "添付",
                ["", "PDFあり", "補足資料あり", "添付あり", "添付なし"],
                format_func=lambda value: value or "すべて", key="list_attachment_filter",
            )
        with filter_col1:
            selected_collection_label = st.selectbox(
                "コレクション",
                ["すべて"] + list(collection_id_by_label.keys()),
                key="list_collection_filter",
            )
        with filter_col2:
            smart_filter = st.selectbox(
                "スマート",
                ["", "DOIなし", "PDFなし", "PDFあり", "未読", "引用予定", "メタデータ不足"],
                format_func=lambda value: value or "すべて", key="list_smart_filter",
            )
    scoped_records = collection_scope(
        tree, memberships, all_records, selected_collection_label, "list"
    )
    with filters:
        scoped_tag_map = fetch_tag_map_cached(
            user_id, tuple((row["id"], row.get("item_id")) for row in all_records)
        )
        tag_counts = Counter(
            tag for record in scoped_records for tag in get_paper_tag_list(scoped_tag_map, record)
        )
        tag_options = sorted(tag_counts, key=str.casefold)
        selected_tag = st.selectbox(
            "タグ",
            ["すべて"] + tag_options,
            key="list_tag_filter",
        )

    filtered_records = filter_papers(
        scoped_records,
        keyword=keyword,
        search_index=index.text,
        status=status_filter,
        attachment_filter=attachment_filter,
    )
    if selected_tag != "すべて":
        filtered_records = [
            record
            for record in filtered_records
            if selected_tag in get_paper_tag_list(scoped_tag_map, record)
        ]
    if smart_filter == "DOIなし":
        filtered_records = [row for row in filtered_records if row["id"] in index.missing_doi]
    elif smart_filter in ("PDFなし", "PDFあり"):
        want_pdf = smart_filter == "PDFあり"
        filtered_records = [row for row in filtered_records if (row["id"] in index.with_pdf) == want_pdf]
    elif smart_filter in ("未読", "引用予定"):
        filtered_records = [row for row in filtered_records if row.get("status") == smart_filter]
    elif smart_filter == "メタデータ不足":
        filtered_records = [row for row in filtered_records if row["id"] in index.incomplete]
    if show_search:
        with st.container():
            render_library_search(
                supabase, user_id, filtered_records, open_paper=open_library_detail,
                open_pdf=open_library_pdf,
            )
    active_filters = [
        value for value in (status_filter, attachment_filter, selected_collection_label, smart_filter, selected_tag)
        if value and value != "すべて"
    ]
    if active_filters:
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key="list_active_filters"):
            st.text(" ・ ".join(active_filters), width="content")
            st.button("すべて解除", key="list_reset_filters", icon=":material/filter_alt_off:",
                      help="検索語と絞り込み条件を解除", on_click=reset_list_filters)
    # Only sort the display keys. Pandas may coerce missing IDs/URLs in the
    # other columns to NaN, which is truthy and collides across legacy controls.
    df = pd.DataFrame(filtered_records, columns=["id", "display_order", "year", "title", "status"])
    missing_dois = sum(record["id"] in index.missing_doi for record in filtered_records)
    missing_pdfs = sum(record["id"] not in index.with_pdf for record in filtered_records)
    library_summary.caption(
        f"{len(filtered_records)} / {len(all_records)} 件　DOIなし {missing_dois}　PDFなし {missing_pdfs}"
    )
    toolbar = st.container(horizontal=True, vertical_alignment="center", gap="small", key="library_toolbar")
    with toolbar:
        st.session_state.setdefault("list_view_mode", "3ペイン")
        list_view_mode = st.segmented_control(
            "表示形式", ["カード", "3ペイン"],
            key="list_view_mode", label_visibility="collapsed", required=True,
        )
        sort_option = st.selectbox(
            "並び替え", ["新着順", "登録の古い順", *SORT_OPTIONS[1:]],
            label_visibility="collapsed", key="list_sort", width=175,
        )
    added_oldest_first = sort_option == "登録の古い順"
    if sort_option in ("新着順", "登録の古い順"):
        sort_option = "追加順"
    df = sort_papers_dataframe(df, sort_option, added_oldest_first=added_oldest_first)

    if not filtered_records:
        st.session_state["list_bulk_selection"] = []
    if not all_records:
        st.write("データがありません")
    elif df.empty:
        st.info("該当する文献はありません。検索語を減らすか、絞り込み条件を解除してください。")
    else:
        original_by_id = {row["id"]: row for row in filtered_records}
        records = [
            dict(original_by_id[key], ref_no=number)
            for number, key in enumerate(df["id"], start=1)
        ]
        tag_map = scoped_tag_map

        missing_doi_records = [record for record in records if record["id"] in index.missing_doi]
        doi_metadata_records = [
            record for record in records
            if record["id"] in index.incomplete and clean_optional_id(record.get("item_id"))
        ]
        tools_panel = st.expander("一括操作・出力・書誌補完", key="list_tools", on_change="rerun")
        with tools_panel.container(horizontal=True, vertical_alignment="center", gap="small"):
            export_panel = st.popover("エクスポート", key="list_export", on_change="rerun", icon=":material/download:")
            doi_popover = st.popover(
                f"DOI取得 ({len(missing_doi_records)})",
                key="list_missing_doi" if missing_doi_records else "list_no_missing_doi",
            )
            metadata_popover = st.popover(
                f"メタデータ補完 ({len(doi_metadata_records)})", key="list_metadata", on_change="rerun",
            )
        if export_panel.open:
            with export_panel:
                render_checked_exports(records, key_prefix=f"{user_id}_list")
        bulk_options = {str(record["id"]): record for record in records}
        # Retain the filtered selection when the picker is unmounted. Thousands
        # of formatted titles need not be sent to a closed expander on each key.
        previous_ids = st.session_state.get("list_bulk_selection", [])
        selected_bulk_ids = [key for key in previous_ids if key in bulk_options]
        if not tools_panel.open or selected_bulk_ids != previous_ids:
            st.session_state["list_bulk_selection"] = selected_bulk_ids
        with tools_panel:
            if tools_panel.open:
                bulk_label_by_id = {
                    key: f"[{record['ref_no']}] {record.get('title') or '無題'} ({record.get('year') or '-'})"
                    for key, record in bulk_options.items()
                }
                selected_bulk_ids = st.multiselect(
                    "対象文献", list(bulk_options), format_func=bulk_label_by_id.get,
                    key="list_bulk_selection", placeholder="文献を選択",
                )
            selected_bulk_records = [bulk_options[i] for i in selected_bulk_ids if i in bulk_options]
            st.caption(f"{len(selected_bulk_records)}件を選択中")

            bulk_tab1, bulk_tab2, bulk_tab3, bulk_tab_pdf, bulk_tab4 = st.tabs(
                ["タグ", "コレクション", "ステータス", "PDF", "エクスポート"]
            )
            with bulk_tab1:
                bulk_tags = st.text_input(
                    "追加するタグ（カンマ区切り）",
                    key="list_bulk_tags",
                )
                if st.button("選択文献にタグを追加", key="apply_bulk_tags"):
                    if not selected_bulk_records:
                        st.error("対象文献を選択してください。")
                    elif not paper_utils_module.normalize_tag_input(bulk_tags):
                        st.error("追加するタグを入力してください。")
                    else:
                        def add_bulk_tags(record):
                            item_id = clean_optional_id(record.get("item_id"))
                            if item_id:
                                save_tags_for_item(supabase, user_id, item_id, bulk_tags)
                            else:
                                save_tags_for_paper(supabase, user_id, record["id"], bulk_tags)

                        run_bulk_action(selected_bulk_records, add_bulk_tags, "タグの追加")

            with bulk_tab2:
                bulk_collection_labels = st.multiselect(
                    "追加先コレクション",
                    list(collection_id_by_label.keys()),
                    key="list_bulk_collections",
                )
                if st.button("選択文献をコレクションに追加", key="apply_bulk_collections"):
                    if not selected_bulk_records:
                        st.error("対象文献を選択してください。")
                    elif not bulk_collection_labels:
                        st.error("追加先コレクションを選択してください。")
                    else:
                        collection_ids_to_add = {
                            collection_id_by_label[label]
                            for label in bulk_collection_labels
                        }
                        run_bulk_action(
                            selected_bulk_records,
                            lambda record: set_paper_collections(
                                supabase, record["id"], collection_ids_to_add,
                                item_id=clean_optional_id(record.get("item_id")), add_only=True,
                            ),
                            "コレクションへの追加",
                        )

            with bulk_tab3:
                bulk_status = st.selectbox(
                    "変更後ステータス",
                    READING_STATUSES,
                    key="list_bulk_status",
                )
                if st.button("選択文献のステータスを変更", key="apply_bulk_status"):
                    if not selected_bulk_records:
                        st.error("対象文献を選択してください。")
                    else:
                        run_bulk_action(
                            selected_bulk_records,
                            lambda record: paper_utils_module.update_reading_status(
                                supabase, user_id, record, bulk_status
                            ),
                            "ステータスの変更",
                        )

            with bulk_tab_pdf:
                pdf_scope = st.radio(
                    "対象",
                    ["選択中", "現在の表示", "タグ"],
                    horizontal=True,
                    key="bulk_pdf_scope",
                )
                selected_pdf_tag = None
                if pdf_scope == "選択中":
                    pdf_targets = selected_bulk_records
                    pdf_suffix = "selected"
                    if not selected_bulk_records:
                        st.caption("文献を選択すると、その文献だけをPDF ZIPにできます。")
                elif pdf_scope == "タグ":
                    available_pdf_tags = sorted(
                        {tag for record in records for tag in get_paper_tag_list(tag_map, record)},
                        key=str.casefold,
                    )
                    selected_pdf_tag = st.selectbox(
                        "タグ",
                        available_pdf_tags,
                        key="bulk_pdf_tag",
                        disabled=not available_pdf_tags,
                    )
                    pdf_targets = [
                        record
                        for record in records
                        if selected_pdf_tag
                        and selected_pdf_tag in get_paper_tag_list(tag_map, record)
                    ]
                    safe_tag = re.sub(r"[^A-Za-z0-9._-]+", "-", selected_pdf_tag or "tag").strip("-")
                    pdf_suffix = f"tag-{safe_tag or 'tag'}"
                else:
                    pdf_targets = records
                    pdf_suffix = "filtered"
                    st.caption("現在の検索・絞り込み結果を対象にします。")

                pdf_targets_with_file = [
                    record
                    for record in pdf_targets
                    if has_attachment_path(record.get("pdf_path"))
                ]
                st.caption(
                    f"対象 {len(pdf_targets)}件 / PDFあり {len(pdf_targets_with_file)}件"
                )

                pdf_signature = tuple(
                    (str(record.get("id")), str(record.get("pdf_path")))
                    for record in pdf_targets_with_file
                )
                prepare_col, download_col = st.columns([1, 1])
                with prepare_col:
                    if st.button(
                        "PDF ZIPを準備",
                        key="prepare_bulk_pdf_zip",
                        disabled=not pdf_targets_with_file,
                        use_container_width=True,
                    ):
                        with st.spinner("PDFをまとめています..."):
                            try:
                                pdf_zip_result = build_pdf_download_zip(
                                    supabase,
                                    pdf_targets_with_file,
                                )
                            except Exception:
                                logger.exception("Failed to build bulk PDF ZIP")
                                st.error("PDFをまとめられませんでした。対象文献を確認して、もう一度お試しください。")
                            else:
                                st.session_state["bulk_pdf_zip_result"] = pdf_zip_result
                                st.session_state["bulk_pdf_zip_signature"] = pdf_signature
                                st.session_state["bulk_pdf_zip_suffix"] = pdf_suffix
                                if pdf_zip_result["count"]:
                                    st.success(f"{pdf_zip_result['count']}件のPDFをまとめました。")
                                    if pdf_zip_result["limit_reached"]:
                                        limit_mb = pdf_zip_result["max_total_bytes"] // (1024 * 1024)
                                        st.warning(
                                            f"ZIPは{limit_mb} MBまでです。残りのPDFは対象を分けて準備してください。"
                                        )
                                else:
                                    st.warning("ダウンロードできるPDFがありませんでした。")

                prepared_zip = st.session_state.get("bulk_pdf_zip_result")
                prepared_signature = st.session_state.get("bulk_pdf_zip_signature")
                prepared_suffix = st.session_state.get("bulk_pdf_zip_suffix", "pdfs")
                if prepared_zip and prepared_signature == pdf_signature:
                    with download_col:
                        st.download_button(
                            "ZIPをダウンロード",
                            data=prepared_zip["bytes"],
                            file_name=f"bunken-pdfs-{prepared_suffix}.zip",
                            mime="application/zip",
                            key="download_bulk_pdf_zip",
                            disabled=prepared_zip["count"] == 0,
                            use_container_width=True,
                        )
                    if prepared_zip["failed"]:
                        st.caption(
                            f"{len(prepared_zip['failed'])}件はPDFを取得できませんでした。"
                        )
                elif st.session_state.get("bulk_pdf_zip_result"):
                    st.caption("対象が変わりました。もう一度PDF ZIPを準備してください。")

            with bulk_tab4:
                if selected_bulk_records and tools_panel.open:
                    render_checked_exports(selected_bulk_records, key_prefix=f"{user_id}_bulk")
                else:
                    st.caption("対象文献を選択してください。全件の出力は一覧のエクスポートから行えます。")

        if len(selected_bulk_records) >= 2:
            with toolbar:
                st.button(
                    f"論文比較 ({len(selected_bulk_records)})", icon=":material/compare_arrows:",
                    key="compare_selection", disabled=len(selected_bulk_records) > MAX_PAPERS,
                    help=f"最大{MAX_PAPERS}件まで比較できます。",
                    on_click=compare_selection, args=(user_id, selected_bulk_records),
                )

        with doi_popover:
            refresh_candidate_scope("missing_doi_candidates", missing_doi_records)
            st.caption(
                "Crossrefでタイトル検索し、タイトル一致または年一致の強い候補だけを表示します。"
                "適用時も空のDOIだけを埋め、既存のDOIは上書きしません。"
            )
            if st.button("候補を検索", key="preview_missing_doi_candidates"):
                st.session_state.pop("apply_missing_doi_confirm", None)
                with st.spinner("Crossrefで候補を検索しています..."):
                    st.session_state["missing_doi_candidates"] = build_missing_doi_candidates(
                        missing_doi_records
                    )

            candidates = st.session_state.get("missing_doi_candidates", [])
            missing_doi_searched = "missing_doi_candidates" in st.session_state
            if candidates:
                st.write(f"{len(candidates)}件の候補が見つかりました。")
                for item in candidates:
                    paper = item["paper"]
                    candidate = item["candidate"]
                    st.write(
                        f"- {paper.get('title') or '無題'} "
                        f"→ DOI: {candidate.get('doi')} "
                        f"({candidate.get('journal') or '-'}, {candidate.get('year') or '-'})"
                    )

                apply_confirm = st.checkbox(
                    "候補を確認しました。空欄のDOIと不足している巻・号・ページ・出版社を更新します。",
                    key="apply_missing_doi_confirm",
                )
                if st.button("確認して適用", key="apply_missing_doi_candidates"):
                    if not apply_confirm:
                        st.error("適用するには確認チェックを入れてください。")
                    else:
                        apply_publication_candidates(candidates, include_doi=True)
            elif missing_doi_searched and missing_doi_records:
                st.info(
                    "Crossrefで適用できるDOI候補は見つかりませんでした。"
                    "タイトルや年を確認してから再検索してください。"
                )
            elif missing_doi_records:
                st.write("候補検索を実行してください。")
            else:
                st.write("DOI未入力の文献はありません。")

        with metadata_popover:
            refresh_candidate_scope("doi_metadata_candidates", doi_metadata_records)
            if st.button("DOIから書誌情報を更新", key="review_full_bibliography", use_container_width=True):
                render_bibliography_review(supabase, user_id, all_records, clear_library_caches)
            st.divider()
            st.caption(
                "既にDOIがある文献について、Crossrefから巻・号・ページ・出版社を取得します。"
                "既に入力済みの値は上書きしません。"
            )
            metadata_gap_rows = build_metadata_gap_rows(doi_metadata_records) if metadata_popover.open else []
            if metadata_gap_rows:
                st.dataframe(metadata_gap_rows, hide_index=True, use_container_width=True)
                st.download_button(
                    "不足リストCSV",
                    data=pd.DataFrame(metadata_gap_rows).to_csv(index=False).encode("utf-8-sig"),
                    file_name="metadata-gaps.csv",
                    mime="text/csv",
                    key="download_metadata_gaps",
                    use_container_width=True,
                )
            if st.button("不足メタデータ候補を検索", key="preview_doi_metadata_candidates"):
                st.session_state.pop("apply_doi_metadata_confirm", None)
                with st.spinner("CrossrefでDOIメタデータを取得しています..."):
                    st.session_state["doi_metadata_candidates"] = build_existing_doi_metadata_candidates(
                        doi_metadata_records
                    )

            metadata_candidates = st.session_state.get("doi_metadata_candidates", [])
            metadata_searched = "doi_metadata_candidates" in st.session_state
            if metadata_candidates:
                st.write(f"{len(metadata_candidates)}件の補完候補が見つかりました。")
                for item in metadata_candidates:
                    paper = item["paper"]
                    candidate = item["candidate"]
                    values = [
                        f"{label}: {candidate.get(field)}"
                        for label, field in (
                            ("巻", "volume"),
                            ("号", "issue"),
                            ("ページ / 論文番号", "pages"),
                            ("出版社", "publisher"),
                        )
                        if clean_display_text(candidate.get(field)) and not clean_display_text(paper.get(field))
                    ]
                    st.write(f"- {paper.get('title') or '無題'} → " + " / ".join(values))

                metadata_confirm = st.checkbox(
                    "候補を確認しました。空欄の巻・号・ページ・出版社だけを補完します。",
                    key="apply_doi_metadata_confirm",
                )
                if st.button("確認して補完", key="apply_doi_metadata_candidates"):
                    if not metadata_confirm:
                        st.error("適用するには確認チェックを入れてください。")
                    else:
                        apply_publication_candidates(metadata_candidates, include_doi=False)
            elif metadata_searched and doi_metadata_records:
                st.info(
                    "Crossrefで補完できる巻・号・ページ・出版社は見つかりませんでした。"
                    "この場合、件数は不足メタデータとして残ります。右ペインの編集タブ、または詳細画面から手入力できます。"
                )
            elif doi_metadata_records:
                st.write("候補検索を実行してください。")
            else:
                st.write("DOIメタデータが不足している正規化文献はありません。")

        if list_view_mode == "3ペイン":
            pane_col1, pane_col2, pane_col3 = st.columns([1.05, 1.75, 2.35])
            with pane_col1:
                render_section_header("ライブラリ", f"表示中: {len(records)}件")
                st.button(
                    f"全ライブラリ ({len(all_records)})",
                    key="list_pane_all_library", width="stretch", on_click=reset_list_filters,
                )

                pane_collection_counts = visible_counts(all_records, memberships)
                for collection in collections:
                    collection_label = collection_label_by_id.get(collection["id"])
                    if not collection_label:
                        continue
                    count = pane_collection_counts.get(collection["id"], 0)
                    selected_prefix = "● " if selected_collection_label == collection_label else ""
                    if st.button(
                        f"{selected_prefix}{collection_label} ({count})",
                        key=f"list_pane_collection_{collection['id']}",
                        use_container_width=True,
                        on_click=set_list_filters,
                        kwargs={
                            "collection_label": collection_label,
                            "tag_label": "すべて",
                        },
                    ):
                        st.rerun()

                st.divider()
                render_section_header("スマートフィルタ")
                scoped_ids = {row["id"] for row in scoped_records}
                pdf_count = len(scoped_ids & index.with_pdf)
                statuses = Counter(row.get("status") for row in scoped_records)
                smart_filter_options = [
                    ("", "すべて", len(scoped_records)),
                    ("DOIなし", "DOIなし", len(scoped_ids & index.missing_doi)),
                    ("PDFなし", "PDFなし", len(scoped_records) - pdf_count),
                    ("PDFあり", "PDFあり", pdf_count),
                    ("未読", "未読", statuses["未読"]),
                    ("引用予定", "引用予定", statuses["引用予定"]),
                    ("メタデータ不足", "メタデータ不足", len(scoped_ids & index.incomplete)),
                ]
                for filter_value, filter_label, count in smart_filter_options:
                    selected_prefix = "● " if smart_filter == filter_value else ""
                    if st.button(
                        f"{selected_prefix}{filter_label} ({count})",
                        key=f"list_pane_smart_{filter_value or 'all'}",
                        use_container_width=True,
                        on_click=set_list_filters,
                        kwargs={"smart_filter": filter_value},
                    ):
                        st.rerun()

                if tag_options:
                    st.divider()
                    render_section_header("タグ")
                    if st.button(
                        "タグ指定を解除",
                        key="list_pane_tag_all",
                        use_container_width=True,
                        on_click=set_list_filters,
                        kwargs={"tag_label": "すべて"},
                    ):
                        st.rerun()
                    for tag in tag_options[:20]:
                        tag_count = tag_counts[tag]
                        selected_prefix = "● " if selected_tag == tag else ""
                        if st.button(
                            f"{selected_prefix}{tag} ({tag_count})",
                            key=f"list_pane_tag_{tag}",
                            use_container_width=True,
                            on_click=set_list_filters,
                            kwargs={"tag_label": tag},
                        ):
                            st.rerun()
                if selected_tag != "すべて":
                    st.caption(f"タグ: {selected_tag}")
                if smart_filter:
                    st.caption(f"スマート: {smart_filter}")

            paper_by_id = {str(record["id"]): record for record in records}
            paper_ids = list(paper_by_id.keys())
            selected_list_paper_id = st.session_state.get("list_selected_paper_id")
            if selected_list_paper_id not in paper_by_id:
                selected_list_paper_id = str(records[0]["id"])
            selected_list_index = paper_ids.index(selected_list_paper_id)

            with pane_col2:
                if selected_bulk_records:
                    st.caption(f"一括操作の対象　{len(selected_bulk_records)}件")
                with st.container(horizontal=True, vertical_alignment="center", key="pane_navigation"):
                    st.html('<a id="bunken-jump-list" class="bunken-jump" href="#bunken-jump-detail" target="_self">詳細へ ↓</a>',
                            width="content")
                    st.button(
                        "", icon=":material/chevron_left:", help="前の文献",
                        key="list_pane_prev_paper", disabled=selected_list_index <= 0,
                        on_click=open_list_paper, args=(paper_ids[max(0, selected_list_index - 1)],),
                    )
                    st.caption(f"{selected_list_index + 1} / {len(paper_ids)}", width="content")
                    st.button(
                        "", icon=":material/chevron_right:", help="次の文献",
                        key="list_pane_next_paper", disabled=selected_list_index >= len(paper_ids) - 1,
                        on_click=open_list_paper, args=(paper_ids[min(len(paper_ids) - 1, selected_list_index + 1)],),
                    )
                page_size = 40
                page_start = selected_list_index // page_size * page_size
                if len(records) > page_size:
                    st.session_state["list_pane_page"] = page_start
                    st.selectbox(
                        "表示範囲", range(0, len(records), page_size), label_visibility="collapsed",
                        format_func=lambda start: f"{start + 1}〜{min(len(records), start + page_size)} 件",
                        key="list_pane_page", on_change=jump_to_paper_page, args=(paper_ids,),
                    )
                with st.container(height=680, border=False, gap="small", key="pane_records"):
                    for record in records[page_start:page_start + page_size]:
                        record_id = str(record["id"])
                        is_selected = record_id == selected_list_paper_id
                        status = record.get("status") or "未設定"
                        missing_metadata_text = format_missing_publication_metadata(record)

                        marker_html_parts = []
                        if has_attachment_path(record.get("pdf_path")):
                            marker_html_parts.append(make_status_pill("PDFあり", "accent"))
                        else:
                            marker_html_parts.append(make_status_pill("PDFなし", "danger"))
                        if normalize_doi(record.get("doi")):
                            marker_html_parts.append(make_status_pill("DOI", "accent"))
                        else:
                            marker_html_parts.append(make_status_pill("DOIなし", "danger"))
                        if missing_metadata_text:
                            marker_html_parts.append(make_status_pill("補完待ち", "warning"))
                        with st.container(key=f"libcard_{record_id}", gap=None):
                            render_compact_paper_card(record, is_selected, "".join(marker_html_parts))
                            # Keep titles as literal text in the accessible button name.
                            card_title = str(record.get("title") or "無題").replace("`", "｀")
                            st.button(
                                f"文献 {record['ref_no']} を開く　`{card_title}`",
                                key=f"list_pane_open_card_{record_id}",
                                on_click=open_list_paper, args=(record_id,),
                            )
                        bulk_selected = record_id in selected_bulk_ids
                        st.button(
                            "選択中" if bulk_selected else "選択",
                            icon=":material/check_box:" if bulk_selected else ":material/check_box_outline_blank:",
                            key=f"list_pane_bulk_select_{record_id}",
                            type="primary" if bulk_selected else "tertiary",
                            on_click=toggle_bulk_selection, args=(record_id,),
                        )

            selected_list_paper = paper_by_id[selected_list_paper_id]
            selected_citation_usage_map = get_citation_usage_map_for_display(user_id, all_records)
            with pane_col3:
                with st.container(horizontal=True, vertical_alignment="center", key="pane_detail_heading"):
                    st.text("文献詳細", width="content")
                    st.html('<a id="bunken-jump-detail" class="bunken-jump" href="#bunken-jump-list" target="_self">↑ 一覧へ</a>',
                            width="content")
                    selected_status = selected_list_paper.get("status")
                    status_options = READING_STATUSES if selected_status in READING_STATUSES else ["未設定", *READING_STATUSES]
                    status_key = f"pane_status_{selected_list_paper_id}_{selected_list_paper.get('updated_at')}"
                    st.selectbox(
                        "読書ステータス", status_options,
                        index=status_options.index(selected_status) if selected_status in READING_STATUSES else 0,
                        label_visibility="collapsed", width=150, key=status_key,
                        on_change=change_pane_status, args=(user_id, selected_list_paper, status_key),
                    )
                quick_tabs = st.tabs(
                    ["概要", "PDF", "読書", "タグ", "引用", "Word", "編集"],
                    key="list_pane_section", on_change="rerun",
                )
                with quick_tabs[0]:
                    if quick_tabs[0].open:
                        render_paper_summary(
                            selected_list_paper,
                            tag_map=tag_map,
                            citation_usage_map=selected_citation_usage_map,
                        )
                        st.button(
                            "詳細を開く", key=f"list_pane_open_detail_{selected_list_paper['id']}",
                            icon=":material/open_in_full:",
                            on_click=select_library_detail, args=(selected_list_paper["id"],),
                        )
                with quick_tabs[1]:
                    if quick_tabs[1].open:
                        render_paper_pdf_preview(
                            selected_list_paper,
                            key_prefix="list_pane",
                            user_id=user_id,
                        )
                with quick_tabs[2]:
                    if quick_tabs[2].open:
                        render_pdf_annotation_summary(
                            selected_list_paper,
                            user_id,
                            key_prefix="list_pane_annotations",
                        )
                        render_reading_workflow(
                            selected_list_paper,
                            user_id,
                            key_prefix="list_pane_reading",
                        )
                with quick_tabs[3]:
                    if quick_tabs[3].open:
                        render_paper_tag_editor(
                            selected_list_paper,
                            user_id,
                            tag_map,
                            key_prefix="list_pane",
                        )
                with quick_tabs[4]:
                    if quick_tabs[4].open:
                        citation_style_label, citation_style = render_csl_style_selector(
                            f"list_pane_citation_style_{selected_list_paper['id']}",
                        )
                        citation_text = make_word_citation(
                            selected_list_paper,
                            style=citation_style,
                        )
                        st.caption(f"CSL: {citation_style_label}")
                        st.code(citation_text)
                        render_checked_exports([selected_list_paper], key_prefix=f"{user_id}_pane")
                with quick_tabs[5]:
                    if quick_tabs[5].open:
                        usage_entries = get_paper_usage_entries(
                            selected_citation_usage_map,
                            selected_list_paper,
                        )
                        if not usage_entries:
                            st.write("この文献は同期済みWord文書ではまだ使われていません。")
                        else:
                            for entry in usage_entries:
                                st.markdown(f"**{entry.get('document_title') or '無題'}**")
                                if entry.get("citation_text"):
                                    st.write(entry["citation_text"])
                                if entry.get("context_text"):
                                    st.info(entry["context_text"])
                                if entry.get("updated_at"):
                                    st.caption(f"更新: {entry['updated_at']}")
                with quick_tabs[6]:
                    if quick_tabs[6].open:
                        render_paper_edit_form(
                            selected_list_paper,
                            user_id,
                            collections=collections,
                            collection_label_by_id=collection_label_by_id,
                            collection_id_by_label=collection_id_by_label,
                            key_prefix="list_pane_edit",
                        )
                        render_paper_delete_control(
                            selected_list_paper,
                            user_id,
                            key_prefix="list_pane_edit",
                        )
            st.stop()

        page_records = card_page(records, (
            keyword, status_filter, attachment_filter, selected_collection_label, smart_filter, selected_tag,
            sort_option, added_oldest_first,
        ))
        citation_usage_map = get_citation_usage_map_for_display(user_id, page_records)
        for row_dict in page_records:
            item_id = clean_optional_id(row_dict.get("item_id"))
            pdf_path = row_dict.get("pdf_path")
            signed_url = attachment_link(user_id, pdf_path)
            supporting_path = row_dict.get("supporting_path")
            supporting_url = attachment_link(user_id, supporting_path)
            paper_url = normalize_url(row_dict.get("url"))

            with st.container():
                st.markdown(f"### [{row_dict['ref_no']}] {row_dict['title']}")
                st.write(f"著者: {row_dict['authors']}")
                st.write(f"雑誌: {row_dict['journal']} ({row_dict['year']})")
                display_doi = normalize_doi(row_dict.get("doi"))
                if display_doi:
                    st.write(f"DOI: {display_doi}")
                missing_metadata_text = format_missing_publication_metadata(row_dict)
                if missing_metadata_text:
                    st.caption(f"不足メタデータ: {missing_metadata_text}")

                if row_dict.get("status"):
                    st.write(f"ステータス: {row_dict['status']}")

                if row_dict.get("notes"):
                    notes_parts = split_structured_notes(row_dict.get("notes"))
                    if notes_parts["base"]:
                        st.write("メモ:")
                        render_multiline_text(notes_parts["base"])
                    if notes_parts["reading"]:
                        st.write("読書メモ:")
                        render_multiline_text(notes_parts["reading"])
                    if notes_parts["citation"]:
                        st.write("引用予定メモ:")
                        render_multiline_text(notes_parts["citation"])

                show_attachment_state(row_dict, signed_url, supporting_url)

                tags_list = get_paper_tag_list(tag_map, row_dict)
                if tags_list:
                    st.write("タグ:", ", ".join(tags_list))

                usage_entries = get_paper_usage_entries(citation_usage_map, row_dict)
                if usage_entries:
                    with st.expander(f"Word引用 ({len(usage_entries)}件)"):
                        for entry in usage_entries:
                            heading = entry.get("document_title") or "無題"
                            if entry.get("citation_text"):
                                heading += f" / {entry['citation_text']}"
                            st.markdown(f"**{heading}**")
                            if entry.get("context_text"):
                                st.write(entry["context_text"])
                            details = []
                            if entry.get("reference_number"):
                                details.append(f"参考文献番号: {entry['reference_number']}")
                            if entry.get("locator"):
                                details.append(f"位置: {entry['locator']}")
                            if entry.get("updated_at"):
                                details.append(f"更新: {entry['updated_at']}")
                            if details:
                                st.caption(" / ".join(details))

                with st.container(horizontal=True, gap="small"):
                    st.button("詳細", key=f"detail_{row_dict['id']}",
                              on_click=select_library_detail, args=(row_dict["id"],))
                    show_citation = st.button("引用", key=f"cite_{row_dict['id']}")
                    if signed_url:
                        st.link_button("PDF", signed_url, key=f"card_pdf_{row_dict['id']}")
                    if supporting_url:
                        st.link_button("資料", supporting_url, key=f"card_support_{row_dict['id']}")
                    if paper_url:
                        st.link_button("Web", paper_url, key=f"card_web_{row_dict['id']}")
                if show_citation:
                    st.code(make_word_citation(row_dict, style="APA"))

                with st.expander("並び順"):
                    order_col1, order_col2 = st.columns(2)
                    with order_col1:
                        if st.button("上へ", key=f"up_{row_dict['id']}", use_container_width=True):
                            move_paper(
                                supabase,
                                user_id,
                                row_dict["id"],
                                row_dict["display_order"],
                                "up",
                                item_id=item_id,
                            )
                            clear_library_caches()
                            st.rerun()
                    with order_col2:
                        if st.button("下へ", key=f"down_{row_dict['id']}", use_container_width=True):
                            move_paper(
                                supabase,
                                user_id,
                                row_dict["id"],
                                row_dict["display_order"],
                                "down",
                                item_id=item_id,
                            )
                            clear_library_caches()
                            st.rerun()

                with st.expander("編集", key=f"card_edit_{row_dict['id']}", on_change="rerun") as edit_panel:
                    if edit_panel.open:
                        render_paper_edit_form(
                            row_dict,
                            user_id,
                            collections=collections,
                            collection_label_by_id=collection_label_by_id,
                            collection_id_by_label=collection_id_by_label,
                            key_prefix="list",
                        )
                render_paper_delete_control(row_dict, user_id, key_prefix="list_card")
                st.divider()


elif menu == "詳細":
    user_id = get_current_user_id()
    st.header("文献詳細")

    try:
        papers = fetch_list_records_cached(user_id)
    except Exception:
        logger.exception("Failed to fetch papers for detail view")
        st.error("文献の取得に失敗しました。")
        st.stop()

    requested_detail = st.session_state.pop("requested_detail", None)
    if requested_detail and not any(str(p["id"]) == requested_detail for p in papers):
        st.warning("指定の文献が見つかりません。ライブラリを再読み込みしてください。")
        st.stop()
    if requested_item:
        match = next((p for p in papers if str(p.get("item_id")) == requested_item), None)
        if not match:
            st.warning("指定の文献が見つかりません。ログイン中のアカウントをご確認ください。")
            st.stop()
        if re.fullmatch(r"[1-9][0-9]{0,4}", requested_page):
            if has_attachment_path(match.get("pdf_path")):
                open_library_pdf(match["id"], int(requested_page))
            else:
                st.info("PDFが未添付のため文献詳細を表示しています。")
        st.session_state["detail_selected_paper_id"] = str(match["id"])

    if not papers:
        st.write("文献がありません。")
    else:
        tree, memberships = library_folders(user_id)
        collections = [tree.rows[k] for k in tree.paths]
        collection_label_by_id = tree.paths
        collection_id_by_label = {label: key for key, label in tree.paths.items()}

        keyword = st.text_input("タイトル・著者・DOIで絞り込み", key="detail_keyword").strip()
        filter_col1, filter_col2, filter_col3 = st.columns(3)
        with filter_col1:
            status_filter = st.selectbox(
                "ステータス",
                [""] + READING_STATUSES,
                key="detail_status_filter",
            )
        with filter_col2:
            attachment_filter = st.selectbox(
                "添付",
                ["", "PDFあり", "補足資料あり", "添付あり", "添付なし"],
                key="detail_attachment_filter",
            )
        with filter_col3:
            selected_collection_label = st.selectbox(
                "コレクション",
                ["すべて"] + list(collection_id_by_label.keys()),
                key="detail_collection_filter",
            )

        detail_papers = collection_scope(
            tree, memberships, papers, selected_collection_label, "detail"
        )

        filtered_papers = filter_papers(
            detail_papers,
            keyword=keyword,
            status=status_filter,
            attachment_filter=attachment_filter,
        )

        if not filtered_papers:
            st.write("検索条件に一致する文献はありません。")
        else:
            paper_by_id = {str(paper["id"]): paper for paper in filtered_papers}
            paper_ids = list(paper_by_id.keys())
            if st.session_state.get("detail_selected_paper_id") not in paper_by_id:
                st.session_state["detail_selected_paper_id"] = paper_ids[0]
            current_index = paper_ids.index(st.session_state["detail_selected_paper_id"])

            nav_col1, nav_col2, nav_col3, nav_col4 = st.columns([1, 1, 1, 2])
            with nav_col1:
                if st.button("← 前へ", disabled=current_index == 0, key="detail_prev"):
                    st.session_state["detail_selected_paper_id"] = paper_ids[current_index - 1]
                    st.rerun()
            with nav_col2:
                if st.button(
                    "次へ →",
                    disabled=current_index >= len(paper_ids) - 1,
                    key="detail_next",
                ):
                    st.session_state["detail_selected_paper_id"] = paper_ids[current_index + 1]
                    st.rerun()
            with nav_col3:
                st.caption(f"{current_index + 1} / {len(paper_ids)}")
            with nav_col4:
                st.button("一覧へ戻る", key="detail_back_to_list",
                          on_click=st.session_state.update, args=({"active_menu": "一覧"},))

            def format_detail_option(paper_id):
                paper = paper_by_id[paper_id]
                title = paper.get("title") or "無題"
                authors = paper.get("authors") or "著者不明"
                year = paper.get("year") or "-"
                doi = normalize_doi(paper.get("doi"))
                suffix = f" / DOI: {doi}" if doi else ""
                return f"{title} / {authors} / {year}{suffix}"

            selected_paper_id = st.selectbox(
                "文献",
                paper_ids,
                format_func=format_detail_option,
                key="detail_selected_paper_id",
            )
            selected_paper = paper_by_id[selected_paper_id]

            tag_map = fetch_tag_map_cached(
                user_id, tuple((row["id"], row.get("item_id")) for row in papers)
            )
            citation_usage_map = get_citation_usage_map_for_display(user_id, papers)

            info_tab, pdf_tab, reading_tab, tags_tab, citation_tab, edit_tab = st.tabs(
                ["概要", "PDF", "読書", "タグ", "引用", "編集"], key="detail_section", on_change="rerun",
            )
            with info_tab:
                if info_tab.open:
                    render_paper_summary(
                        selected_paper,
                        tag_map=tag_map,
                        citation_usage_map=citation_usage_map,
                    )

            with pdf_tab:
                if pdf_tab.open:
                    render_paper_pdf_preview(selected_paper, key_prefix="detail", user_id=user_id)

            with reading_tab:
                if reading_tab.open:
                    render_reading_workflow(selected_paper, user_id, key_prefix="detail_reading")

            with tags_tab:
                if tags_tab.open:
                    render_paper_tag_editor(
                        selected_paper,
                        user_id,
                        tag_map,
                        key_prefix="detail",
                    )

            with citation_tab:
                if citation_tab.open:
                    citation_style_label, citation_style = render_csl_style_selector(
                        f"detail_citation_style_{selected_paper['id']}",
                    )
                    citation_text = make_word_citation(selected_paper, style=citation_style)
                    st.caption(f"CSL: {citation_style_label}")
                    st.code(citation_text)
                    citation_file_name = re.sub(
                        r"[^A-Za-z0-9._-]+",
                        "-",
                        selected_paper.get("title") or "citation",
                    ).strip("-")
                    with st.expander("エクスポート"):
                        st.download_button(
                            "引用テキスト", data=citation_text.encode("utf-8"),
                            file_name=f"{citation_file_name or 'citation'}-{citation_style}.txt",
                            mime="text/plain", key=f"detail_citation_download_{selected_paper['id']}",
                        )
                        render_checked_exports([selected_paper], key_prefix=f"{user_id}_detail")
                        with st.expander("BibTeX・RISをプレビュー", on_change="rerun", key="detail_export_preview") as preview:
                            if preview.open:
                                st.code(make_bibtex_entry(selected_paper), language="bibtex")
                                st.code(make_ris_entry(selected_paper))

            with edit_tab:
                if edit_tab.open:
                    render_paper_edit_form(
                        selected_paper,
                        user_id,
                        collections=collections,
                        collection_label_by_id=collection_label_by_id,
                        collection_id_by_label=collection_id_by_label,
                        key_prefix="detail",
                    )
                    render_paper_delete_control(
                        selected_paper,
                        user_id,
                        key_prefix="detail",
                    )

elif menu == "PDF読書":
    user_id = get_current_user_id()
    try:
        pdf_papers = [
            paper for paper in fetch_list_records_cached(user_id) if has_attachment_path(paper.get("pdf_path"))
        ]
    except Exception:
        logger.exception("Failed to fetch papers for PDF reading")
        st.error("PDF付き文献を取得できませんでした。")
        st.stop()

    requested_pdf = st.session_state.pop("requested_pdf", None)
    if requested_pdf and not any(str(p["id"]) == requested_pdf for p in pdf_papers):
        st.warning("指定のPDFが見つかりません。添付ファイルを確認してください。")
        st.stop()
    if not pdf_papers:
        st.write("PDF付き文献はまだありません。一覧または詳細の編集タブからPDFを追加できます。")
    else:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.subheader("PDF読書", width="content")
            st.caption(
                f"PDF {len(pdf_papers)}件　・　読書中 {sum(p.get('status') == '読書中' for p in pdf_papers)}件"
                f"　・　引用予定 {sum(p.get('status') == '引用予定' for p in pdf_papers)}件"
            )
            with st.popover("絞り込み", icon=":material/filter_list:"):
                reading_filter = st.selectbox(
                    "読書ステータス", ["すべて"] + READING_STATUSES, key="pdf_reading_status_filter",
                )
                pdf_sort = st.selectbox("並び替え", SORT_OPTIONS, key="pdf_reading_sort")
        if reading_filter != "すべて":
            pdf_papers = [
                paper for paper in pdf_papers if (paper.get("status") or "") == reading_filter
            ]
        if pdf_papers:
            pdf_papers = sort_papers_dataframe(
                pd.DataFrame(pdf_papers),
                pdf_sort,
            ).to_dict(orient="records")

        if not pdf_papers:
            st.write("条件に一致するPDF付き文献はありません。")
        else:
            paper_by_id = {str(paper["id"]): paper for paper in pdf_papers}
            paper_ids = list(paper_by_id.keys())
            if st.session_state.get("pdf_reading_selected_paper_id") not in paper_by_id:
                st.session_state["pdf_reading_selected_paper_id"] = paper_ids[0]

            def format_pdf_reading_option(paper_id):
                paper = paper_by_id[paper_id]
                return (
                    f"{paper.get('title') or '無題'} / "
                    f"{paper.get('journal') or '雑誌未設定'} / "
                    f"{paper.get('year') or '-'}"
                )

            selected_pdf_paper_id = st.selectbox(
                "読む文献", paper_ids, format_func=format_pdf_reading_option,
                key="pdf_reading_selected_paper_id", label_visibility="collapsed",
            )
            selected_pdf_paper = paper_by_id[selected_pdf_paper_id]
            render_paper_pdf_preview(
                selected_pdf_paper,
                key_prefix="pdf_reading",
                user_id=user_id,
            )


elif menu == "インポート":
    user_id = get_current_user_id()
    render_section_header(
        "インポート",
        "BibTeX、RIS、DOIリスト、PDFから取り込み前プレビューを作り、重複候補を確認してから登録します。",
    )
    existing_records = fetch_list_records_cached(user_id)

    if candidates := st.session_state.get("research_import"):
        st.subheader("研究からの候補")
        if render_import_candidates(candidates, existing_records, key_prefix="import_research"):
            st.rerun()
        st.stop()

    import_tab1, import_tab2, import_tab3, import_tab4 = st.tabs(
        ["BibTeX", "RIS", "DOIリスト", "PDF"], key="import_tabs", on_change="rerun",
    )
    with import_tab1:
        bibtex_file = st.file_uploader(
            "BibTeXファイル",
            type=["bib", "txt"],
            key=import_widget_key("import_bibtex_file"),
        )
        bibtex_text = st.text_area(
            "またはBibTeXを貼り付け",
            height=180,
            key=import_widget_key("import_bibtex_text"),
        )
        source_text = bibtex_text
        if bibtex_file:
            source_text = bibtex_file.getvalue().decode("utf-8", errors="ignore")
        bibtex_candidates = parse_bibtex_entries(source_text)
        bibtex_submitted = render_import_candidates(
            bibtex_candidates,
            existing_records,
            key_prefix="import_bibtex",
            source_key="import_bibtex_file" if bibtex_file else "import_bibtex_text",
        )

    with import_tab2:
        ris_file = st.file_uploader(
            "RISファイル",
            type=["ris", "txt"],
            key=import_widget_key("import_ris_file"),
        )
        ris_text_input = st.text_area(
            "またはRISを貼り付け",
            height=180,
            key=import_widget_key("import_ris_text"),
        )
        source_text = ris_text_input
        if ris_file:
            source_text = ris_file.getvalue().decode("utf-8", errors="ignore")
        ris_candidates = parse_ris_entries(source_text)
        ris_submitted = render_import_candidates(
            ris_candidates,
            existing_records,
            key_prefix="import_ris",
            source_key="import_ris_file" if ris_file else "import_ris_text",
        )

    lookups = import_state(user_id)
    with import_tab3:
        doi_text = st.text_area(
            "DOIを1行に1件ずつ入力",
            height=180,
            key=import_widget_key("import_doi_text"),
        )
        doi_values, invalid_doi_lines, repeats = doi_rows(doi_text)
        if repeats:
            st.caption(f"同じDOIの重複入力 {repeats}件をまとめました。")
        if invalid_doi_lines:
            st.warning("DOIとして読めない行があります。")
            st.dataframe(
                pd.DataFrame({"入力行": invalid_doi_lines, "理由": "DOI形式ではありません"}),
                hide_index=True,
                width="stretch",
            )
        doi_candidates = lookup_rows(doi_values, lookups, "import_doi")
        doi_submitted = render_import_candidates(
            doi_candidates,
            existing_records,
            key_prefix="import_doi",
            source_key=None if invalid_doi_lines else "import_doi_text",
        )

    with import_tab4:
        pdf_files = st.file_uploader(
            "PDFファイル",
            type=["pdf"],
            accept_multiple_files=True,
            key=import_widget_key("import_pdf_files"),
        )
        pdf_candidates = lookup_rows(pdf_rows(pdf_files, lookups), lookups, "import_pdf")
        pdf_submitted = render_import_candidates(
            pdf_candidates,
            existing_records,
            key_prefix="import_pdf",
            pdf_files=pdf_files,
            source_key="import_pdf_files",
        )

    # Rerunning inside the first tab discards widget state for the tabs after it.
    if any((bibtex_submitted, ris_submitted, doi_submitted, pdf_submitted)):
        st.rerun()


elif menu == "タグ検索":
    user_id = get_current_user_id()
    tag = st.text_input("タグ名").strip()

    if st.button("検索"):
        tag_result = (
            supabase.table("tags")
            .select("id")
            .eq("name", tag)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )

        if not tag_result.data:
            st.write("見つかりません")
        else:
            tag_id = tag_result.data[0]["id"]
            paper_tag_result = (
                supabase.table("paper_tags")
                .select("paper_id")
                .eq("tag_id", tag_id)
                .execute()
            )
            item_tag_result = (
                supabase.table("item_tags")
                .select("item_id")
                .eq("tag_id", str(tag_id))
                .execute()
            )
            reference_ids = {
                str(row["paper_id"]) for row in (paper_tag_result.data or [])
            }
            reference_ids.update(
                str(row["item_id"]) for row in (item_tag_result.data or [])
            )

            if not reference_ids:
                st.write("見つかりません")
            else:
                papers_result = fetch_user_papers(
                    supabase,
                    user_id,
                    columns=(
                        "id, item_id, title, authors, journal, year, doi, url, "
                        "volume, issue, pages, publisher, item_type, status, notes, "
                        "pdf_path, supporting_path, display_order"
                    ),
                )
                papers = [
                    paper
                    for paper in (papers_result.data or [])
                    if str(paper.get("id")) in reference_ids
                    or str(paper.get("item_id")) in reference_ids
                ]

                if not papers:
                    st.write("見つかりません")
                else:
                    tag_map = get_tag_map_for_papers(supabase, papers)
                    citation_usage_map = get_citation_usage_map_for_display(user_id, papers)
                    for paper in papers:
                        with st.container():
                            render_paper_summary(
                                paper,
                                tag_map=tag_map,
                                citation_usage_map=citation_usage_map,
                            )
                            st.divider()


elif menu == "コレクション":
    user_id = get_current_user_id()
    st.header("コレクション")

    tree, memberships = library_folders(user_id)
    with st.form("new_collection_form", clear_on_submit=True):
        name_col, parent_col = st.columns(2)
        collection_name = name_col.text_input("新しいコレクション名")
        parent = parent_col.selectbox(
            "親コレクション", tree.parent_options(), format_func=lambda k: tree.paths.get(k, "最上位"),
            key="new_collection_parent",
        )
        if st.form_submit_button("作成"):
            try:
                create_collection(supabase, user_id, collection_name, parent)
                clear_library_caches()
                st.session_state["post_action_success"] = "コレクションを作成しました。"
                st.rerun()
            except ValueError as error:
                st.error(str(error))
            except Exception:
                logger.exception("Failed to create collection")
                st.error("コレクションを作成できませんでした。")

    if not tree.rows:
        st.write("コレクションはまだありません。")
    else:
        all_records = fetch_list_records_cached(user_id)
        counts = visible_counts(all_records, memberships)
        folder_id = st.selectbox(
            "表示するコレクション", list(tree.paths),
            format_func=lambda k: f"{tree.paths[k]}（直下 {counts[k]}件）",
            key="collection_folder_id",
        )
        selected_label = tree.paths[folder_id]
        selected_collection = tree.rows[folder_id]
        with st.expander("名前・移動先を編集"):
            parent_options = tree.parent_options(folder_id)
            with st.form(f"edit_collection_{folder_id}"):
                edited_name = st.text_input(
                    "コレクション名", value=selected_collection["name"], key=f"edit_name_{folder_id}",
                )
                destination = st.selectbox(
                    "移動先", parent_options, format_func=lambda k: tree.paths.get(k, "最上位"),
                    index=parent_options.index(selected_collection.get("parent_id")),
                    key=f"parent_{folder_id}",
                )
                if st.form_submit_button("変更を保存"):
                    try:
                        update_collection(supabase, user_id, folder_id, edited_name, parent_id=destination)
                        clear_library_caches()
                        st.session_state["post_action_success"] = "コレクションを更新しました。"
                        st.rerun()
                    except ValueError as error:
                        st.error(str(error))
                    except Exception:
                        logger.exception("Failed to update collection")
                        st.error("コレクションを更新できませんでした。")

            if tree.children[folder_id]:
                st.caption("削除するには先に子コレクションを移動してください。")
            else:
                delete_confirm = st.text_input(
                    "削除する場合はコレクション名を入力（文献は残ります）",
                    key=f"delete_collection_confirm_{folder_id}",
                )
                if st.button(
                    "コレクションを削除", key=f"delete_collection_{folder_id}",
                    disabled=delete_confirm != selected_collection["name"],
                ):
                    try:
                        delete_collection(supabase, user_id, folder_id)
                        clear_library_caches()
                        st.session_state["post_action_success"] = "コレクションを削除しました。"
                        st.rerun()
                    except ValueError as error:
                        st.error(str(error))
                    except Exception:
                        logger.exception("Failed to delete collection")
                        st.error("コレクションを削除できませんでした。")

        papers = collection_scope(tree, memberships, all_records, selected_label, "collections")
        collection_keyword = st.text_input(
            "コレクション内検索",
            key=f"collection_search_{selected_collection['id']}",
        )
        collection_sort = st.selectbox(
            "コレクション内並び替え",
            SORT_OPTIONS,
            key=f"collection_sort_{selected_collection['id']}",
        )
        collection_added_oldest_key = (
            f"collection_added_oldest_first_{selected_collection['id']}"
        )
        collection_added_oldest_first = st.session_state.get(
            collection_added_oldest_key,
            False,
        )
        if collection_sort == "追加順":
            current_order_label = "古い順" if collection_added_oldest_first else "新しい順"
            if st.button(
                f"追加順を切替（現在: {current_order_label}）",
                key=f"toggle_collection_added_order_{selected_collection['id']}",
            ):
                st.session_state[collection_added_oldest_key] = (
                    not collection_added_oldest_first
                )
                st.rerun()
        visible_papers = filter_papers(papers, keyword=collection_keyword)
        if visible_papers:
            visible_df = sort_papers_dataframe(
                pd.DataFrame(visible_papers),
                collection_sort,
                added_oldest_first=collection_added_oldest_first,
            )
            visible_papers = visible_df.to_dict(orient="records")

        st.subheader(f"{selected_label} ({len(visible_papers)} / {len(papers)}件)")
        if not papers:
            st.write("このコレクションにはまだ文献がありません。一覧の編集欄から追加できます。")
        elif not visible_papers:
            st.write("検索条件に一致する文献はありません。")
        else:
            safe_collection_name = re.sub(
                r'[\\/:*?"<>|]+',
                "_",
                selected_collection.get("name") or "collection",
            )
            export_columns = {
                "title": "タイトル",
                "authors": "著者",
                "journal": "掲載誌",
                "year": "年",
                "doi": "DOI",
                "url": "URL",
                "volume": "巻",
                "issue": "号",
                "pages": "ページ",
                "publisher": "出版社",
                "status": "ステータス",
                "notes": "メモ",
            }
            export_df = pd.DataFrame(visible_papers)
            export_df = export_df[
                [column for column in export_columns if column in export_df.columns]
            ].rename(columns=export_columns)
            export_col1, export_col2 = st.columns(2)
            with export_col1:
                st.download_button(
                    "表示中の文献をCSV出力",
                    data=export_df.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{safe_collection_name}_papers.csv",
                    mime="text/csv",
                )
            with export_col2:
                with st.popover("書誌情報をエクスポート", key="collection_export", on_change="rerun") as export_panel:
                    if export_panel.open:
                        render_checked_exports(visible_papers, key_prefix=f"{user_id}_collection_{selected_collection['id']}")

            tag_map = get_tag_map_for_papers(supabase, visible_papers)
            citation_usage_map = get_citation_usage_map_for_display(user_id, visible_papers)
            for paper in visible_papers:
                with st.container():
                    render_paper_summary(
                        paper,
                        tag_map=tag_map,
                        citation_usage_map=citation_usage_map,
                    )
                    st.divider()


elif menu == "重複確認":
    user_id = get_current_user_id()
    render_section_header(
        "データ品質・重複統合",
        "著者名・雑誌名の正規化、統合履歴、重複候補を同じ画面で確認します。統合前にはバックアップを保存します。",
    )

    result = fetch_user_papers(
        supabase,
        user_id,
        columns=(
            "id, item_id, title, authors, journal, year, doi, url, volume, issue, "
            "pages, publisher, item_type, status, notes, pdf_path, supporting_path, updated_at"
        ),
    )
    papers = result.data or []
    duplicate_groups = find_duplicate_paper_groups(papers)
    quality_rows = []
    for paper in papers:
        proposed = normalization_proposal(paper)
        if not proposed:
            continue
        quality_rows.append({
            "id": paper["id"],
            "タイトル": paper.get("title") or "無題",
            "変更項目": " / ".join(key for key, field in (("著者", "authors"), ("雑誌名", "publication_title"))
                                if field in proposed),
            "現在の著者": paper.get("authors") or "",
            "正規化著者": "; ".join(paper_utils_module.normalize_bibtex_authors(proposed["authors"]))
            if "authors" in proposed else paper.get("authors") or "",
            "現在の雑誌": paper.get("journal") or "",
            "正規化雑誌": proposed.get("publication_title") or paper.get("journal") or "",
        })
    quality_candidate_count = len(quality_rows)
    quality_metric1, quality_metric2, quality_metric3 = st.columns(3)
    with quality_metric1:
        render_kpi("重複候補", f"{len(duplicate_groups)}件")
    with quality_metric2:
        render_kpi("正規化候補", f"{quality_candidate_count}件")
    with quality_metric3:
        render_kpi("対象文献", f"{len(papers)}件")

    with st.expander("データ品質チェック", expanded=quality_candidate_count > 0):
        if not quality_rows:
            st.write("著者名・雑誌名の正規化候補はありません。")
        else:
            st.caption("著者名は「姓, 名」形式、雑誌名は既知の略称を正式名へ寄せます。")
            quality_df = pd.DataFrame(quality_rows)
            quality_version = hashlib.sha256(json.dumps(quality_rows, sort_keys=True).encode()).hexdigest()
            edited_quality_df = st.data_editor(
                quality_df.assign(適用=False),
                hide_index=True,
                use_container_width=True,
                disabled=[
                    "id",
                    "タイトル",
                    "変更項目",
                    "現在の著者",
                    "正規化著者",
                    "現在の雑誌",
                    "正規化雑誌",
                ],
                key=f"quality_normalization_editor_{quality_version}",
            )
            if st.button("選択した正規化を適用", key="apply_quality_normalization"):
                selected = {str(row["id"]) for row in edited_quality_df.to_dict(orient="records") if row.get("適用")}
                targets = [paper for paper in papers if str(paper["id"]) in selected]
                if targets:
                    run_bulk_action(
                        targets, lambda paper: apply_normalization(supabase, user_id, paper), "書誌情報の正規化",
                    )
                else:
                    st.warning("正規化する文献を選んでください。")
    with st.expander("統合履歴・復元", expanded=False):
        try:
            merge_backups = fetch_duplicate_merge_backups(supabase, user_id, limit=50)
        except Exception:
            logger.exception("Failed to fetch duplicate merge backups")
            st.warning("統合履歴を取得できませんでした。")
            merge_backups = []

        if not merge_backups:
            st.write("統合履歴はまだありません。")
        else:
            history_keyword = st.text_input(
                "統合履歴を検索",
                key="duplicate_merge_history_search",
            ).strip().casefold()
            if history_keyword:
                merge_backups = [
                    backup
                    for backup in merge_backups
                    if history_keyword
                    in " ".join(
                        [
                            str((backup.get("keeper_snapshot") or {}).get("title") or ""),
                            str((backup.get("duplicate_snapshot") or {}).get("title") or ""),
                            str(backup.get("merge_group_id") or ""),
                            str(backup.get("created_at") or ""),
                        ]
                    ).casefold()
                ]
            st.caption(
                "ここでは統合時点のスナップショットを確認できます。"
                "復元は、残す文献のメタデータを統合前の状態に戻します。"
                "統合元として削除された文献そのものも、スナップショットから再作成できます。"
            )
            history_rows = []
            for backup in merge_backups:
                keeper_snapshot = backup.get("keeper_snapshot") or {}
                duplicate_snapshot = backup.get("duplicate_snapshot") or {}
                history_rows.append(
                    {
                        "日時": backup.get("created_at"),
                        "残した文献": keeper_snapshot.get("title") or "無題",
                        "統合元": duplicate_snapshot.get("title") or "無題",
                        "残したID": backup.get("keeper_paper_id") or backup.get("keeper_item_id"),
                        "統合元ID": backup.get("duplicate_paper_id") or backup.get("duplicate_item_id"),
                    }
                )
            st.dataframe(pd.DataFrame(history_rows), use_container_width=True)

            for backup_index, backup in enumerate(merge_backups, start=1):
                keeper_snapshot = backup.get("keeper_snapshot") or {}
                duplicate_snapshot = backup.get("duplicate_snapshot") or {}
                with st.expander(
                    f"{backup_index}. {keeper_snapshot.get('title') or '無題'} ← "
                    f"{duplicate_snapshot.get('title') or '無題'}"
                ):
                    snapshot_col1, snapshot_col2 = st.columns(2)
                    with snapshot_col1:
                        st.write("残す文献の統合前スナップショット")
                        st.json(keeper_snapshot, expanded=False)
                    with snapshot_col2:
                        st.write("統合元のスナップショット")
                        st.json(duplicate_snapshot, expanded=False)

                    restore_confirm = st.text_input(
                        "残す文献のメタデータを戻す場合は「復元」と入力",
                        key=f"restore_merge_backup_confirm_{backup['id']}",
                    )
                    if st.button(
                        "確認してメタデータを復元",
                        key=f"restore_merge_backup_{backup['id']}",
                    ):
                        if restore_confirm != "復元":
                            st.error("確認文字列が一致しません。")
                        else:
                            try:
                                restore_result = restore_keeper_from_merge_backup(
                                    supabase,
                                    user_id,
                                    backup,
                                )
                            except Exception:
                                logger.exception("Failed to restore duplicate merge backup")
                                st.error("復元できませんでした。時間をおいてもう一度お試しください。")
                            else:
                                clear_library_caches()
                                st.success(
                                    "復元しました: "
                                    f"{restore_result['restored_table']} / "
                                    f"{restore_result['restored_id']}"
                                )
                                st.rerun()
                    duplicate_restore_confirm = st.text_input(
                        "統合元文献を再作成する場合は「再作成」と入力",
                        key=f"restore_duplicate_backup_confirm_{backup['id']}",
                    )
                    if st.button(
                        "確認して統合元を再作成",
                        key=f"restore_duplicate_backup_{backup['id']}",
                    ):
                        if duplicate_restore_confirm != "再作成":
                            st.error("確認文字列が一致しません。")
                        else:
                            try:
                                restore_result = restore_duplicate_from_merge_backup_compat(
                                    supabase,
                                    user_id,
                                    backup,
                                )
                            except paper_utils_module.PartialPaperCreation as error:
                                logger.exception("Incomplete related data for restored item")
                                clear_library_caches()
                                st.session_state["post_action_warning"] = (
                                    "統合元は再作成済みです。文献詳細で次の項目を確認してください："
                                    + "・".join(error.failed_fields)
                                )
                                st.rerun()
                            except Exception:
                                logger.exception("Failed to restore duplicate from backup")
                                st.error("統合元を再作成できませんでした。時間をおいてもう一度お試しください。")
                            else:
                                clear_library_caches()
                                st.success(
                                    "統合元を再作成しました: "
                                    f"{restore_result['restored_table']} / "
                                    f"{restore_result['restored_id']}"
                                )
                                st.rerun()

    if not duplicate_groups:
        st.write("重複候補は見つかりませんでした。")
    else:
        st.write(f"{len(duplicate_groups)}件の重複候補があります。")
        st.caption(
            "統合すると、タグ・コレクション・Word引用参照を残す文献へ移し、"
            "統合元のスナップショットを duplicate_merge_backups に保存します。"
        )

        for index, group in enumerate(duplicate_groups, start=1):
            reason = group["reason"]
            value = group["value"]
            group_papers = group["papers"]
            duplicate_summary = describe_duplicate_group(group)
            with st.expander(
                f"{index}. {duplicate_summary['level']} / {reason}: {value} ({len(group_papers)}件)"
            ):
                summary_col1, summary_col2 = st.columns([1, 3])
                with summary_col1:
                    st.metric("重複可能性", f"{duplicate_summary['score']}%")
                with summary_col2:
                    st.write("判定理由: " + " / ".join(duplicate_summary["evidence"]))
                    st.caption(duplicate_summary["advice"])
                st.divider()
                paper_by_label = {
                    format_duplicate_option_label(paper): paper
                    for paper in group_papers
                }
                for paper in group_papers:
                    st.markdown(f"**{paper.get('title') or '無題'}**")
                    st.write(f"ID: {paper.get('id')}")
                    if paper.get("authors"):
                        st.write(f"著者: {paper.get('authors')}")
                    if paper.get("journal") or paper.get("year"):
                        st.write(f"雑誌・年: {paper.get('journal') or ''} ({paper.get('year') or '-'})")
                    display_doi = normalize_doi(paper.get("doi"))
                    if display_doi:
                        st.write(f"DOI: {display_doi}")
                    if paper.get("status"):
                        st.write(f"ステータス: {paper.get('status')}")
                    if paper.get("notes"):
                        st.write("メモ:")
                        render_multiline_text(paper["notes"])
                    attachments = []
                    if has_attachment_path(paper.get("pdf_path")):
                        attachments.append("PDF")
                    if paper.get("supporting_path"):
                        attachments.append("補足資料")
                    if attachments:
                        st.caption("添付: " + " / ".join(attachments))
                    st.divider()

                st.subheader("統合")
                keeper_label = st.radio(
                    "残す文献",
                    list(paper_by_label.keys()),
                    key=f"merge_keeper_{index}",
                )
                merge_labels = st.multiselect(
                    "統合して削除する文献",
                    [
                        label
                        for label in paper_by_label
                        if label != keeper_label
                    ],
                    key=f"merge_targets_{index}",
                )
                merge_confirm = st.text_input(
                    "統合する場合は「統合」と入力",
                    key=f"merge_confirm_{index}",
                )
                if merge_labels:
                    keeper_preview = paper_by_label[keeper_label]
                    preview_rows = []
                    merge_field_choices = {}
                    for label in merge_labels:
                        duplicate_preview = paper_by_label[label]
                        for field, label_text in (
                            ("title", "タイトル"),
                            ("authors", "著者"),
                            ("journal", "雑誌"),
                            ("year", "年"),
                            ("doi", "DOI"),
                            ("status", "ステータス"),
                            ("pdf_path", "PDF"),
                            ("supporting_path", "補足資料"),
                            ("notes", "メモ"),
                        ):
                            keep_value = keeper_preview.get(field) or ""
                            duplicate_value = duplicate_preview.get(field) or ""
                            if field == "doi":
                                keep_value = normalize_doi(keep_value)
                                duplicate_value = normalize_doi(duplicate_value)
                            if keep_value or duplicate_value:
                                action = "保持"
                                if not keep_value and duplicate_value:
                                    action = "統合元から補完"
                                elif keep_value and duplicate_value and keep_value != duplicate_value:
                                    action = "残す文献を優先"
                                preview_rows.append(
                                    {
                                        "統合元": duplicate_preview.get("title") or "無題",
                                        "項目": label_text,
                                        "残す文献": keep_value,
                                        "統合元の値": duplicate_value,
                                        "処理": action,
                                    }
                                )
                    if preview_rows:
                        st.caption("統合プレビュー")
                        st.dataframe(pd.DataFrame(preview_rows), use_container_width=True)
                        with st.expander("フィールドごとに残す値を選ぶ"):
                            st.caption("添付ファイル以外の項目は、統合元の値を残す文献へ採用できます。")
                            for merge_label in merge_labels:
                                duplicate_preview = paper_by_label[merge_label]
                                st.markdown(f"**統合元: {duplicate_preview.get('title') or '無題'}**")
                                field_choice_cols = st.columns(2)
                                for field_index, (field, label_text) in enumerate(
                                    (
                                        ("title", "タイトル"),
                                        ("authors", "著者"),
                                        ("journal", "雑誌"),
                                        ("year", "年"),
                                        ("doi", "DOI"),
                                        ("url", "URL"),
                                        ("volume", "巻"),
                                        ("issue", "号"),
                                        ("pages", "ページ"),
                                        ("publisher", "出版社"),
                                        ("status", "ステータス"),
                                    )
                                ):
                                    keep_value = keeper_preview.get(field) or ""
                                    duplicate_value = duplicate_preview.get(field) or ""
                                    if field == "doi":
                                        keep_value = normalize_doi(keep_value)
                                        duplicate_value = normalize_doi(duplicate_value)
                                    if not duplicate_value or keep_value == duplicate_value:
                                        continue
                                    with field_choice_cols[field_index % 2]:
                                        choice = st.selectbox(
                                            label_text,
                                            ["残す文献の値", "統合元の値"],
                                            key=f"merge_field_choice_{index}_{merge_label}_{field}",
                                            help=f"残す: {keep_value or '(空)'} / 統合元: {duplicate_value}",
                                        )
                                    merge_field_choices.setdefault(merge_label, {})[field] = (
                                        "duplicate" if choice == "統合元の値" else "keeper"
                                    )

                if st.button("確認して統合", key=f"merge_button_{index}"):
                    if merge_confirm != "統合":
                        st.error("確認文字列が一致しません。")
                    elif not merge_labels:
                        st.error("統合する文献を選んでください。")
                    else:
                        try:
                            keeper = paper_by_label[keeper_label]
                            for label in [keeper_label, *merge_labels]:
                                selected = paper_by_label[label]
                                if selected.get("item_id"):
                                    read_item(
                                        supabase, user_id, selected["item_id"],
                                        expected_version=selected.get("updated_at"),
                                    )
                            citation_updates = 0
                            backup_ids = []
                            merge_group_id = str(uuid.uuid4())
                            for label in merge_labels:
                                merge_result = merge_duplicate_paper(
                                    supabase,
                                    user_id,
                                    keeper,
                                    paper_by_label[label],
                                    merge_group_id=merge_group_id,
                                    preferred_fields=merge_field_choices.get(label),
                                )
                                citation_updates += merge_result["citation_updates"]
                                backup_ids.extend(merge_result.get("backup_ids", []))
                                keeper.update(merge_result["updated_fields"])
                            clear_library_caches()
                            st.success(
                                f"統合しました。Word引用参照の更新: {citation_updates}件 / "
                                f"バックアップ: {len(backup_ids)}件"
                            )
                            st.rerun()
                        except LibraryConflict as error:
                            clear_library_caches()
                            st.warning(str(error))
                        except ValueError as error:
                            st.error(str(error))
                        except Exception:
                            logger.exception("Failed to merge duplicate papers")
                            st.error("統合できませんでした。対象文献を確認して、もう一度お試しください。")

                st.subheader("ゴミ箱に移動")
                delete_labels = st.multiselect(
                    "移動する文献",
                    list(paper_by_label.keys()),
                    key=f"delete_targets_{index}",
                )
                delete_confirm = st.text_input(
                    "削除する場合は「削除」と入力",
                    key=f"delete_confirm_{index}",
                )
                if st.button("ゴミ箱に移動", key=f"delete_button_{index}"):
                    if delete_confirm != "削除":
                        st.error("確認文字列が一致しません。")
                    elif not delete_labels:
                        st.error("削除する文献を選んでください。")
                    elif len(delete_labels) >= len(group_papers):
                        st.error("候補グループ内の全件削除はできません。少なくとも1件は残してください。")
                    else:
                        try:
                            blocked = []
                            for label in delete_labels:
                                paper = paper_by_label[label]
                                if paper_has_document_citation_refs(
                                    supabase,
                                    user_id,
                                    [
                                        value
                                        for value in (paper.get("id"), paper.get("item_id"))
                                        if value is not None
                                    ],
                                ):
                                    blocked.append(label)

                            if blocked:
                                st.error(
                                    "Word引用で使われている文献は削除できません。"
                                    " 統合を使って参照先を移してください: "
                                    + ", ".join(blocked)
                                )
                            else:
                                moved = 0
                                try:
                                    for label in delete_labels:
                                        delete_paper(supabase, user_id, paper_by_label[label])
                                        moved += 1
                                    st.session_state["post_action_success"] = f"{moved}件をゴミ箱に移動しました。"
                                except Exception:
                                    logger.exception("Failed to move duplicate papers to trash")
                                    st.session_state["post_action_warning"] = (
                                        f"{moved}/{len(delete_labels)}件を移動後に処理を中止しました。ゴミ箱をご確認ください。"
                                    )
                                clear_library_caches()
                                st.rerun()
                        except Exception:
                            logger.exception("Failed to check duplicate paper references")
                            st.error("Word引用を確認できないため、ゴミ箱への移動を中止しました。")


elif menu == "文書引用":
    user_id = get_current_user_id()
    with st.container(horizontal=True, vertical_alignment="center", key="word_citation_header"):
        st.header("Word文書の引用", width="content")
        with st.container(horizontal=True, width="content", gap="small"):
            if st.button("再読み込み", key="word_refresh", icon=":material/refresh:"):
                fetch_library_snapshot.clear()
                get_citation_usage_map_for_refs_cached.clear()
            if st.button("Wordアドインの設定", key="documents_word_setup", icon=":material/description:"):
                show_word_setup()

    try:
        documents_result = fetch_user_documents(supabase, user_id)
        documents = documents_result.data or []
    except Exception:
        logger.exception("Failed to fetch documents")
        st.error(
            "文書引用を取得できませんでした。時間をおいてもう一度お試しください。"
        )
        st.stop()

    if not documents:
        st.write("同期済みのWord文書はまだありません。Wordアドインで引用を挿入・更新すると表示されます。")
    else:
        try:
            references = paper_index(fetch_list_records_cached(user_id), user_id)
        except Exception:
            references = None
            st.warning("文献一覧を取得できないため、引用先を照合できません。再読み込みしてください。")
        selected_document = choose_document(supabase, documents, references)
        selected_document_title = selected_document.get("title") or "無題"
        if selected_document.get("updated_at"):
            st.caption(f"文書の最終更新: {selected_document['updated_at']}")

        with st.expander("この同期文書を削除"):
            st.caption(
                "アプリ側に保存されたこのWord文書の同期記録と引用一覧を削除します。"
                "Word本文やWordファイル自体は削除されません。"
            )
            confirm_title = st.text_input(
                "削除するには文書名を入力",
                key=f"delete_document_confirm_{selected_document['id']}",
            )
            if st.button(
                "確認して同期記録を削除",
                key=f"delete_document_{selected_document['id']}",
                disabled=confirm_title != selected_document_title,
            ):
                try:
                    delete_user_document(supabase, user_id, selected_document["id"])
                    get_citation_usage_map_for_refs_cached.clear()
                    st.session_state["post_action_success"] = "同期文書を削除しました。"
                    st.rerun()
                except Exception:
                    logger.exception("Failed to delete document")
                    st.error("同期記録を削除できませんでした。時間をおいてもう一度お試しください。")

        with st.expander("文書の引用スタイル"):
            document_style_label, document_style = render_csl_style_selector(
                f"document_csl_style_{selected_document['id']}",
                label="この文書のCSLスタイル",
                default_style=selected_document.get("citation_style") or "vancouver",
            )
            style_col1, style_col2 = st.columns([2, 1])
            with style_col1:
                st.caption(f"保存予定: {document_style_label}")
            with style_col2:
                if st.button(
                    "CSLスタイルを保存",
                    key=f"save_document_style_{selected_document['id']}",
                    use_container_width=True,
                ):
                    try:
                        update_user_document_style_compat(
                            supabase,
                            user_id,
                            selected_document["id"],
                            document_style,
                            locale=selected_document.get("locale") or "ja-JP",
                        )
                        st.session_state["post_action_success"] = "この文書のCSLスタイルを保存しました。"
                        st.rerun()
                    except Exception:
                        logger.exception("Failed to update document CSL style")
                        st.error("CSLスタイルを保存できませんでした。時間をおいてもう一度お試しください。")

        try:
            citations_result = fetch_document_citations(supabase, selected_document["id"])
            citations = citations_result.data or []
        except Exception:
            logger.exception("Failed to fetch document citations")
            st.error("この文書の引用一覧を取得できませんでした。")
            st.stop()

        if not citations:
            st.write("この文書には同期済みの引用がありません。")
        else:
            paper_map = references or {}
            checked = check_and_filter(citations, references, selected_document["id"])
            citation_keyword = st.text_input(
                "引用文・文献を検索",
                key=f"document_citation_search_{selected_document['id']}",
            )
            visible_citations = filter_document_citations(checked, paper_map, citation_keyword)

            export_rows = build_document_citation_export_rows(visible_citations, paper_map)
            if export_rows:
                csv_title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", selected_document_title)[:64]
                st.download_button(
                    f"該当する引用をCSV出力（{len(visible_citations)}件）",
                    data=paper_utils_module.spreadsheet_csv(export_rows),
                    file_name=f"{csv_title}_citations.csv",
                    mime="text/csv",
                    on_click="ignore",
                )

            st.subheader(f"引用一覧 ({len(visible_citations)}件)")
            if not visible_citations:
                st.write("検索条件に一致する引用はありません。")
            start = 0
            if len(visible_citations) > 20:
                start = st.selectbox(
                    "引用の表示範囲", range(0, len(visible_citations), 20),
                    format_func=lambda i: f"{i + 1}～{min(i + 20, len(visible_citations))}件",
                    key=f"word_citations_page_{selected_document['id']}",
                )
            for citation in visible_citations[start:start + 20]:
                with st.container():
                    rendered_text = citation.get("rendered_text") or "引用"
                    context_text = citation.get("context_text") or ""
                    sort_order = citation_order(citation) or "-"
                    st.text(f"{sort_order}. {rendered_text}")
                    if citation["issues"]:
                        st.caption("要確認：" + " / ".join(citation["issues"]))
                    if context_text.strip():
                        st.text(f"引用に使った文: {context_text}")

                    items = citation.get("citation_items") or []
                    if items:
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            paper = paper_map.get(str(item.get("paperId") or ""))
                            if paper:
                                details = [paper.get("title") or "無題"]
                                if paper.get("authors"):
                                    details.append(str(paper["authors"]))
                                if paper.get("year"):
                                    details.append(str(paper["year"]))
                                if paper.get("journal"):
                                    details.append(str(paper["journal"]))
                            else:
                                details = ["文献情報を取得できませんでした"]

                            reference_number = item.get("referenceNumber")
                            locator = item.get("locator")
                            if reference_number:
                                details.append(f"参考文献番号: {reference_number}")
                            if locator:
                                details.append(f"位置: {locator}")
                            st.text("・" + " / ".join(details))
                    else:
                        st.caption("文献アイテムなし")

                    if citation.get("updated_at"):
                        st.caption(f"更新: {citation['updated_at']}")
                    with st.expander("引用行を編集・削除"):
                        edited_sort_order = st.number_input(
                            "引用順",
                            min_value=1,
                            value=citation_order(citation) or 1,
                            key=f"document_citation_sort_{citation['id']}",
                        )
                        edited_rendered_text = st.text_input(
                            "表示テキスト",
                            value=citation.get("rendered_text") or "",
                            key=f"document_citation_rendered_{citation['id']}",
                        )
                        edited_context_text = st.text_area(
                            "引用に使った文",
                            value=citation.get("context_text") or "",
                            height=100,
                            key=f"document_citation_context_{citation['id']}",
                        )
                        edit_col1, edit_col2 = st.columns(2)
                        with edit_col1:
                            if st.button(
                                "変更を保存",
                                key=f"save_document_citation_{citation['id']}",
                                use_container_width=True,
                            ):
                                try:
                                    update_document_citation_compat(
                                        supabase,
                                        user_id,
                                        citation["id"],
                                        rendered_text=edited_rendered_text,
                                        context_text=edited_context_text,
                                        sort_order=edited_sort_order,
                                    )
                                except Exception:
                                    st.error("引用行を保存できませんでした。接続と入力内容を確認してください。")
                                else:
                                    get_citation_usage_map_for_refs_cached.clear()
                                    st.session_state["post_action_success"] = "アプリの引用行を保存しました。Word本文は変わりません。"
                                    st.rerun()
                        with edit_col2:
                            delete_confirm = st.text_input(
                                "削除する場合は「削除」と入力",
                                key=f"delete_document_citation_confirm_{citation['id']}",
                            )
                            if st.button(
                                "確認して引用行を削除",
                                key=f"delete_document_citation_{citation['id']}",
                                disabled=delete_confirm != "削除",
                                use_container_width=True,
                            ):
                                try:
                                    delete_document_citation_compat(supabase, citation["id"])
                                except Exception:
                                    st.error("引用行を削除できませんでした。再読み込みして確認してください。")
                                else:
                                    get_citation_usage_map_for_refs_cached.clear()
                                    st.session_state["post_action_success"] = "アプリ側の引用行を削除しました。Word本文は削除されません。"
                                    st.rerun()
                    st.divider()
