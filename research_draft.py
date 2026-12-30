"""Optional, device-local recovery of a validated project snapshot."""

from pathlib import Path
from uuid import uuid4

import streamlit as st

from research_project import MAX_BYTES, load_project


def _component():
    return st.components.v2.component(
        "bunken_research_draft",
        html="""
        <div class="draft">
          <div role="status" aria-live="polite">下書きを確認中…</div>
          <details>
            <summary>自動保存と復元</summary>
            <p>このブラウザに、確定した入力を1件分保存します。抜粋や考察は暗号化されず、
               ログアウト後も残ります。共用端末では有効にしないでください。</p>
            <div class="preview"></div>
            <div class="controls"></div>
          </details>
        </div>
        """,
        css="""
        .draft { display:flex; flex-wrap:wrap; gap:0.25rem 1rem; font-size:0.87rem;
                 align-items:baseline; overflow-wrap:anywhere; color:var(--bunken-muted,inherit) }
        summary { cursor:pointer; font-weight:600; color:var(--bunken-accent,inherit); padding:0.3rem 0 }
        details[open] { flex-basis:100% }
        p { margin:0.4rem 0; line-height:1.6 }
        .preview { font-weight:600 }
        .controls { display:flex; flex-wrap:wrap; gap:0.5rem; margin-top:0.6rem }
        button { font:inherit; color:var(--bunken-text,inherit); background:var(--bunken-surface,transparent);
                 border:1px solid var(--bunken-border,currentColor); border-radius:7px; min-height:2.75rem;
                 padding:0.35rem 0.8rem; cursor:pointer }
        button:hover { border-color:currentColor }
        button:disabled { cursor:default; opacity:0.6 }
        @media(max-width:640px) { summary { padding-block:0.75rem } }
        """,
        js=Path(__file__).with_suffix(".js").read_text(encoding="utf-8"),
    )


def snapshot(project, user_id):
    data = project.model_dump_json()
    load_project(data.encode("utf-8"), user_id)
    return data


def validated_draft(payload, user_id):
    if isinstance(payload, dict):
        body, revision = payload.get("body"), payload.get("revision")
        if (isinstance(body, str) and len(body) <= MAX_BYTES
                and isinstance(revision, str) and 0 < len(revision) <= 64):
            return load_project(body.encode("utf-8"), user_id), revision
    raise ValueError("この端末の下書きを開けませんでした。")


def reset_writer():
    st.session_state.pop("_draft_writer", None)
    st.session_state.pop("_draft_resume", None)
    st.session_state.pop("_draft_on_exit", None)


def save_on_exit(user_id):
    # A navigation button can rerun the app after the blur callback but before
    # the research screen reaches its final render. Flush that change once.
    state = st.session_state
    if not state.pop("_draft_on_exit", False) or "_draft_writer" not in state:
        return
    if project := state.get("research_project"):
        with st.container(key="draft_flush"):
            _sync(project, user_id, silent=True)


def _sync(project, user_id, *, silent=False):
    try:
        data = snapshot(project, user_id)
    except ValueError:
        data = None
    state = st.session_state
    writer = state.setdefault("_draft_writer", uuid4().hex)
    state["_draft_sequence"] = state.get("_draft_sequence", 0) + 1
    return _component()(
        key="research_draft_" + project.owner,
        data={
            "body": data, "owner": project.owner, "name": project.name,
            "notes": len(project.notes), "selected": len(project.selected),
            "silent": silent,
            "writer": writer, "sequence": state["_draft_sequence"], "resume": state.pop("_draft_resume", None),
        },
        on_restore_change=lambda: None,
    )


def render_draft(project, user_id, replace):
    st.session_state["_draft_on_exit"] = True
    result = _sync(project, user_id)
    if result.restore is not None:
        try:
            restored, revision = validated_draft(result.restore, user_id)
        except ValueError as error:
            st.error(str(error))
        else:
            replace(restored)
            reset_writer()
            state = st.session_state
            state["_draft_resume"] = revision
            state["research_view"] = "研究ノート" if restored.notes else "論文比較"
            state["post_action_success"] = "この端末の下書きから研究プロジェクトを復元しました。"
            st.rerun()
