"""Durable library files, identity, deduplication and snapshot history."""

from datetime import UTC, datetime
from pathlib import PurePosixPath
import re
import unicodedata
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from pydantic import ValidationError
import yaml

from keep.schemas import (
    InitResult,
    ItemFrontmatter,
    ItemMetadata,
    KeepError,
    LibrarySentinel,
    SaveResult,
    SnapshotHistoryEntry,
    WatchRecord,
)
from keep.storage.backend import FileStat, StorageBackend
from keep.storage.config import cache_dir

SENTINEL = ".keep-library.json"


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        video_id = parse_qs(parsed.query).get("v", [None])[0]
        if host == "youtu.be":
            video_id = parsed.path.strip("/").split("/")[0]
        elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
            video_id = parsed.path.split("/")[2]
        if video_id:
            identity = [
                (key, value)
                for key, value in parse_qsl(parsed.query)
                if key not in ("v", "t", "start", "si", "feature", "fbclid", "gclid", "ref")
                and not key.lower().startswith("utm_")
            ]
            return "https://www.youtube.com/watch?" + urlencode(sorted([*identity, ("v", video_id)]))
    tracking = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref"}
    if (parsed.hostname or "").lower() == "medium.com" or (parsed.hostname or "").lower().endswith(".medium.com"):
        tracking.add("source")
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in tracking
    ]
    return urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/") or "/", urlencode(sorted(query)), "")
    )


