"""Personalize the private administrator guide with identifiers and a transport fingerprint only."""

import argparse
from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent


def prepare(settings):
    fields = {
        "endpoint": ("PROJECT_REF", r"[a-z0-9-]{10,40}"),
        "root": ("PRIVATE_ROOT_ID", r"[a-zA-Z0-9_-]{10,150}"),
        "folder": ("PRIVATE_DATA_ID", r"[a-zA-Z0-9_-]{10,150}"),
        "tag": ("RECOVERY_KEY_ID", r"[0-9a-f]{16}"),
        "transferHash": ("TRANSFER_FINGERPRINT", r"[0-9a-f]{64}"),
    }
    if set(settings) != set(fields) | {"dashboard", "rootUrl", "restore"}:
        raise ValueError("Unexpected settings. Do not supply keys.")
    code = (HERE / "Code.gs").read_text(encoding="utf-8")
    for k, (placeholder, pattern) in fields.items():
        if not re.fullmatch(pattern, settings[k]) or code.count(placeholder) != 1:
            raise ValueError(k)
        code = code.replace(placeholder, settings[k])
    if (settings["dashboard"] != "https://supabase.com/dashboard/project/" + settings["endpoint"]
            or settings["rootUrl"] != "https://drive.google.com/drive/folders/" + settings["root"]
            or not re.fullmatch(r"https://drive\.google\.com/file/d/[\w-]+/view(?:\?usp=drivesdk)?",
                               settings["restore"])):
        raise ValueError("Check project and Drive links")
    template = (HERE / "setup.html").read_text(encoding="utf-8")
    script, = re.findall(r"<script>(.*?)</script>", template, re.S)
    replacements = {
        "__SCRIPT_HASH__": b64encode(sha256(script.encode()).digest()).decode(),
        "__DASHBOARD__": settings["dashboard"], "__ROOT__": settings["rootUrl"],
        "__RESTORE__": settings["restore"], "__CODE__": code,
    }
    for placeholder, text in replacements.items():
        template = template.replace(placeholder, escape(text))
    return template, code


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("settings", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    if any(x.resolve().is_relative_to(HERE.parent) for x in [args.settings, args.output]):
        p.error("Use an external private folder for distribution files.")
    html, js = prepare(json.loads(args.settings.read_bytes()))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "admin-setup.html").write_text(html, encoding="utf-8")
    (args.output / "backupDaily.txt").write_text(js, encoding="utf-8")


if __name__ == "__main__":
    main()
