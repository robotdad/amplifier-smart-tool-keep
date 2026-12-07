# Library Reference

Every capability of Keep is reachable from `keep.lib`.
All other surfaces, including the CLI, are thin wrappers over the library and add no capability of their own.

A failure the library can name raises `KeepError` from `keep.schemas`, with a stable `code` to branch on, a `message`, and a `remedy`.

## Phase 1 deterministic capabilities

All functions below are in `keep.lib`. `library` accepts a local path, `file://` URI,
or authenticated `smb://host/share/subpath`. Omission resolves KEEP_LIBRARY,
saved user config `default_library`, then the platform user data directory.
Initialize only genuinely new storage. Every item/index operation requires the
library marker and fails loudly on a missing or potentially disconnected mount.

### init

`init_library(library=None, create_parents=True) -> InitResult` creates
`.keep-library.json`, `items/`, and `watches/`. Repeated calls return the same identity.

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
source=None, title=None, author=None, capture=None, format=None, enrich=False) -> SaveResult`
saves a direct web URL or HTML/MHTML/PDF/Markdown/text capture. `capture` accepts raw
bytes or text; `format` selects its format (default Markdown). Paths use `target`
or `from_file`. `source` pairs a capture with a canonical URL; title/author override
extraction. Images are local relative assets with provenance and explicit failures.
PDFs need extractable text; scanned PDFs require caller-supplied OCR.

Duplicate URLs return `already_saved` without fetching or overwriting. Refresh returns
`unchanged`, or archives prior Markdown/provenance before `refreshed`, carrying forward
summary, tags, related links and saved media/moments. `enrich=True` completes the save
with `enriched=False` and an explicit skip reason in Phase 1. Native YouTube, browser
acquisition and model-backed enrichment are later phases, not silently substituted.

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
Every agent runs with full access and no approval prompts. Without a workspace it works in a new temporary folder, removed when the run ends.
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
