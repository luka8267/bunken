"""Distribute the reviewed Office XML without a runtime GitHub dependency."""

import hashlib
import logging
from pathlib import Path

import streamlit as st


_MANIFEST = Path(__file__).with_name("word_addin") / "manifest.xml"
# word_addin@5bb8fa3: bunkenn/manifest.production.xml, with LF line endings.
_MANIFEST_SHA256 = "07556bf92643ee04d7e76a9a4185afc3348e48057d5140328fdafeed991522c4"
_LEARN = "https://learn.microsoft.com/ja-jp/office/dev/add-ins/"
_WINDOWS = _LEARN + "testing/create-a-network-shared-folder-catalog-for-task-pane-and-content-add-ins"
_MAC = _LEARN + "testing/sideload-an-office-add-in-on-mac"
_WEB = _LEARN + "testing/sideload-office-add-ins-for-testing"
_DEPLOY = _LEARN + "publish/publish"


def load_word_manifest():
    # Never offer a local development manifest or an unreviewed task pane origin.
    data = _MANIFEST.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != _MANIFEST_SHA256:
        raise ValueError("Unexpected Word add-in manifest")
    return data


@st.dialog("Wordアドインの設定", width="medium")
def show_word_setup():
    st.markdown("**bunken Word** は引用・参考文献を挿入するため、Word文書の読み書き権限を使います。")
    try:
        manifest = load_word_manifest()
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("Word manifest unavailable")
        st.error("設定ファイルを確認できませんでした。管理者にお問い合わせください。")
    else:
        st.download_button(
            "manifest.xml をダウンロード", data=manifest, file_name="manifest.xml",
            mime="application/xml", type="primary", icon=":material/download:", on_click="ignore",
            key="download_word_manifest",
        )

    windows, mac, web = st.tabs(["Windows", "Mac", "Web版"])
    with windows:
        st.markdown(
            "1. **専用フォルダーを作成**　`manifest.xml` を入れ、プロパティ → 共有 → 共有で"
            "自分だけに共有します。表示されたネットワークパスをコピーします。\n"
            "2. **Wordでカタログを登録**　ファイル → オプション → トラスト センター → "
            "トラスト センターの設定 → 信頼されているアドイン カタログを開きます。"
            "パスを貼り付けて「カタログの追加」→「メニューに表示する」→ OK を選びます。\n"
            "3. **アドインを追加**　文書を保存してWordを再起動し、ホーム → アドイン → 詳細設定 → "
            "共有フォルダーで **bunken Word** を選び、「追加」を押します。"
        )
        st.markdown(
            "パスの例：`\\\\PC名\\bunken-word-addin-catalog`。"
            "ダウンロードフォルダー全体は共有しないでください。"
        )
        st.markdown(f"[MicrosoftのWindows向け手順]({_WINDOWS})")
    with mac:
        st.markdown(
            "1. Wordで作業中の文書を保存し、Wordを終了します。\n"
            "2. Finderの **移動 → フォルダへ移動** で次の場所を開きます。"
            "末尾の `wef` がなければ、`Documents` の中に作成します。"
        )
        st.code("~/Library/Containers/com.microsoft.Word/Data/Documents/wef", language=None, wrap_lines=True)
        st.markdown(
            "3. このフォルダに `manifest.xml` を置き、Wordを起動して文書を開きます。\n"
            "4. **ホーム → アドイン** で **bunken Word** を選びます。"
        )
        st.markdown(f"[MicrosoftのMac向け手順]({_MAC})")
    with web:
        st.markdown(
            "1. [Microsoft 365](https://www.office.com/) にサインインし、Wordで新しい文書を開きます。\n"
            "2. **ホーム → アドイン → その他の設定 → マイ アドインのアップロード** を選びます。\n"
            "3. `manifest.xml` を選び、「アップロード」を押します。"
        )
        st.markdown("設定はこのブラウザに保存されます。別のブラウザでは再度アップロードが必要です。")
        st.markdown(f"[MicrosoftのWeb版向け手順]({_WEB})")

    st.markdown(
        "**起動の確認**　Wordの「ホーム」から **Open bunken** を開き、"
        "bunkenと同じアカウントでログインして、文献一覧を確認します。"
    )
    with st.expander("更新・表示されないとき・組織での利用"):
        st.markdown(
            "**更新**　Windows・Macは旧版のXMLを専用フォルダーの外に保管してから、新しいXMLに入れ替え、"
            "Wordを再起動します。Web版は再度アップロードします。"
        )
        st.markdown(
            "ファイル名が `manifest.xml` になっているか確認してください。Windowsで共有フォルダーが空の場合は、"
            "登録したパスをエクスプローラーで開き、XMLが見えるか確認します。"
            "Wordのバージョンによっては「挿入 → 個人用アドイン」から開きます。"
        )
        st.markdown(
            "ここでの手動追加は動作確認用です。学校・職場で追加が制限されている場合は、"
            f"管理者に[Microsoft 365での組織配布]({_DEPLOY})をご相談ください。"
        )
