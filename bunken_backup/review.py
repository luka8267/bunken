"""Generate a local, offline attachment index for a verified restore."""

import html
from pathlib import Path

from . import digest


def attachment_name(path):
    suffix = Path(path).suffix.lower()
    if suffix not in {".pdf", ".csv", ".txt", ".tsv", ".jpg", ".png", ".jpeg",
                      ".docx", ".xlsx", ".pptx", ".zip"}:
        suffix = ".bin"
    return digest(path.encode()) + suffix


def write_review(target, manifest):
    lines = [
        '<!DOCTYPE html><html lang="ja"><meta charset="utf-8">',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'">""",
        "<title>bunken 復元ファイル</title><h1>bunken 復元ファイル</h1>",
        f"<p>保存日時　{html.escape(manifest['at'])}</p>",
        "<h2>PDF・補足資料</h2><ul>",
    ]
    for name in manifest["files"]:
        label = html.escape(name.split("/", 1)[-1])
        lines.append(f'<li><a href="files/{attachment_name(name)}">{label}</a></li>')
    lines.append("</ul>")
    if manifest["missing"]:
        lines.append("<h2>元の保存先に見つからなかったファイル</h2><ul>")
        lines.extend(f"<li>{html.escape(path)}</li>" for path in manifest["missing"])
        lines.append("</ul>")
    lines.append("</html>")
    with (target / "index.html").open("x", encoding="utf-8") as index:
        index.write("\n".join(lines))
    with (target / "review.sql").open("xb") as script:
        script.write(Path(__file__).with_name("review.sql").read_bytes())