def slugify_item_id(title: str, url: str, published_or_collected: str) -> str:
    text = unicodedata.normalize("NFKD", title or PurePosixPath(urlsplit(url).path).stem)
    slug = re.sub(r"[^a-z0-9]+", "-", text.encode("ascii", "ignore").decode().lower()).strip("-")[:80].rstrip("-")
    date = published_or_collected[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise KeepError("date-invalid", "An item date must start with YYYY-MM-DD.", "Provide an ISO date.")
    return f"{date}-{slug or 'item'}"


def parse_markdown_item(raw: str) -> tuple[ItemFrontmatter, str]:
    match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", raw, flags=re.DOTALL)
    if not match:
        raise KeepError("item-invalid", "The item has no YAML frontmatter.", "Repair the item or restore its snapshot.")
    try:
        frontmatter = ItemFrontmatter.model_validate(yaml.safe_load(match[1]))
    except (yaml.YAMLError, ValidationError):
        raise KeepError("item-invalid", "The item frontmatter is invalid.", "Repair the item metadata.") from None
    return frontmatter, raw[match.end() :].lstrip("\r\n")


def render_markdown_item(frontmatter: ItemFrontmatter, body: str) -> str:
    header = yaml.safe_dump(frontmatter.model_dump(exclude_none=True), sort_keys=False, allow_unicode=True)
    return f"---\n{header}---\n\n{body}"


def validate_id(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise KeepError("item-id-invalid", "Invalid item or watch ID.", "Use an ID returned by Keep.")
    return value


class LibraryStore:
    def __init__(self, backend: StorageBackend) -> None:
        self.backend = backend

    def init_library(self, create_parents: bool = True) -> InitResult:
        created = not self.backend.exists(SENTINEL)
        if created:
            if not create_parents and not self.backend.is_dir(""):
                raise KeepError(
                    "library-parent-missing", "The library directory is missing.", "Create it or enable parents."
                )
            self.backend.mkdir("")
            marker = LibrarySentinel(library_id=uuid4().hex, created_at=now_iso())
            self.backend.mkdir("items")
            self.backend.mkdir("watches")
            self.backend.write_bytes_atomic(SENTINEL, marker.model_dump_json(indent=2).encode())
        marker = self.require_sentinel()
        return InitResult(
            library=self.backend.location,
            library_id=marker.library_id,
            backend=self.backend.backend_kind,
            created=created,
            cache_dir=str(cache_dir() / marker.library_id),
        )

    def require_sentinel(self) -> LibrarySentinel:
        if not self.backend.exists(SENTINEL):
            raise KeepError(
                "library-not-initialized",
                f"Library identity marker missing at {self.backend.location}.",
                "The network/NAS mount may be disconnected: reconnect it first. "
                "Only for a genuinely new library, run keep init --library <location>.",
            )
        try:
            marker = LibrarySentinel.model_validate_json(self.backend.read_bytes(SENTINEL))
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", marker.library_id) or marker.schema_version != 1:
                raise ValueError("Unsupported library identity")
            return marker
        except (ValueError, ValidationError):
            raise KeepError(
                "library-invalid", "Invalid library identity marker.", "Restore .keep-library.json."
            ) from None

    parse_markdown_item = staticmethod(parse_markdown_item)
    render_markdown_item = staticmethod(render_markdown_item)

    def markdown_path(self, item_id: str) -> str:
        return f"items/{validate_id(item_id)}/{item_id}.md"

    def list_item_ids(self) -> list[str]:
        self.require_sentinel()
        return [
            name
            for name in self.backend.list_dir("items")
            if self.backend.is_dir(f"items/{name}") and self.backend.exists(self.markdown_path(name))
        ]

    def item_stat(self, item_id: str) -> FileStat | None:
        self.require_sentinel()
        document = self.backend.stat(self.markdown_path(item_id))
        metadata = self.backend.stat(f"items/{validate_id(item_id)}/metadata.json")
        if document is None:
            return None
        return FileStat(
            document.size + (metadata.size if metadata else 0),
            max(document.mtime, metadata.mtime if metadata else 0),
            False,
        )

    def read_item(self, item_id: str) -> tuple[ItemFrontmatter, ItemMetadata, str]:
        self.require_sentinel()
        path = self.markdown_path(item_id)
        if not self.backend.exists(path):
            raise KeepError("item-not-found", f"No saved item '{item_id}'.", "Use keep list to find a saved item ID.")
        frontmatter, body = parse_markdown_item(self.backend.read_bytes(path).decode("utf-8"))
        try:
            metadata = ItemMetadata.model_validate_json(self.backend.read_bytes(f"items/{item_id}/metadata.json"))
        except ValidationError:
            raise KeepError(
                "item-invalid", "Invalid provenance sidecar.", "Restore metadata.json from a snapshot."
            ) from None
        return frontmatter, metadata, body

    def write_item_update(self, frontmatter: ItemFrontmatter, metadata: ItemMetadata, body: str) -> None:
        self.require_sentinel()
        path = self.markdown_path(frontmatter.id)
        if frontmatter.id != metadata.id:
            raise KeepError("item-invalid", "Frontmatter and metadata IDs differ.", "Use matching item IDs.")
        self.backend.write_bytes_atomic(
            f"items/{frontmatter.id}/metadata.json", metadata.model_dump_json(indent=2).encode()
        )
        self.backend.write_bytes_atomic(path, render_markdown_item(frontmatter, body).encode("utf-8"))

    def find_by_canonical_url(self, canonical_url: str) -> str | None:
        for item_id in self.list_item_ids():
            _, metadata, _ = self.read_item(item_id)
            if metadata.canonical_url == canonical_url:
                return item_id
        return None

    def save_item(
        self,
        frontmatter: ItemFrontmatter,
        metadata: ItemMetadata,
        body: str,
        assets: dict[str, bytes] | None = None,
        refresh: bool = False,
        overwrite_enrichment: bool = False,
        overwrite_media: bool = False,
    ) -> SaveResult:
        self.require_sentinel()
        metadata.canonical_url = canonicalize_url(metadata.canonical_url)
        existing = self.find_by_canonical_url(metadata.canonical_url)
        status = "saved"
        prior = None
        if existing:
            old_front, old_meta, old_body = self.read_item(existing)
            if not refresh or (
                metadata.content_hash == old_meta.content_hash
                and frontmatter.source_type == old_front.source_type
                and frontmatter.video_id == old_front.video_id
                and frontmatter.captions_vtt == old_front.captions_vtt
                and frontmatter.transcript_source == old_front.transcript_source
            ):
                return self._save_result(old_front, old_meta, "unchanged" if refresh else "already_saved")
            frontmatter = frontmatter.model_copy(update={"id": existing})
            frontmatter = ItemFrontmatter.model_validate({**(old_front.model_extra or {}), **frontmatter.model_dump()})
            metadata = metadata.model_copy(update={"id": existing})
            if not overwrite_enrichment:
                frontmatter.summary, frontmatter.tags, frontmatter.related = (
                    old_front.summary,
                    old_front.tags,
                    old_front.related,
                )
                metadata.enrichment_history = old_meta.enrichment_history
            if not overwrite_media:
                frontmatter.media_file = frontmatter.media_file or old_front.media_file
                if frontmatter.media_file:
                    metadata.extra["media_file"] = frontmatter.media_file
                replacing = set(assets or {})
                metadata.assets.extend(
                    asset
                    for asset in old_meta.assets
                    if (
                        asset.local_path.startswith("assets/moments/")
                        or asset.role in ("video", "audio", "moment_frame")
                    )
                    and asset.local_path not in replacing
                    and asset.local_path not in {entry.local_path for entry in metadata.assets}
                )
                if "## Saved Moments" in old_body and "## Saved Moments" not in body:
                    body = body.rstrip() + "\n\n## Saved Moments" + old_body.split("## Saved Moments", 1)[1]
            timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            prior = f"items/{existing}/history/{timestamp}.md"
            prior_meta = f"items/{existing}/history/{timestamp}.metadata.json"
            self.backend.write_bytes_atomic(prior, self.backend.read_bytes(self.markdown_path(existing)))
            self.backend.write_bytes_atomic(prior_meta, self.backend.read_bytes(f"items/{existing}/metadata.json"))
            metadata.history = [
                *old_meta.history,
                SnapshotHistoryEntry(
                    snapshot_path=prior,
                    metadata_path=prior_meta,
                    archived_at=now_iso(),
                    content_hash=old_meta.content_hash,
                    collected=old_front.collected,
                ),
            ]
            status = "refreshed"
        else:
            base, number = validate_id(frontmatter.id), 2
            while True:
                try:
                    self.backend.mkdir(f"items/{frontmatter.id}", exist_ok=False)
                    break
                except KeepError as error:
                    if error.code != "storage-path-exists":
                        raise
                    frontmatter = frontmatter.model_copy(update={"id": f"{base}-{number}"})
                    number += 1
            metadata = metadata.model_copy(update={"id": frontmatter.id})
        self.backend.mkdir(f"items/{frontmatter.id}/assets")
        for relative, data in (assets or {}).items():
            if not relative.startswith("assets/") and relative != "source.vtt":
                raise KeepError(
                    "asset-path-invalid",
                    "Assets must be inside assets/ or source.vtt.",
                    "Use an item-relative asset path.",
                )
            self.backend.write_bytes_atomic(f"items/{frontmatter.id}/{relative}", data)
        self.write_item_update(frontmatter, metadata, body)
        return self._save_result(frontmatter, metadata, status, prior)

    def _save_result(
        self, front: ItemFrontmatter, meta: ItemMetadata, status: str, prior: str | None = None
    ) -> SaveResult:
        return SaveResult.model_validate(
            {
                "item_id": front.id,
                "status": status,
                "title": front.title,
                "source": front.source,
                "source_type": front.source_type,
                "markdown_path": self.markdown_path(front.id),
                "transport": meta.transport,
                "assets_saved": sum(asset.status == "saved" for asset in meta.assets),
                "assets_failed": sum(asset.status == "failed" for asset in meta.assets),
                "prior_snapshot": prior,
                "media_file": front.media_file,
            }
        )

    def write_watch(self, watch: WatchRecord) -> None:
        self.require_sentinel()
        self.backend.write_bytes_atomic(
            f"watches/{validate_id(watch.id)}.json", watch.model_dump_json(indent=2).encode()
        )

    def read_watch(self, watch_id: str) -> WatchRecord:
        self.require_sentinel()
        return WatchRecord.model_validate_json(self.backend.read_bytes(f"watches/{validate_id(watch_id)}.json"))

    def list_watches(self) -> list[WatchRecord]:
        self.require_sentinel()
        return [self.read_watch(name[:-5]) for name in self.backend.list_dir("watches") if name.endswith(".json")]

    def delete_watch(self, watch_id: str) -> None:
        self.require_sentinel()
        self.backend.delete(f"watches/{validate_id(watch_id)}.json")
