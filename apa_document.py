"""One APA bibliography per document, shared by Word export and the add-in."""

import re
from collections import defaultdict

from citeproc import Citation, CitationItem, CitationStylesBibliography, CitationStylesStyle
from citeproc.formatter import plain
from citeproc.source.json import CiteProcJSON


def _letters(index):
    suffix = ""
    while index:
        index, digit = divmod(index - 1, 26)
        suffix = chr(97 + digit) + suffix
    return suffix


def _author_key(item):
    names = tuple(tuple(author.get(k, "").strip().casefold() for k in ("family", "given", "literal"))
                  for author in item.get("author", []))
    return names or (item.get("title", "").casefold(),)


def _names(item):
    return [name for author in item.get("author", [])
            if (name := author.get("family") or author.get("literal") or author.get("given"))]


def _lead(names, count=1):
    if len(names) <= 2:
        return " & ".join(names)
    if count == 1:
        return names[0] + " et al."
    if len(names) - count < 2:
        return ", ".join(names[:-1]) + ", & " + names[-1]
    return ", ".join(names[:count]) + ", et al."


def _distinct_leads(items):
    """Disambiguate first-author initials and otherwise identical et al. labels."""
    given_names = defaultdict(set)
    for item in items.values():
        first = (item.get("author") or [{}])[0]
        if first.get("family") and first.get("given"):
            given_names[first["family"].casefold()].add(first["given"].casefold())
    result = {}
    groups = defaultdict(lambda: defaultdict(list))
    for key, item in items.items():
        names = _names(item)
        if not names:
            continue
        first = item["author"][0]
        if first.get("given") and len(given_names[names[0].casefold()]) > 1:
            initials = " ".join(part[0].upper() + "." for part in first["given"].split())
            names[0] = initials + " " + names[0]
            result[key] = _lead(names)
        if len(names) >= 3:
            year = item.get("issued", {}).get("date-parts", [[None]])[0][0]
            groups[names[0], year][tuple(names)].append(key)
    for members in groups.values():
        if len(members) < 2:
            continue
        ordered = sorted(members)
        for index, names in enumerate(ordered):
            # Only neighboring sorted tuples can share the longest prefix.
            count = 1
            for other in ordered[max(0, index - 1):index + 2]:
                if other != names:
                    common = next((i for i, pair in enumerate(zip(names, other)) if pair[0] != pair[1]),
                                  min(len(names), len(other)))
                    count = max(count, common + 1)
            for key in members[names]:
                result[key] = _lead(names, count)
    return result


class ApaDocument:
    def __init__(self, items, path):
        self.items = {str(item["id"]): item for item in items}
        # citeproc lowercases keys. Internal numeric keys keep external IDs intact.
        source = [dict(item, id=str(index)) for index, item in enumerate(self.items.values())]
        ids = list(self.items)
        self.processor = CitationStylesBibliography(CitationStylesStyle(path, validate=False),
                                                    CiteProcJSON(source), plain)
        self.processor.register(Citation([CitationItem(item["id"]) for item in source]))
        self.processor.sort()
        self.order = [ids[int(key)] for key in self.processor.keys]
        if len(self.order) != len(self.items):
            raise ValueError("参考文献の並べ替えを確認できません。")
        self.rank = {key: index for index, key in enumerate(self.order)}
        self.leads = _distinct_leads(self.items)
        self.suffix = {}
        groups = defaultdict(list)
        for key in self.order:
            item = self.items[key]
            year = item.get("issued", {}).get("date-parts", [[None]])[0][0]
            groups[_author_key(item), year].append(key)
        for (_, year), members in groups.items():
            if len(members) > 1:
                for index, key in enumerate(members, 1):
                    self.suffix[key] = ("" if year else "-") + _letters(index)

    def entries(self):
        result = []
        for key, entry in zip(self.order, self.processor.bibliography(), strict=True):
            text = str(entry).strip()
            item = self.items[key]
            year = str(item.get("issued", {}).get("date-parts", [["n.d."]])[0][0])
            marker = f"({year})"
            if not item.get("author") and item.get("title"):
                # citeproc-py repeats the substitute title after the date.
                prefix, date, tail = text.partition(f" {marker}. ")
                title = item["title"].strip()
                if date and prefix.rstrip(".") == title.rstrip(".") and (
                        tail == prefix or tail.startswith(prefix + " ")):
                    lead = title if title.endswith(("?", "!", "。", "！", "？", "．")) else prefix
                    text = (lead + date + tail[len(prefix):].lstrip()).rstrip()
            url = item.get("URL")
            if url and not item.get("accessed") and text.endswith(" Retrieved " + url):
                text = text.removesuffix("Retrieved " + url) + url
            if key in self.suffix:
                if marker not in text:
                    raise ValueError("参考文献の年記号を設定できません。")
                text = text.replace(marker, f"({year}{self.suffix[key]})", 1)
            doi = item.get("DOI")
            if doi and doi.casefold() not in text.casefold():
                text += " https://doi.org/" + doi
            result.append(text)
        return result


def apa_label(item, locator=None, suffix="", lead=None):
    names = _names(item)
    if not lead:
        lead = _lead(names) if names else "“" + (item.get("title") or "Unknown") + "”"
    year = item.get("issued", {}).get("date-parts", [["n.d."]])[0][0]
    location = str(locator or "").strip()
    if re.fullmatch(r"\d+", location):
        location = "p. " + location
    elif re.fullmatch(r"\d+\s*[-–]\s*\d+", location):
        location = "pp. " + re.sub(r"\s*[-–]\s*", "–", location)
    return f"({lead}, {year}{suffix}" + (f", {location}" if location else "") + ")"
