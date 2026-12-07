"""Storage boundary and multi-machine cache safety."""

from contextlib import contextmanager
import hashlib
import json
import ntpath
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from keyring.errors import NoKeyringError
import pytest

from keep import lib
from keep.media import youtube
from keep.schemas import AssetRecord, ChapterInfo, KeepError, WatchRecord
from keep.storage import config, credentials
from keep.storage.backend import LocalStorageBackend, SmbStorageBackend, open_backend
from keep.storage.library import LibraryStore, canonicalize_url, slugify_item_id

pytestmark = pytest.mark.usefixtures("hermetic")


def test_config_resolution_and_atomic_config(hermetic: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert config.resolve_library() == str(hermetic)
    assert config.resolve_library("explicit") == "explicit"
    monkeypatch.delenv("KEEP_LIBRARY")
    assert config.load_user_config() == {}
    config.save_user_config({"default_library": "saved"})
    assert config.resolve_library() == "saved"
    config.save_user_config({})
    monkeypatch.setattr(config, "user_data_dir", lambda app: "/data/keep")
    assert config.resolve_library() == "/data/keep/library"
    assert config.config_dir().name == "config"
    assert config.cache_dir().name == "cache"
    assert config.state_dir().name == "state"
    assert not list(config.config_dir().glob("*.tmp.*"))


def test_corrupt_config_fails_loudly() -> None:
    config.save_user_config({})
    (config.config_dir() / "config.json").write_text("[]")
    with pytest.raises(KeepError, match="configuration"):
        config.load_user_config()


def test_init_is_idempotent_and_plain_files_only(hermetic: Path) -> None:
    result = lib.init_library()
    sentinel_bytes = (hermetic / ".keep-library.json").read_bytes()
    repeated = lib.init_library()
    assert result.created
    assert not repeated.created
    assert result.library_id == repeated.library_id
    assert (hermetic / ".keep-library.json").read_bytes() == sentinel_bytes
    assert sorted(path.name for path in hermetic.iterdir()) == [".keep-library.json", "items", "watches"]
    assert not list(hermetic.rglob("*.sqlite"))
    assert lib.storage_status().initialized


async def test_dropped_mount_never_becomes_empty_library(hermetic: Path) -> None:
    lib.init_library()
    (hermetic / ".keep-library.json").unlink()
    operations = [
        lambda: lib.search_library(),
        lambda: lib.list_items(),
        lambda: lib.get_item("missing"),
        lambda: lib.sync_index(),
    ]
    for operation in operations:
        with pytest.raises(KeepError) as failure:
            operation()
        assert failure.value.code == "library-not-initialized"
        assert "network/NAS" in str(failure.value)
        assert "keep init" in str(failure.value)
    with pytest.raises(KeepError) as failure:
        await lib.save_source(capture="# Complete source")
    assert failure.value.code == "library-not-initialized"
    assert list((hermetic / "items").iterdir()) == []


def test_atomic_replace_never_exposes_partial_content(hermetic: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = LocalStorageBackend(hermetic.as_uri())
    backend.write_bytes_atomic("items/example.txt", b"before")
    replace = Path.replace
    observed = []

    def inspect(path: Path, target: Path) -> Path:
        assert ".tmp." in path.name
        observed.append(target.read_bytes())
        assert path.read_bytes() == b"after"
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", inspect)
    backend.write_bytes_atomic("items/example.txt", b"after")
    assert observed == [b"before"]
    assert backend.read_bytes("items/example.txt") == b"after"
    info = backend.stat("items/example.txt")
    assert info is not None
    assert info.size == 5
    assert backend.stat("missing") is None
    assert backend.is_dir("items")
    assert backend.list_dir("items") == ["example.txt"]
    assert not list(hermetic.rglob("*.tmp.*"))
    backend.delete("items/example.txt")
    assert not backend.exists("items/example.txt")


def test_failed_atomic_write_preserves_original(hermetic: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = LocalStorageBackend(hermetic)
    backend.write_bytes_atomic("example", b"before")

    def fail(path: Path, target: Path) -> Path:
        raise PermissionError("write refused")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(KeepError, match="Storage access"):
        backend.write_bytes_atomic("example", b"after")
    assert backend.read_bytes("example") == b"before"
    assert not list(hermetic.glob("*.tmp.*"))


@pytest.mark.parametrize("path", ["../escape", "/absolute", "assets/../../escape", "C:\\escape", "a\\b"])
def test_backend_refuses_traversal(hermetic: Path, path: str) -> None:
    with pytest.raises(KeepError, match="inside the library"):
        LocalStorageBackend(hermetic).write_bytes_atomic(path, b"no")


def test_backend_refuses_symlink_escape(hermetic: Path, tmp_path: Path) -> None:
    hermetic.mkdir()
    (hermetic / "escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(KeepError, match="symlink"):
        LocalStorageBackend(hermetic).write_bytes_atomic("escape/file", b"no")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "HTTPS://Example.TEST/post/?utm_source=x&fbclid=x&gclid=x&mc_cid=x&mc_eid=x&ref=foo",
            "https://example.test/post",
        ),
        (
            "https://youtube.com/watch?v=id&list=playlist&utm_medium=x",
            "https://www.youtube.com/watch?list=playlist&v=id",
        ),
        ("https://medium.com/post?source=home", "https://medium.com/post"),
        ("https://example.test/", "https://example.test/"),
    ],
)
def test_canonical_urls_preserve_identity(url: str, expected: str) -> None:
    assert canonicalize_url(url) == expected


def test_slug_length_and_dates() -> None:
    result = slugify_item_id("A / safe: title?! " * 20, "", "2026-12-06T00:00:00Z")
    assert result.startswith("2026-12-06-a-safe-title")
    assert len(result) <= 91
    assert canonicalize_url("https://example.test/post?source=identity") == "https://example.test/post?source=identity"


def test_watch_roundtrip() -> None:
    lib.init_library()
    store = LibraryStore(open_backend())
    record = WatchRecord(
        id="test-feed", name="Fixture feed", url="https://example.test/feed", kind="feed", created_at="2026-12-06"
    )
    store.write_watch(record)
    assert store.read_watch(record.id) == record
    assert store.list_watches() == [record]
    store.delete_watch(record.id)
    assert store.list_watches() == []


def test_keyring_normalization_and_environment_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    vault: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(
        credentials.keyring, "set_password", lambda service, target, value: vault.__setitem__((service, target), value)
    )
    monkeypatch.setattr(credentials.keyring, "get_password", lambda service, target: vault.get((service, target)))
    monkeypatch.setattr(
        credentials.keyring, "delete_password", lambda service, target: vault.pop((service, target), None)
    )
    credentials.store_smb_credentials(
        "smb://account@HOST/Share/folder", "fixture-user", "fixture-password", "fixture-domain"
    )
    assert ("keep-smb", "smb://host/share") in vault
    stored = credentials.load_smb_credentials("smb://host/share/another")
    assert stored is not None
    assert stored.username == "fixture-user"
    assert stored.password == "fixture-password"
    assert "fixture-password" not in repr(stored)
    monkeypatch.setenv("KEEP_STORAGE_USERNAME", "headless")
    monkeypatch.setenv("KEEP_STORAGE_PASSWORD", "headless-secret")
    monkeypatch.setenv("KEEP_STORAGE_DOMAIN", "headless-domain")
    fallback = credentials.load_smb_credentials("smb://host/share")
    assert fallback is not None
    assert fallback.source == "environment"
    assert fallback.username == "headless"
    credentials.clear_smb_credentials("smb://host/share")
    assert vault == {}


def test_headless_keyring_failure_has_safe_remedy(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object) -> None:
        raise NoKeyringError("private detail")

    monkeypatch.setattr(credentials.keyring, "get_password", fail)
    monkeypatch.setattr(credentials.keyring, "set_password", fail)
    assert credentials.load_smb_credentials("smb://host/share") is None
    with pytest.raises(KeepError) as failure:
        credentials.store_smb_credentials("smb://host/share", "fixture", "fixture-secret")
    assert "KEEP_STORAGE_PASSWORD" in str(failure.value)
    assert "fixture-secret" not in str(failure.value)


@pytest.mark.parametrize("uri", ["smb://host", "smb:///share", "smb://u:p@host/share"])
def test_smb_invalid_urls(uri: str) -> None:
    with pytest.raises(KeepError):
        SmbStorageBackend(uri)


def test_smb_auth_failure_never_exposes_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    import smbclient

    monkeypatch.setenv("KEEP_STORAGE_USERNAME", "fixture")
    monkeypatch.setenv("KEEP_STORAGE_PASSWORD", "fixture-secret")
    monkeypatch.setattr(smbclient, "register_session", Mock(side_effect=OSError("fixture-secret")))
    with pytest.raises(KeepError) as failure:
        SmbStorageBackend("smb://host/share").exists("")
    assert failure.value.code == "storage-auth-failed"
    assert "keep storage auth" in str(failure.value)
    assert "fixture-secret" not in str(failure.value)


def test_smb_mocked_atomic_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import smbclient

    monkeypatch.setenv("KEEP_STORAGE_USERNAME", "fixture")
    monkeypatch.setenv("KEEP_STORAGE_PASSWORD", "fixture-secret")
    monkeypatch.setenv("KEEP_STORAGE_DOMAIN", "domain")
    session = Mock()
    monkeypatch.setattr(smbclient, "register_session", session)

    def path(raw: str) -> Path:
        return tmp_path / "remote" / Path(*raw.strip("\\").split("\\"))

    @contextmanager
    def open_file(raw: str, mode: str):
        with path(raw).open(mode) as stream:
            yield stream

    rename_calls = []

    def replace(old: str, new: str) -> None:
        rename_calls.append((old, new))
        path(old).replace(path(new))

    monkeypatch.setattr(smbclient, "open_file", open_file)
    monkeypatch.setattr(smbclient, "makedirs", lambda raw, exist_ok: path(raw).mkdir(parents=True, exist_ok=exist_ok))
    monkeypatch.setattr(smbclient, "replace", replace)
    monkeypatch.setattr(smbclient, "listdir", lambda raw: [entry.name for entry in path(raw).iterdir()])
    monkeypatch.setattr(smbclient, "stat", lambda raw: path(raw).stat())
    monkeypatch.setattr(smbclient, "remove", lambda raw: path(raw).unlink())
    monkeypatch.setattr(
        smbclient, "path", SimpleNamespace(exists=lambda raw: path(raw).exists(), isdir=lambda raw: path(raw).is_dir())
    )
    backend = SmbStorageBackend("smb://account@HOST/Share/subpath")
    assert backend.root == ntpath.join("\\\\host", "Share", "subpath")
    assert backend.resolve_local_path("item") is None
    backend.mkdir("")
    backend.write_bytes_atomic("a/file", b"first")
    backend.write_bytes_atomic("a/file", b"second")
    assert backend.read_bytes("a/file") == b"second"
    assert backend.list_dir("a") == ["file"]
    info = backend.stat("a/file")
    assert info is not None
    assert info.size == 6
    assert backend.stat("missing") is None
    assert all(".tmp." in old and new.endswith("\\file") for old, new in rename_calls)
    session.assert_called_with("host", username="domain\\fixture", password="fixture-secret", port=445)
    backend.delete("a/file")
    assert not backend.exists("a/file")
    result = LibraryStore(backend).init_library()
    assert result.backend == "smb"
    assert json.loads(backend.read_bytes(".keep-library.json"))["library_id"] == result.library_id


def test_smb_atomic_write_falls_back_to_backup_swap_on_samba_replace_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import smbclient

    monkeypatch.setenv("KEEP_STORAGE_USERNAME", "fixture")
    monkeypatch.setenv("KEEP_STORAGE_PASSWORD", "fixture-secret")
    monkeypatch.setattr(smbclient, "register_session", Mock())

    def path(raw: str) -> Path:
        return tmp_path / "remote" / Path(*raw.strip("\\").split("\\"))

    @contextmanager
    def open_file(raw: str, mode: str):
        with path(raw).open(mode) as stream:
            yield stream

    def fail_overwrite(old: str, new: str) -> None:
        if path(new).exists():
            raise OSError("STATUS_ACCESS_DENIED")
        path(old).replace(path(new))

    monkeypatch.setattr(smbclient, "open_file", open_file)
    monkeypatch.setattr(smbclient, "makedirs", lambda raw, exist_ok: path(raw).mkdir(parents=True, exist_ok=exist_ok))
    monkeypatch.setattr(smbclient, "replace", fail_overwrite)
    monkeypatch.setattr(smbclient, "rename", lambda old, new: path(old).rename(path(new)))
    monkeypatch.setattr(smbclient, "listdir", lambda raw: [entry.name for entry in path(raw).iterdir()])
    monkeypatch.setattr(smbclient, "remove", lambda raw: path(raw).unlink())
    monkeypatch.setattr(
        smbclient, "path", SimpleNamespace(exists=lambda raw: path(raw).exists(), isdir=lambda raw: path(raw).is_dir())
    )
    backend = SmbStorageBackend("smb://host/Share/keep")
    backend.write_bytes_atomic("items/note/note.md", b"version-1")
    backend.write_bytes_atomic("items/note/note.md", b"version-2")
    assert backend.read_bytes("items/note/note.md") == b"version-2"
    assert backend.list_dir("items/note") == ["note.md"]


async def test_init_set_default_persists_and_connects_second_machine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from typer.testing import CliRunner

    from keep.cli import app
    from keep.storage.config import load_user_config

    monkeypatch.delenv("KEEP_LIBRARY", raising=False)
    shared = tmp_path / "nas-home" / "keep"
    machine1_cfg = tmp_path / "m1-cfg"
    machine1_cache = tmp_path / "m1-cache"
    monkeypatch.setenv("KEEP_CONFIG_DIR", str(machine1_cfg))
    monkeypatch.setenv("KEEP_CACHE_DIR", str(machine1_cache))

    # Plain init without --set-default does not persist default_library.
    other = tmp_path / "other-lib"
    plain = lib.init_library(other)
    assert plain.created is True
    assert plain.default_saved is False
    assert load_user_config().get("default_library") is None

    # init --set-default creates the subfolder and persists default_library.
    first = lib.init_library(shared, set_default=True)
    assert first.created is True
    assert first.default_saved is True
    assert load_user_config()["default_library"] == str(shared)

    # Save an item using the persisted default library (no library= argument).
    saved = await lib.save_source(capture=b"# Shared Note\n\nSaved from machine one.", format="md", title="Shared Note")
    assert saved.status == "saved"

    # Second machine with fresh config and cache connects via CLI `keep init --library ... --set-default`.
    machine2_cfg = tmp_path / "m2-cfg"
    machine2_cache = tmp_path / "m2-cache"
    monkeypatch.setenv("KEEP_CONFIG_DIR", str(machine2_cfg))
    monkeypatch.setenv("KEEP_CACHE_DIR", str(machine2_cache))

    runner = CliRunner()
    res = runner.invoke(app, ["init", "--library", str(shared), "--set-default", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["created"] is False
    assert payload["default_saved"] is True
    assert payload["library_id"] == first.library_id

    # Subsequent CLI list works with no --library flag and sees machine 1's saved item.
    listed = runner.invoke(app, ["list", "--json"])
    assert listed.exit_code == 0, listed.output
    list_data = json.loads(listed.stdout)
    assert list_data["total"] == 1
    assert list_data["items"][0]["item_id"] == saved.item_id


@pytest.mark.parametrize("identical_body", [False, True])
async def test_note_to_video_refresh_preserves_identity_history_enrichment_and_media(
    hermetic: Path,
    monkeypatch: pytest.MonkeyPatch,
    identical_body: bool,
) -> None:
    lib.init_library()
    url = "https://www.youtube.com/watch?v=fixture"
    saved = await lib.save_source(url, capture="## Transcript\n\nOriginal text.\n", title="Imported note")
    assert saved.source_type == "note"
    assert any("plain note" in warning and "--refresh" in warning for warning in saved.warnings)
    store = LibraryStore(open_backend())
    front, metadata, body = store.read_item(saved.item_id)
    front.summary = "Retained summary"
    front.tags = ["optics"]
    front.related = ["[[another-item]]"]
    front.__pydantic_extra__ = {"custom_field": "retained"}
    front.media_file = "assets/media/source.mp4"
    metadata.enrichment_history = [{"action": "enriched", "model": "fixture/model"}]
    moment = "assets/moments/00m02s.png"
    metadata.assets = [
        AssetRecord(local_path=moment, role="moment_frame", timestamp_seconds=2),
        AssetRecord(local_path=front.media_file, role="video"),
    ]
    body += "\n## Saved Moments\n\n![Saved moment](assets/moments/00m02s.png)\n"
    front.content_hash = metadata.content_hash = hashlib.sha256(body.encode()).hexdigest()
    for asset in metadata.assets:
        store.backend.write_bytes_atomic(f"items/{front.id}/{asset.local_path}", b"retained bytes")
    store.write_item_update(front, metadata, body)
    before_md = store.backend.read_bytes(store.markdown_path(front.id))
    before_meta = store.backend.read_bytes(f"items/{front.id}/metadata.json")
    new_body = body if identical_body else "## Transcript\n\nFull video transcript.\n"

    def acquire(*args: object, **kwargs: object) -> youtube.MediaContent:
        content = youtube.MediaContent(
            new_body,
            "Actual video title",
            url,
            "yt-dlp",
            source_type="video",
            author="Fixture Studio",
            published="2026-12-01",
        )
        content.video_fields = {
            "video_id": "fixture",
            "channel_id": "UCfixture",
            "duration_seconds": 20,
            "captions_vtt": "source.vtt",
            "transcript_source": "manual",
            "moment_link_template": url + "&t={seconds}s",
            "chapters_count": 1,
        }
        content.vtt = "WEBVTT\n\n00:00.000 --> 00:02.000\nFull video transcript.\n"
        content.chapters = [ChapterInfo(index=1, title="Opening", start_time=0)]
        content.media_metadata = {**content.video_fields, "auth_mode": kwargs["auth_mode"]}
        return content

    monkeypatch.setattr(youtube, "acquire_media", acquire)
    refreshed = await lib.save_source(url, refresh=True)
    assert refreshed.status == "refreshed"
    assert refreshed.item_id == saved.item_id
    current, current_meta, current_body = store.read_item(saved.item_id)
    assert current.source_type == "video"
    assert current.video_id == "fixture"
    assert current.title == "Actual video title"
    assert current.model_extra == {"custom_field": "retained"}
    assert (current.summary, current.tags, current.related) == (front.summary, front.tags, front.related)
    assert current_meta.enrichment_history == metadata.enrichment_history
    assert current.media_file == front.media_file
    assert current_meta.extra["media_file"] == front.media_file
    assert "## Saved Moments" in current_body
    assert current_body.count("## Saved Moments") == 1
    assert "![Saved moment]" in current_body
    assert current_meta.assets == metadata.assets
    assert len(current_meta.history) == 1
    entry = current_meta.history[0]
    assert entry.snapshot_path == refreshed.prior_snapshot
    assert store.backend.read_bytes(entry.snapshot_path) == before_md
    assert store.backend.read_bytes(entry.metadata_path) == before_meta
    assert (hermetic / "items" / saved.item_id / "source.vtt").is_file()
    for asset in metadata.assets:
        assert store.backend.read_bytes(f"items/{front.id}/{asset.local_path}") == b"retained bytes"
    if identical_body:
        assert metadata.content_hash == current_meta.content_hash
    assert lib.search_library(url=url).hits[0].source_type == "video"


@pytest.mark.parametrize(
    "update",
    [
        {"source_type": "video"},
        {"video_id": "fixture"},
        {"captions_vtt": "source.vtt"},
        {"transcript_source": "supplied"},
    ],
)
async def test_identical_hash_refresh_detects_structured_metadata_changes(update: dict) -> None:
    lib.init_library()
    saved = await lib.save_source(capture="# Note\n\nText.\n")
    store = LibraryStore(open_backend())
    front, metadata, body = store.read_item(saved.item_id)
    result = store.save_item(front.model_copy(update=update), metadata, body, refresh=True)
    assert result.status == "refreshed"
    current = store.read_item(saved.item_id)
    assert current[1].history
    repeated = store.save_item(current[0], current[1], current[2], refresh=True)
    assert repeated.status == "unchanged"
