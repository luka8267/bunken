"""Collection paths and membership filtering for the existing parent_id schema."""

from collections import Counter, defaultdict


class CollectionTree:
    def __init__(self, rows):
        self.rows = {row["id"]: row for row in rows}
        self.children = defaultdict(list)
        for key, row in self.rows.items():
            parent = row.get("parent_id")
            if parent is not None and parent not in self.rows:
                raise ValueError("親コレクションが見つかりません。")
            self.children[parent].append(key)

        # Iterative traversal handles deep folders and detects disconnected cycles.
        self.paths = {}
        pending = [(key, "") for key in reversed(self.children[None])]
        while pending:
            key, prefix = pending.pop()
            path = prefix + (self.rows[key].get("name") or "無題")
            self.paths[key] = path
            pending.extend((child, path + " / ") for child in reversed(self.children[key]))
        if len(self.paths) != len(self.rows):
            raise ValueError("コレクションの階層が循環しています。")
        counts = Counter(self.paths.values())
        for key, path in self.paths.items():
            if counts[path] > 1 or path == "すべて":
                self.paths[key] = f"{path} [{key}]"

    def subtree(self, key):
        if key not in self.rows:
            raise ValueError("指定のコレクションが見つかりません。")
        ids = [key]
        for current in ids:
            ids.extend(self.children[current])
        return set(ids)

    def parent_options(self, key=None):
        excluded = self.subtree(key) if key is not None else set()
        return [None, *(candidate for candidate in self.paths if candidate not in excluded)]

    def validate(self, name, parent_id, *, key=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("コレクション名を入力してください。")
        if parent_id not in self.parent_options(key):
            raise ValueError("指定の親コレクションには移動できません。")
        for other in self.children[parent_id]:
            if other != key and self.rows[other]["name"].strip().casefold() == name.casefold():
                raise ValueError("同じ階層に同名のコレクションがあります。")
        return name

    def members(self, key, links, *, recursive=False):
        if key not in self.rows:
            raise ValueError("指定のコレクションが見つかりません。")
        keys = self.subtree(key) if recursive else [key]
        return set().union(*(links[current] for current in keys))


def load_memberships(client, collection_ids):
    """Fetch each mapping once; deduplication happens against visible library records."""
    links = {key: set() for key in collection_ids}
    for start in range(0, len(collection_ids), 80):
        keys = collection_ids[start:start + 80]
        for table, column, field in (
            ("collection_items", "item_id", "item_id"), ("collection_papers", "paper_id", "id"),
        ):
            offset = 0
            while True:
                page = (client.table(table).select("collection_id," + column, count="exact")
                        .in_("collection_id", list(keys)).order("collection_id").order(column)
                        .range(offset, offset + 499).execute())
                if page.count is None or (not page.data and offset < page.count):
                    raise RuntimeError("コレクションの所属情報を取得できませんでした。")
                for row in page.data or []:
                    links[row["collection_id"]].add((field, str(row[column])))
                offset += len(page.data or [])
                if offset >= page.count:
                    break
    return links


def scoped_papers(papers, members):
    return [
        row for row in papers
        if ("id", str(row["id"])) in members or ("item_id", str(row.get("item_id"))) in members
    ]


def visible_counts(papers, links):
    ids = {("id", str(row["id"])): row["id"] for row in papers}
    ids.update({("item_id", str(row["item_id"])): row["id"] for row in papers if row.get("item_id")})
    return {key: len({ids[link] for link in members if link in ids}) for key, members in links.items()}
