"""Durable snapshots, incremental cache sync and metadata retrieval."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import shutil
from threading import Barrier
from unittest.mock import patch

import pytest

from keep import lib
from keep.index.cache import IndexCache, load_vocabulary, read_slice
from keep.schemas import AssetRecord, ItemFrontmatter, ItemMetadata, KeepError
from keep.storage.backend import LocalStorageBackend, open_backend
from keep.storage.library import LibraryStore, parse_markdown_item, render_markdown_item

pytestmark = pytest.mark.usefixtures("hermetic")


def save_fixture(
    store: LibraryStore,
    item_id: str = "2026-12-01-alpha",
    title: str = "Alpha",
    source: str = "https://example.test/alpha",
    body: str = "optics light reference",
    published: str = "2026-12-01",
    tags: list[str] | None = None,
    images: bool = False,
) -> str:
    digest = hashlib.sha256(body.encode()).hexdigest()
    front = ItemFrontmatter(
        id=item_id,
        title=title,
        source=source,
        source_type="article",
        site="example.test",
        author=["Fixture Author", "Second Author"],
        published=published,
        collected="2026-12-06T00:00:00Z",
        content_hash=digest,
        tags=tags or [],
        summary="Study of practical optics",
        related=["[[other]]"],
    )
    meta = ItemMetadata(
        id=item_id,
        canonical_url=source,
        original_url=source,
        transport="capture",
        content_hash=digest,
        collected_at=front.collected,
        updated_at=front.collected,
        assets=[AssetRecord(local_path="assets/example.png", content_type="image/png")] if images else [],
    )
    return store.save_item(front, meta, body).item_id


def test_frontmatter_yaml_roundtrip_and_invalid_inputs() -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    item_id = save_fixture(store, title="A: title with # punctuation")
    front, _, body = store.read_item(item_id)
    front = ItemFrontmatter.model_validate({**front.model_dump(), "custom_property": "portable"})
    assert parse_markdown_item(render_markdown_item(front, body)) == (front, body)
    for raw in ("no frontmatter", "---\ninvalid: [\n---\n", "---\nwrong: fields\n---\n"):
        with pytest.raises(KeepError):
            parse_markdown_item(raw)


def test_slug_collisions_are_numbered() -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    first = save_fixture(store)
    second = save_fixture(store, source="https://example.test/beta")
    third = save_fixture(store, source="https://example.test/gamma")
    assert [first, second, third] == ["2026-12-01-alpha", "2026-12-01-alpha-2", "2026-12-01-alpha-3"]


def test_concurrent_machines_never_overwrite_same_slug(hermetic: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib.init_library()
    barrier = Barrier(2)
    mkdir = LocalStorageBackend.mkdir

    def synchronized_mkdir(backend: LocalStorageBackend, rel_path: str, exist_ok: bool = True) -> None:
        if rel_path == "items/2026-12-01-alpha" and not exist_ok:
            barrier.wait(timeout=10)
        mkdir(backend, rel_path, exist_ok)

    monkeypatch.setattr(LocalStorageBackend, "mkdir", synchronized_mkdir)

    def save_one(source: str) -> str:
        store = LibraryStore(LocalStorageBackend(hermetic))
        return save_fixture(store, source=source, body=source)

    with ThreadPoolExecutor(max_workers=2) as executor:
        ids = list(executor.map(save_one, ["https://example.test/first", "https://example.test/second"]))
    assert set(ids) == {"2026-12-01-alpha", "2026-12-01-alpha-2"}
    store = LibraryStore(open_backend())
    assert {store.read_item(item_id)[2] for item_id in ids} == {
        "https://example.test/first",
        "https://example.test/second",
    }


async def test_dedup_refresh_archives_and_preserves_enrichment_and_moments(hermetic: Path) -> None:
    lib.init_library()
    result = await lib.save_source(
        capture="# Test\n\nOriginal optics", source="https://example.test/post?utm_source=test"
    )
    store = LibraryStore(open_backend())
    front, meta, body = store.read_item(result.item_id)
    front.summary, front.tags, front.related = "Existing summary", ["optics"], ["[[reference]]"]
    front.media_file = "assets/media.mp4"
    meta.assets.append(AssetRecord(local_path="assets/moments/kept.png", role="moment_frame"))
    store.backend.write_bytes_atomic(f"items/{front.id}/assets/moments/kept.png", b"moment")
    store.write_item_update(front, meta, body)
    document = (hermetic / result.markdown_path).read_bytes()
    sidecar = (hermetic / f"items/{front.id}/metadata.json").read_bytes()
    duplicate = await lib.save_source(capture="# Different\n\nDo not overwrite", source="https://example.test/post")
    assert duplicate.status == "already_saved"
    assert (hermetic / result.markdown_path).read_bytes() == document
    unchanged = await lib.save_source(
        capture="# Test\n\nOriginal optics", source="https://example.test/post", refresh=True
    )
    assert unchanged.status == "unchanged"
    assert not list(hermetic.rglob("history/*.md"))
    refreshed = await lib.save_source(
        capture="# Test\n\nUpdated optics", source="https://example.test/post", refresh=True
    )
    assert refreshed.status == "refreshed"
    assert refreshed.prior_snapshot
    assert (hermetic / refreshed.prior_snapshot).read_bytes() == document
    updated, metadata, new_body = store.read_item(front.id)
    assert (updated.tags, updated.summary, updated.related, updated.media_file) == (
        front.tags,
        front.summary,
        front.related,
        front.media_file,
    )
    assert metadata.history[0].snapshot_path == refreshed.prior_snapshot
    assert (hermetic / metadata.history[0].metadata_path).read_bytes() == sidecar
    assert metadata.assets[0].local_path == "assets/moments/kept.png"
    assert (hermetic / f"items/{front.id}/assets/moments/kept.png").read_bytes() == b"moment"
    assert "Updated optics" in new_body
    assert len(store.list_item_ids()) == 1


def test_two_machines_sync_same_shared_library_without_shared_database(
    hermetic: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = lib.init_library()
    store = LibraryStore(open_backend())
    item_id = save_fixture(store, tags=["optics", "reference"])
    first = lib.sync_index()
    assert first.added == 1
    assert Path(first.cache_path).is_relative_to(tmp_path / "cache")
    monkeypatch.setenv("KEEP_CACHE_DIR", str(tmp_path / "second-machine-cache"))
    second = lib.sync_index()
    assert second.added == 1
    assert second.cache_path != first.cache_path
    assert lib.search_library("optics").hits[0].item_id == item_id
    assert load_vocabulary(marker.library_id) == {"optics": 1, "reference": 1}
    assert not list(hermetic.rglob("*.sqlite*"))
    shutil.rmtree(tmp_path / "second-machine-cache")
    assert lib.sync_index(rebuild=True).added == 1
    assert lib.search_library("optics").total == 1


def test_incremental_sync_parses_only_changes_and_removes_deleted(hermetic: Path) -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    item_id = save_fixture(store)
    cache = IndexCache(store.require_sentinel().library_id)
    assert cache.sync(store).added == 1
    with patch.object(store, "read_item", wraps=store.read_item) as read:
        assert cache.sync(store).updated == 0
        read.assert_not_called()
        front, metadata, body = store.read_item(item_id)
        front.tags = ["new-tag"]
        store.write_item_update(front, metadata, body)
        read.reset_mock()
        assert cache.sync(store).updated == 1
        read.assert_called_once_with(item_id)
    assert load_vocabulary(cache.library_id) == {"new-tag": 1}
    shutil.rmtree(hermetic / f"items/{item_id}")
    assert cache.sync(store).removed == 1
    assert cache.search(store).total == 0
    assert load_vocabulary(cache.library_id) == {}


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"tag": "optics"}, 1),
        ({"tag": "missing"}, 0),
        ({"author": "fixture"}, 2),
        ({"author": "missing"}, 0),
        ({"site": "example.test"}, 2),
        ({"site": "other.test"}, 0),
        ({"source_type": "article"}, 2),
        ({"source_type": "pdf"}, 0),
        ({"since": "2026-12-02"}, 1),
        ({"until": "2026-12-01"}, 1),
        ({"since": "2026-12-01", "until": "2026-12-01"}, 1),
        ({"has_images": True}, 1),
        ({"has_images": False}, 1),
    ],
)
def test_search_all_filters(filters: dict, expected: int) -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    save_fixture(store, tags=["optics"], images=True)
    save_fixture(
        store, item_id="2026-12-03-beta", title="Beta", source="https://example.test/beta", published="2026-12-03"
    )
    assert lib.search_library("optics", **filters).total == expected


def test_bm25_sort_limit_url_and_invalid_query() -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    alpha = save_fixture(store, title="Alpha optics", body="optics " * 40)
    beta = save_fixture(
        store,
        item_id="2026-12-03-beta",
        title="Beta",
        source="https://example.test/beta",
        published="2026-12-03",
        body="optics and other research",
    )
    result = lib.search_library("optics")
    assert result.total == 2
    assert result.hits[0].score < 0
    assert result.hits[0].score <= result.hits[1].score
    assert lib.search_library(sort="alpha").hits[0].item_id == alpha
    assert lib.search_library(sort="chronological").hits[0].item_id == beta
    assert len(lib.search_library(limit=1).hits) == 1
    assert lib.search_library(limit=0).total == 2
    assert lib.search_library(url="https://example.test/alpha?utm_source=x").hits[0].item_id == alpha
    assert lib.search_library(url="https://example.test/missing").total == 0
    with pytest.raises(KeepError, match="FTS"):
        lib.search_library('"unclosed')
    with pytest.raises(KeepError):
        lib.search_library(limit=-1)


def test_bounded_slices_and_sections() -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    body = "# Intro\n\nHello optics.\n\n## Details\n\nLens text.\n\n# Next\n\nOther."
    item_id = save_fixture(store, body=body)
    result = lib.get_item(item_id, offset=2, limit=5)
    assert result.content == body[2:7]
    assert result.total_chars == len(body)
    assert result.truncated
    section = lib.get_item(item_id, section="Intro")
    assert "Lens text" in section.content
    assert "# Next" not in section.content
    assert section.total_chars < len(body)
    assert lib.get_item(item_id, offset=9999).content == ""
    with pytest.raises(KeepError, match="Section"):
        lib.get_item(item_id, section="missing")
    with pytest.raises(KeepError):
        read_slice(store, item_id, offset=-1)
    assert lib.list_items().items[0].item_id == item_id


def test_cache_cannot_be_configured_inside_library(hermetic: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib.init_library()
    monkeypatch.setenv("KEEP_CACHE_DIR", str(hermetic / "cache"))
    with pytest.raises(KeepError, match="inside the shared"):
        lib.search_library()
    assert not list(hermetic.rglob("*.sqlite*"))
