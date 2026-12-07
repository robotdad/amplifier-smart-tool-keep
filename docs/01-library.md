# Library Reference

Every capability of Keep is reachable from `keep.lib`.
All other surfaces, including the CLI, are thin wrappers over the library and add no capability of their own.

A failure the library can name raises `KeepError` from `keep.schemas`, with a stable `code` to branch on, a `message`, a `remedy`, and optional `details` (empty dict by default).

## Deterministic capabilities

All functions below are in `keep.lib`. `library` accepts a local path, `file://` URI,
or authenticated `smb://host/share/subpath`. Omission resolves KEEP_LIBRARY,
saved user config `default_library`, then the platform user data directory.
Initialize only genuinely new storage. Every item/index operation requires the
library marker and fails loudly on a missing or potentially disconnected mount.

### init

`init_library(library=None, create_parents=True, set_default=False) -> InitResult` creates
`.keep-library.json`, `items/`, and `watches/`. Repeated calls return the same identity
(`created=False`) without overwriting existing items. When `set_default=True`, the resolved
library location is persisted as `default_library` in per-user config (`default_saved=True`),
which also lets a new machine connect cleanly to an existing shared library. Always point Keep
at a dedicated subfolder (such as `<nas-home>/keep`) rather than a general home directory.

### storage

`storage_status(library=None) -> StorageStatus` inspects reachability and identity.
`storage_auth(library=None, username=None, password=None, domain=None) -> StorageStatus`
saves SMB credentials in the native keyring and tests access. Missing arguments
resolve from KEEP_STORAGE_USERNAME, KEEP_STORAGE_PASSWORD and KEEP_STORAGE_DOMAIN.
Environment credentials override the keyring. `storage_clear(library=None) -> StorageStatus`
removes keyring credentials without changing environment variables or probing reachability.
No credentials are written to library files.

### doctor

`await run_doctor(library=None) -> DoctorReport` checks required library health
and optional media, browser and provider prerequisites without making model calls.
Individual checks distinguish configuration, reachability and unverified pairing.

### save

`await save_source(target=None, library=None, refresh=False, from_file=None,
source=None, title=None, author=None, capture=None, format=None, enrich=False,
image_format="jpg", chapter_offset=0.0, include_chapters=True, keep_video=False,
keep_audio=False, cookies_file=None, languages=None, transport="auto", pacer=None,
agent_provider=None, model=None, reasoning_effort=None, intelligence=None,
transcript_file=None) -> SaveResult`
saves a direct web URL or HTML/MHTML/PDF/Markdown/text capture. `capture` accepts raw
bytes or text; `format` selects its format (default Markdown). Paths use `target`
or `from_file`. `source` pairs a capture with a canonical URL; title/author override
extraction. Images are local relative assets with provenance and explicit failures.
PDFs need extractable text; scanned PDFs require caller-supplied OCR.

Duplicate URLs return `already_saved` without fetching or overwriting. Refresh returns
`unchanged`, or archives prior Markdown/provenance before `refreshed`, carrying forward
summary, tags, related links and saved media/moments. `enrich=True` attempts enrichment;
missing intelligence/credentials leaves the save successful with enriched=False,
an explicit skip reason and stderr remediation. Dedicated enrich fails loudly.
transport selects auto/direct/browser-bridge/browser-profile. Auto tries direct first,
then a reachable live bridge or existing profile. Inject a PolitePacer to share custom
delays (default 2-4 seconds) across sequential browser navigation.

Media URLs capture complete yt-dlp metadata, manual-first captions (languages
defaults to ["en"]), raw source.vtt, title card and every chapter keyframe.
image_format selects jpg (quality 90) or lossless png; chapter_offset nudges
chapter timestamps within the duration and include_chapters=False skips images.
Stream seeking never forces full-video storage; unavailable seeking can use
storyboards with recorded provenance. Missing captions/assets produce warnings.
keep_video/keep_audio opt into assets/media/ downloads. Either accepts an existing
URL or item ID to add media without replacing enrichment, moments or history.
cookies_file is an optional user-supplied Netscape cookies path, taking precedence over
transport. Auto uses saved per-user YouTube cookies, then KEEP_YOUTUBE_COOKIES_FILE,
then anonymous access. transport="direct" explicitly goes anonymous unless cookies_file
is passed. transport="browser-profile" requires an existing signed-in Keep profile,
exporting its cookies to an ephemeral 0600 file deleted in finally, including on failure.
browser-bridge is explicitly unsupported for yt-dlp media. Rejected/expired cookies fail
loudly without anonymous fallback, including refresh and retroactive media downloads.

