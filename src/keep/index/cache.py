"""Rebuildable per-machine SQLite FTS5 cache; never a library file."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from typing import Literal

from keep.schemas import IndexResult, ItemSliceResult, KeepError, SearchHit, SearchResult
from keep.storage.config import atomic_write, cache_dir
from keep.storage.library import LibraryStore, now_iso

SortOrder = Literal["relevance", "chronological", "alpha"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY, title TEXT, source TEXT, canonical_url TEXT, source_type TEXT,
    site TEXT, author_json TEXT, published TEXT, collected TEXT, content_hash TEXT,
    summary TEXT, tags_json TEXT, related_json TEXT, markdown_path TEXT, has_images INTEGER,
    assets_count INTEGER, mtime REAL, size INTEGER, body TEXT
);
CREATE INDEX IF NOT EXISTS canonical_urls ON items(canonical_url);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    title, summary, tags_text, author_text, site, body, tokenize='unicode61'
);
CREATE TABLE IF NOT EXISTS sync_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def index_directory(library_id: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", library_id):
        raise KeepError("library-invalid", "Unsafe library identity.", "Restore the library identity marker.")
    return cache_dir() / library_id


def load_vocabulary(library_id: str) -> dict[str, int]:
    path = index_directory(library_id) / "vocabulary.json"
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream)
        return {str(tag): int(count) for tag, count in data.items()}
    except FileNotFoundError:
        return {}
    except (ValueError, AttributeError, TypeError):
        raise KeepError("index-invalid", "Invalid cached vocabulary.", "Run keep index --rebuild.") from None


class IndexCache:
    def __init__(self, library_id: str) -> None:
        self.library_id = library_id
        self.directory = index_directory(library_id)
        self.path = self.directory / "index.sqlite"

    def _connect(self) -> sqlite3.Connection:
        self.directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.executescript(SCHEMA)
        return connection

    def sync(self, store: LibraryStore, full_rebuild: bool = False) -> IndexResult:
        sentinel = store.require_sentinel()
        if sentinel.library_id != self.library_id:
            raise KeepError("index-library-mismatch", "Index belongs to another library.", "Open the matching library.")
        root = store.backend.resolve_local_path("")
        if root is not None and self.directory.resolve().is_relative_to(root.resolve()):
            raise KeepError(
                "cache-inside-library",
                "The cache directory is inside the shared library.",
                "Set KEEP_CACHE_DIR to a per-machine directory outside the library.",
            )
        ids = set(store.list_item_ids())
        added = updated = removed = 0
        with closing(self._connect()) as connection, connection:
            if full_rebuild:
                connection.execute("DELETE FROM items")
                connection.execute("DELETE FROM items_fts")
            known = {row["id"]: row for row in connection.execute("SELECT id, mtime, size FROM items")}
            for item_id in sorted(ids):
                info = store.item_stat(item_id)
                if info is None:
                    continue
                old = known.get(item_id)
                if old is not None and old["mtime"] == info.mtime and old["size"] == info.size:
                    continue
                front, metadata, body = store.read_item(item_id)
                if old is not None:
                    self._remove(connection, item_id)
                    updated += 1
                else:
                    added += 1
                authors = front.author if isinstance(front.author, list) else [front.author] if front.author else []
                images = any(
                    asset.status == "saved"
                    and ((asset.content_type or "").startswith("image/") or asset.width is not None)
                    for asset in metadata.assets
                )
                cursor = connection.execute(
                    "INSERT INTO items VALUES (" + ",".join("?" for _ in range(19)) + ")",
                    (
                        item_id,
                        front.title,
                        front.source,
                        metadata.canonical_url,
                        front.source_type,
                        front.site,
                        json.dumps(front.author),
                        front.published,
                        front.collected,
                        front.content_hash,
                        front.summary,
                        json.dumps(front.tags),
                        json.dumps(front.related),
                        store.markdown_path(item_id),
                        int(images),
                        sum(asset.status == "saved" for asset in metadata.assets),
                        info.mtime,
                        info.size,
                        body,
                    ),
                )
                connection.execute(
                    "INSERT INTO items_fts(rowid,title,summary,tags_text,author_text,site,body) VALUES (?,?,?,?,?,?,?)",
                    (
                        cursor.lastrowid,
                        front.title,
                        front.summary or "",
                        " ".join(front.tags),
                        " ".join(authors),
                        front.site or "",
                        body,
                    ),
                )
            for item_id in known.keys() - ids:
                self._remove(connection, item_id)
                removed += 1
            counts: Counter[str] = Counter()
            for row in connection.execute("SELECT tags_json FROM items"):
                counts.update(set(json.loads(row[0])))
            total = connection.execute("SELECT count(*) FROM items").fetchone()[0]
            connection.execute("INSERT OR REPLACE INTO sync_meta VALUES ('last_sync',?)", (now_iso(),))
        atomic_write(self.directory / "vocabulary.json", json.dumps(dict(sorted(counts.items())), indent=2).encode())
        return IndexResult(
            library_id=self.library_id,
            cache_path=str(self.path),
            mode="rebuild" if full_rebuild else "sync",
            total_items=total,
            added=added,
            updated=updated,
            removed=removed,
            vocabulary_tags=len(counts),
        )

    def _remove(self, connection: sqlite3.Connection, item_id: str) -> None:
        connection.execute("DELETE FROM items_fts WHERE rowid IN (SELECT rowid FROM items WHERE id=?)", (item_id,))
        connection.execute("DELETE FROM items WHERE id=?", (item_id,))

    def find_by_canonical_url(self, canonical_url: str) -> str | None:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT id FROM items WHERE canonical_url=?", (canonical_url,)).fetchone()
            return row[0] if row else None

    def search(
        self,
        store: LibraryStore,
        query: str | None = None,
        tag: str | None = None,
        author: str | None = None,
        site: str | None = None,
        source_type: str | None = None,
        since: str | None = None,
        until: str | None = None,
        has_images: bool | None = None,
        sort: SortOrder = "relevance",
        limit: int = 20,
        canonical_url: str | None = None,
    ) -> SearchResult:
        if limit < 0 or sort not in ("relevance", "chronological", "alpha"):
            raise KeepError(
                "search-options-invalid",
                "Invalid search limit or sort.",
                "Use a nonnegative limit and a supported sort.",
            )
        synced = self.sync(store)
        where, parameters = [], []
        if query:
            where.append("items_fts MATCH ?")
            parameters.append(query)
        if tag:
            where.append("EXISTS (SELECT 1 FROM json_each(i.tags_json) WHERE lower(value)=lower(?))")
            parameters.append(tag)
        if author:
            where.append("EXISTS (SELECT 1 FROM json_each(i.author_json) WHERE lower(value) LIKE lower(?))")
            parameters.append(f"%{author}%")
        for column, value in (("site", site), ("source_type", source_type), ("canonical_url", canonical_url)):
            if value is not None:
                where.append(f"i.{column}=?")
                parameters.append(value)
        for operator, value in ((">=", since), ("<=", until)):
            if value:
                where.append(f"substr(coalesce(i.published,i.collected),1,10) {operator} ?")
                parameters.append(value[:10])
        if has_images is not None:
            where.append("i.has_images=?")
            parameters.append(int(has_images))
        joined = "items i JOIN items_fts ON items_fts.rowid=i.rowid" if query else "items i"
        condition = " WHERE " + " AND ".join(where) if where else ""
        score = "bm25(items_fts)" if query else "0.0"
        ordering = {
            "relevance": f"{score}, i.id" if query else "i.id",
            "chronological": "coalesce(i.published,i.collected) DESC, i.id",
            "alpha": "i.title COLLATE NOCASE, i.id",
        }[sort]
        snippet = "snippet(items_fts,5,'','', ' ... ',32)" if query else "substr(i.body,1,240)"
        try:
            with closing(self._connect()) as connection:
                total = connection.execute(f"SELECT count(*) FROM {joined}{condition}", parameters).fetchone()[0]
                rows = connection.execute(
                    f"SELECT i.*, {score} AS score, {snippet} AS snippet FROM {joined}{condition} "
                    f"ORDER BY {ordering} LIMIT ?",
                    [*parameters, limit],
                ).fetchall()
        except sqlite3.OperationalError:
            raise KeepError(
                "search-query-invalid",
                "SQLite could not execute this FTS query.",
                "Use FTS5 query syntax; quote literal phrases, or run keep index --rebuild for a damaged cache.",
            ) from None
        hits = [
            SearchHit.model_validate(
                {
                    "item_id": row["id"],
                    "title": row["title"],
                    "source": row["source"],
                    "source_type": row["source_type"],
                    "site": row["site"],
                    "author": json.loads(row["author_json"]),
                    "published": row["published"],
                    "collected": row["collected"],
                    "tags": json.loads(row["tags_json"]),
                    "summary": row["summary"],
                    "markdown_path": row["markdown_path"],
                    "snippet": row["snippet"],
                    "score": row["score"],
                    "has_images": bool(row["has_images"]),
                }
            )
            for row in rows
        ]
        return SearchResult(query=query, total=total, hits=hits, synced_items=synced.added + synced.updated)


def sync(store: LibraryStore, full_rebuild: bool = False) -> IndexResult:
    return IndexCache(store.require_sentinel().library_id).sync(store, full_rebuild)


def read_slice(
    store: LibraryStore, item_id: str, offset: int = 0, limit: int = 8000, section: str | None = None
) -> ItemSliceResult:
    if offset < 0 or limit < 0:
        raise KeepError("slice-invalid", "Offset and limit must be nonnegative.", "Pass nonnegative character counts.")
    front, metadata, body = store.read_item(item_id)
    start, end = 0, len(body)
    if section is not None:
        headings = list(re.finditer(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", body, re.MULTILINE))
        found = next((index for index, match in enumerate(headings) if match[2].casefold() == section.casefold()), None)
        if found is None:
            raise KeepError(
                "section-not-found", f"Section '{section}' not found.", "Use a heading from the saved item."
            )
        heading = headings[found]
        start = heading.start()
        end = next((match.start() for match in headings[found + 1 :] if len(match[1]) <= len(heading[1])), len(body))
    content = body[start:end]
    return ItemSliceResult(
        frontmatter=front,
        markdown_path=store.markdown_path(item_id),
        assets=metadata.assets,
        chapters=metadata.chapters,
        content=content[offset : offset + limit],
        offset=offset,
        limit=limit,
        total_chars=len(content),
        truncated=offset + limit < len(content),
        section=section,
    )
