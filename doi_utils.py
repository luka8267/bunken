"""DOI contract shared with the Word API and Web Importer. See tests/doi_cases.json."""
import re
from urllib.parse import unquote

DOI_RE = re.compile(r"10\.\d{4,9}/[-._;+()/:<>~!$&'*=@,\[\]A-Z0-9]+", re.I)


def normalize_identifier(value, *, extract=False):
    raw = str(value or "").strip()
    if re.match(r"^(?:https?://|(?:dx\.)?doi\.org/)", raw, re.I):
        path = re.split(r"[?#]", raw, maxsplit=1)[0]
        if DOI_RE.search(unquote(path)):
            raw = path
    text = unquote(raw)
    text = re.sub(r"^doi:\s*", "", text, flags=re.I)
    text = re.sub(r"^(?:https?://)?(?:dx\.)?doi\.org/", "", text, flags=re.I).strip()
    if not extract and re.search(r"\s", text):
        return text
    match = DOI_RE.search(text)
    if not match:
        return "" if extract else text.strip(". ,;")
    # Reject ambiguous plain identifiers instead of matching just their prefix.
    if not extract and match.start() == 0 and match.end() != len(text):
        return text
    doi = match.group().rstrip(".,;")
    # Outside punctuation is not part of the identifier. Preserve balanced
    # parentheses and angle brackets in older chemistry journal identifiers.
    excess = {end: doi.count(end) - doi.count(start) for start, end in ("()", "[]", "<>")}
    while doi and excess.get(doi[-1], 0) > 0:
        excess[doi[-1]] -= 1
        doi = doi[:-1].rstrip(".,;")
    if re.match(r"^https?://(?:www\.)?degruyter(?:brill)?\.com/", raw, re.I):
        doi = re.sub(r"/html$", "", doi, flags=re.I)
    return doi