transcript_file accepts a UTF-8 path with a media URL, not from_file/capture or a non-media
URL. It resolves video metadata, title card and chapters but skips remote captions.
Genuine WebVTT stores source.vtt and clean prose; other text stays verbatim in Transcript,
with captions_vtt=None. Both set transcript_source="supplied" and record format and SHA-256
in metadata.extra. A from_file/capture import paired with YouTube instead warns that it is
a plain note. refresh=True upgrades it to video, even with identical body text, retaining
item_id, archived Markdown/provenance, extra frontmatter, enrichment and media/moments.

Absent tracks warn; a failed existing caption fetch aborts without modifying a saved item.
Media KeepError.details carries stage (metadata/captions/thumbnail/storyboard/download),
http_status, retry_after_seconds (only from an actual Retry-After response header),
retryable and auth_mode, never cookies or signed query URLs. Resource HTTP 429 retries
are bounded to two by default, waiting server Retry-After or exponential backoff, capped
at 10 seconds per wait. Authentication failures are not retried.

### frames

`extract_frames(item_id, at=None, time_range=None, every_seconds=None, matching=None,
image_format="jpg", force=False, cookies_file=None, library=None) -> FramesResult`
accepts timestamps (a scalar, list, or comma-separated string), a start-end range
(or pair) with a positive interval, and/or a caption phrase. Times accept HH:MM:SS,
MM:SS or seconds; intervals also accept a trailing s. Range endpoints are inclusive.
Frames include deep-links, transcript context and extraction provenance. No phrase
matches returns an empty list. Existing moments of the requested format within
1.0 seconds are reused unless force=True. Local media always wins over network
resolution. New explicit frames require ffmpeg. Durable files are atomically
replaced and the local index synced, with rollback on an update failure.

### yt-search

`youtube_search(query, max_results=10, order="relevance", duration=None,
published_after=None, published_before=None, channel_id=None, region_code=None,
hd_only=False, video_caption=None, resource_type="video", page_token=None,
api_key=None, force_backend=None) -> YouTubeSearchResult` uses zero-quota yt-dlp
for simple keyword searches. Rich filters use YouTube Data API v3 with api_key
or YOUTUBE_API_KEY; channel_id accepts @handles. Orders are relevance, date,
viewCount, rating, title and videoCount. Duration accepts any/short/medium/long;
video_caption accepts any/closedCaption/none; resource_type accepts video/channel/
playlist. Dates use API ISO timestamps. Missing keys or forced ytdlp report
degraded_filters; API quota exhaustion reports ytdlp_fallback and quota_exhausted.
force_backend="api" without a key raises KeepError.

### watch

`watch_add(name, url, kind=None, author=None, library=None) -> WatchRecord`
auto-detects youtube_channel, structured feed, site_author or site; kind may
explicitly choose one. `watch_list(library=None) -> list[WatchRecord]` and
`watch_remove(watch_id, library=None) -> bool` read/remove individual watch files.
`await watch_check(watch_id=None, limit=None, library=None) -> WatchCheckResult`
checks feeds/channels sequentially without an API key, skipping seen and canonical
library URLs. limit bounds attempted saves across the run, including failures;
capped and remaining_candidates disclose truncation. Each confirmed save persists
its watermark immediately. Failures and unstructured sites never advance state.

### search

`search_library(query=None, library=None, url=None, tag=None, author=None, site=None,
source_type=None, since=None, until=None, has_images=None, sort="relevance", limit=20)
-> SearchResult` incrementally syncs local FTS5/BM25 before searching. Query uses FTS5
syntax. URL checks normalize tracking parameters. Tags match exactly (case-insensitive);
author matches case-insensitive text; site/type match exactly. Dates are inclusive
YYYY-MM-DD ranges on published date, falling back to collection date.
Sort is `relevance`, `chronological` (newest first), or `alpha`. Total is before limit.

### list

`list_items(library=None, limit=20, sort="chronological") -> ItemListResult` returns
bounded metadata entries and the total item count.

### get

`get_item(item_id, library=None, offset=0, limit=8000, section=None) -> ItemSliceResult`
returns frontmatter, assets, chapters and a bounded character slice. A section includes
the named heading and its descendants; offset is relative to that selection.

### index

`sync_index(library=None, rebuild=False) -> IndexResult` incrementally syncs or fully
reindexes durable files. Indexes and sorted tag vocabulary are per-machine files under
`platformdirs.user_cache_dir("keep")/<library_id>/`, never in shared storage.
KEEP_CONFIG_DIR, KEEP_CACHE_DIR and KEEP_STATE_DIR override the per-user directories.
Deleting the cache is safe; rebuilding requires no source acquisition.

## Authenticated browser readiness

`auth_status(site=None) -> AuthStatus` inspects live bridge/CDP reachability,
profile existence and optional Playwright installation, not authenticated membership.
`auth_site(site_url) -> AuthStatus` opens headed Chromium for direct user sign-in.
Non-interactive/no-display use fails with live bridge/capture alternatives. The profile
is KEEP_STATE_DIR/browser-profile (platform user state by default), never the library.

`import_youtube_cookies(raw=None, from_file=None) -> AuthStatus` accepts exactly one
input: a DevTools cookie: request header, full Copy as cURL, raw pairs, or Netscape
cookies.txt path. It atomically writes KEEP_STATE_DIR/cookies/youtube.txt with 0600
permissions and refuses placement inside a library. `clear_youtube_cookies() -> AuthStatus`
removes that export. AuthStatus includes youtube_cookies_path/youtube_cookies_saved;
existence is not proof of valid authentication. The CLI entry is
`keep auth youtube --import-cookies [--from-file PATH]` (stdin otherwise).
Export from a signed-in incognito/private window and close without logging out to avoid
YouTube cookie rotation. Alternatively `keep auth https://www.youtube.com` signs into
Keep's own profile for transport="browser-profile". Keep does not scrape OS-locked
browser cookie databases (such as Windows Edge/Chrome) or bypass their protections.

## Model-backed capabilities

Each async function accepts agent_provider=None, model=None, reasoning_effort=None,
intelligence=None. Selection goes through select_intelligence; default effort is low.
Injected Intelligence permits deterministic tests. Interrupted runs are cancelled.
These tasks disable built-in filesystem, shell and web tools: evidence is read-only
context assembled within the configured library/acquisition boundary.

`await enrich_item(item_id, library=None, ...) -> EnrichItemResult` reads bounded body,
metadata, existing IDs/titles and vocabulary.json. It adds grounded summary/tags,
optional cleaned title, and only existing related wikilinks, recording before/after
history and syncing the index without changing captions/assets/provenance.
`await enrich_items(item_id=None, unenriched=False, limit=None, library=None, ...)`
returns EnrichBatchResult with enriched/skipped/failed entries.

`await fetch_from_site(site, query=None, author=None, since=None, since_last=False,
watch_id=None, limit=None, dry_run=False, transport="auto", min_delay=2.0,
max_delay=4.0, library=None, ...) -> FetchResult` checks feeds first; browser discovery
uses observed links and sequential pacing. Dry-run leaves saved items and watches
untouched. Confirmed saves update seen URLs; only an uncapped complete batch advances
the date watermark. Caps disclose remaining known candidates; undiscovered pagination
counts are unknown, not a claim of completeness.

`await find_in_library(query, tag=None, author=None, site=None, source_type=None,
since=None, until=None, library=None, ...) -> FindResult` syncs first and supplies
bounded search results, item summaries and slices. Item IDs, verbatim excerpts,
timestamp links and existing saved keyframes are verified. Malformed or hallucinated
citations get one repair attempt, then invalid-find-output. Unsupported topics return
explicit gaps and no invented citations.

`await find_visual_frames(item_id, intent, image_format="jpg", max_frames=None,
cookies_file=None, library=None, ...) -> FindFramesResult` preflights ffmpeg and
verified vision support before extraction. VTT/chapter matches and evenly spaced
samples are inspected as actual images through AgentRequest.images. Refined moments
are inspected again. Only matching frames enter assets/moments/ and Saved Moments,
with grounded captions/deep-links, metadata and index updates. No matches saves nothing.

Per-user config keys enrich_body_chars (8000), find_context_items (20),
find_slice_chars (8000) and visual_coarse_candidates (9) control evidence bounds.
max_frames bounds saved results, not inspected coverage.

## Intelligence

Model-backed capabilities run through the `Intelligence` protocol in `keep.intelligence.interface`:

```python
class Intelligence(Protocol):
    implementation: str
    steering: Steering  # "mid-turn", "queued", or "restart"

    def preflight(self) -> None: ...
    async def start(self, request: AgentRequest) -> AgentRun: ...


class AgentRun(Protocol):
    session_id: str | None

    def events(self) -> AsyncIterator[AgentEvent]: ...
    async def steer(self, message: str) -> None: ...
    async def cancel(self) -> None: ...
    async def result(self) -> AgentResult: ...
```

`preflight` raises `KeepError` naming what to configure when the implementation cannot run.
`start` starts one agent and returns an `AgentRun` to stream its events, steer it, cancel it, or await its result. The request, event, and result models are in `keep.intelligence.schemas`.
Without a workspace an agent works in a new temporary folder, removed when the run ends.
Keep's bounded model-backed tasks set read_only=True, allowing only structured submission,
not the general adapter's optional built-in tools.
Setting `AgentRequest.resume` to an earlier `AgentResult.session_id` continues that session instead of starting a fresh one, so the agent keeps what it learned.

A model-backed library function is `async def`: it awaits `result()` and cancels the run if it is interrupted.

`resolve_intelligence(agent_provider)` returns a shipped implementation, one per agent provider, each installed through the extra of the same name:

- `amplifier-agent`: `AmplifierAgentIntelligence`, built on [Amplifier Agent](https://github.com/microsoft/amplifier-agent). The model is `<provider>/<model>`.

Without an agent provider named, the first installed in that order is used; one that is not installed raises `KeepError` with the command that installs it.
`select_intelligence(intelligence, agent_provider, model, DEFAULT_INTELLIGENCE_MODELS)` is what a capability calls: an injected `intelligence` wins, and `model` falls back to the agent provider's entry in `DEFAULT_INTELLIGENCE_MODELS`.
Another implementation is a module satisfying the protocol and a branch in that factory.

## Intelligence models

The models the model-backed capabilities support for the installed agent providers, with their reasoning efforts, and the default. The list is `INTELLIGENCE_MODELS` in `keep.schemas`, so it needs no sign-in.

```python
def list_intelligence_models() -> IntelligenceModels
```

## Manifest

The tool's `SMART_TOOL.md` as structured data: the frontmatter as fields, the Markdown below it as `Manifest.body`.

```python
def load_manifest() -> Manifest
```

## Skill

What an agent reads once it has decided to drive the tool: the manifest body and the capability list, wrapped so the reader knows where the tool's files are.
Naming a capability returns that capability's own skill instead: the same wrapper, a heading carrying the capability's name, whether it is deterministic or model-backed, and the Markdown in the `skills/` folder beside its code, which covers how to call it and what it returns.
The CLI's `--help` prints exactly this, the tool's at the root and the capability's on a command.
Raises `KeepError` when the name is not a capability, naming the ones that are.

```python
def skill(capability: str | None = None) -> str
```

The capabilities the skill lists, one entry each, driven by the same table the CLI is built from:

```python
class Capability(NamedTuple):
    name: str
    summary: str
    model_backed: bool
    skill: str
    resources: tuple[str, ...] = ()
```

- `name` and `summary`: the command's name and its line in the tool's capability list.
- `model_backed`: whether it runs through the `Intelligence` interface, which decides the kind shown in both skills.
- `skill`: the capability's skill body, a Markdown file relative to the installed package root, written without frontmatter, title, or kind line because the renderer supplies them.
- `resources`: the files that body refers to, relative to the installed package root, listed under `<skill_resources>` in the capability's skill. The block is omitted when there are none.

## Version

The installed package's version, from its metadata. The CLI's `--version` prints it.

```python
def version() -> str
```

## Adding a capability

A capability's code goes in `keep/capabilities/<name>/`, with its prompts and templates, and its own skill at `skills/skill_<capability>.md` in that folder, named on its row in `core/skill.py` `CAPABILITIES`, and `lib.py` gets a facade function that imports it and is the only caller of it.
Each capability of the library gets a section here: what it does and when to reach for it, the signature `lib.py` exposes, what each argument means, and what it returns or raises.
Model-backed capabilities say so, and take `agent_provider`, `model`, `reasoning_effort`, and `intelligence`. `model` defaults to the agent provider's entry in `DEFAULT_INTELLIGENCE_MODELS` and `reasoning_effort` to `DEFAULT_INTELLIGENCE_REASONING_EFFORT`, both from `keep.schemas`.
