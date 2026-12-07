from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

ReasoningEffort = Literal["low", "medium", "high", "xhigh", "max"]
AgentProvider = Literal["amplifier-agent"]
# Also the order an agent provider is picked in when none is named.
AGENT_PROVIDERS: tuple[AgentProvider, ...] = ("amplifier-agent",)

# Economical, fast, vision-capable default verified live via amplifier-agent.
DEFAULT_INTELLIGENCE_MODELS: dict[AgentProvider, str] = {
    "amplifier-agent": "anthropic/claude-haiku-5-5",
}
DEFAULT_INTELLIGENCE_REASONING_EFFORT: ReasoningEffort = "low"


class IntelligenceModel(BaseModel):
    """One model the model-backed capabilities run on, and the reasoning efforts it takes."""

    agent_provider: AgentProvider
    id: str = Field(description="The agent provider's own model ID")
    label: str
    reasoning_efforts: list[ReasoningEffort]
    vision: bool = Field(description="Whether the model can be shown images")


# Economical lower-tier models first, with mid- and high-tier overrides available.
INTELLIGENCE_MODELS: tuple[IntelligenceModel, ...] = (
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="anthropic/claude-haiku-5-5",
        label="Claude Haiku 5.5",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6-luna",
        label="GPT-6 Luna",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="anthropic/claude-sonnet-5-5",
        label="Claude Sonnet 5.5",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6.1-sol",
        label="GPT-6.1 Sol",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6.2-sol",
        label="GPT-6.2 Sol",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="anthropic/claude-opus-5-5",
        label="Claude Opus 5.5",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
)


class IntelligenceChoice(BaseModel):
    """What runs a model-backed capability: the agent provider, the model, and the reasoning effort."""

    agent_provider: AgentProvider
    model: str
    reasoning_effort: ReasoningEffort


class IntelligenceModels(BaseModel):
    """The models to pick from for the model-backed capabilities."""

    models: list[IntelligenceModel] = Field(description="Those of the agent providers that are installed")
    default: IntelligenceChoice = Field(
        description="What a model-backed capability runs with when given no agent provider, model, or reasoning effort"
    )


SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"
SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"


class KeepError(Exception):
    """Raised for any failure the library can name and explain how to fix.

    `code` is stable and kebab-case, for a caller to branch on; `message` says what went wrong and `remedy` how to
    fix it.
    """

    def __init__(self, code: str, message: str, remedy: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, remedy)
        self.code = code
        self.message = message
        self.remedy = remedy
        self.details = details or {}

    def __str__(self) -> str:
        return f"{self.message} {self.remedy}"


# region: Manifest


class ManifestRequirement(BaseModel):
    """One environment prerequisite; `install` references documentation, never a command."""

    name: str
    purpose: str
    install: str
    optional: bool = False


class Manifest(BaseModel):
    """The structured form of SMART_TOOL.md."""

    smart_tool_format: int
    name: str = Field(pattern=SLUG_PATTERN)
    version: str = Field(pattern=SEMVER_PATTERN)
    description: str
    use_cases: list[str]
    platforms: list[str]
    requires: list[ManifestRequirement] = Field(default_factory=list)
    body: str = Field(description="The Markdown below the frontmatter: the skill `--help` renders")


# endregion

# region: Skill


class Capability(NamedTuple):
    """One capability of the tool: its line in the skill's capability list and its own skill."""

    name: str
    summary: str
    model_backed: bool
    skill: str  # the capability's skill body, a Markdown file relative to the skill directory
    resources: tuple[str, ...] = ()  # the files and folders that skill refers to, relative to the skill directory


# endregion

# region: Library, Storage, and Items

SourceType = Literal["article", "video", "podcast", "pdf", "note"]
ImageFormat = Literal["jpg", "png"]
TranscriptSource = Literal["manual", "auto", "supplied", "none"]
TransportKind = Literal[
    "md-suffix",
    "html",
    "feed",
    "yt-dlp",
    "browser-bridge",
    "browser-profile",
    "capture",
    "local",
]
AssetRole = Literal["inline", "title_card", "chapter_keyframe", "moment_frame", "video", "audio", "attachment"]
FrameExtractionMethod = Literal["stream_seek", "local_media", "storyboard", "thumbnail"]


class LibrarySentinel(BaseModel):
    """Root identity marker stored at the root of every Keep library."""

    library_id: str
    schema_version: int = 1
    created_at: str


class AssetRecord(BaseModel):
    """Provenance record for one locally stored asset belonging to a saved item."""

    local_path: str
    original_url: str | None = None
    sha256: str | None = None
    content_type: str | None = None
    byte_size: int | None = None
    role: AssetRole = "inline"
    timestamp_seconds: float | None = None
    caption: str | None = None
    extraction_method: FrameExtractionMethod | None = None
    width: int | None = None
    height: int | None = None
    status: Literal["saved", "failed"] = "saved"
    error: str | None = None


class SnapshotHistoryEntry(BaseModel):
    """Record of an archived prior snapshot preserved during `--refresh`."""

    snapshot_path: str
    metadata_path: str
    archived_at: str
    content_hash: str
    collected: str


class ChapterInfo(BaseModel):
    """One video chapter with start/end time and title."""

    index: int
    title: str
    start_time: float
    end_time: float | None = None
    keyframe_path: str | None = None


class ItemFrontmatter(BaseModel):
    """Obsidian-compatible YAML frontmatter for a saved Keep item."""

    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    source: str
    source_type: SourceType
    site: str | None = None
    author: str | list[str] | None = None
    published: str | None = None
    collected: str
    content_hash: str
    summary: str | None = None
    tags: list[str] = Field(default_factory=list)
    related: list[str] = Field(default_factory=list)
    video_id: str | None = None
    channel_id: str | None = None
    duration_seconds: float | None = None
    transcript_source: TranscriptSource | None = None
    captions_vtt: str | None = None
    moment_link_template: str | None = None
    chapters_count: int | None = None
    media_file: str | None = None


class ItemMetadata(BaseModel):
    """Full provenance sidecar stored in metadata.json alongside an item."""

    id: str
    canonical_url: str
    original_url: str
    transport: TransportKind
    content_hash: str
    collected_at: str
    updated_at: str
    assets: list[AssetRecord] = Field(default_factory=list)
    chapters: list[ChapterInfo] = Field(default_factory=list)
    history: list[SnapshotHistoryEntry] = Field(default_factory=list)
    enrichment_history: list[dict[str, object]] = Field(default_factory=list)
    extra: dict[str, object] = Field(default_factory=dict)


class InitResult(BaseModel):
    """Result of initializing a Keep library."""

    library: str
    library_id: str
    backend: Literal["local", "smb"]
    created: bool
    cache_dir: str
    default_saved: bool = False


class StorageStatus(BaseModel):
    """Status of configured library storage and authentication."""

    library: str
    backend: Literal["local", "smb"]
    reachable: bool
    initialized: bool
    library_id: str | None = None
    credential_source: str | None = None
    detail: str


class SaveResult(BaseModel):
    """Result of saving a source into the library."""

    item_id: str
    saved: bool = True
    status: Literal["saved", "already_saved", "unchanged", "refreshed"]
    title: str
    source: str
    source_type: SourceType
    markdown_path: str
    transport: TransportKind
    assets_saved: int = 0
    assets_failed: int = 0
    prior_snapshot: str | None = None
    media_file: str | None = None
    enriched: bool = False
    enrichment_skipped_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)


class SearchHit(BaseModel):
    """One ranked result from deterministic local search."""

    item_id: str
    title: str
    source: str
    source_type: SourceType
    site: str | None = None
    author: str | list[str] | None = None
    published: str | None = None
    collected: str
    tags: list[str] = Field(default_factory=list)
    summary: str | None = None
    markdown_path: str
    snippet: str = ""
    score: float = 0.0
    has_images: bool = False


class SearchResult(BaseModel):
    """Result of deterministic local search."""

    query: str | None = None
    total: int
    hits: list[SearchHit] = Field(default_factory=list)
    synced_items: int = 0


class ItemListEntry(BaseModel):
    """Summary entry returned by list."""

    item_id: str
    title: str
    source: str
    source_type: SourceType
    site: str | None = None
    author: str | list[str] | None = None
    published: str | None = None
    collected: str
    tags: list[str] = Field(default_factory=list)
    summary: str | None = None
    markdown_path: str
    assets_count: int = 0


class ItemListResult(BaseModel):
    """Result of listing library items."""

    total: int
    items: list[ItemListEntry] = Field(default_factory=list)


class ItemSliceResult(BaseModel):
    """Bounded read of a saved item's frontmatter, assets, and content slice."""

    frontmatter: ItemFrontmatter
    markdown_path: str
    assets: list[AssetRecord] = Field(default_factory=list)
    chapters: list[ChapterInfo] = Field(default_factory=list)
    content: str
    offset: int = 0
    limit: int
    total_chars: int
    truncated: bool = False
    section: str | None = None


class IndexResult(BaseModel):
    """Result of syncing or rebuilding the per-machine local search cache."""

    library_id: str
    cache_path: str
    mode: Literal["sync", "rebuild"]
    total_items: int
    added: int = 0
    updated: int = 0
    removed: int = 0
    vocabulary_tags: int = 0


class DoctorCheck(BaseModel):
    """One prerequisite or health check in DoctorReport."""

    name: str
    ok: bool
    required: bool = False
    detail: str
    remedy: str | None = None


class DoctorReport(BaseModel):
    """Aggregate health report for library, storage, adapters, and intelligence."""

    ok: bool
    library: str | None = None
    checks: list[DoctorCheck] = Field(default_factory=list)


# endregion

# region: Media, Frames, Watch, Auth, and Smart Capabilities


class FrameRecord(BaseModel):
    """One extracted video frame."""

    local_path: str
    timestamp_seconds: float
    timestamp_display: str
    moment_url: str | None = None
    image_format: ImageFormat
    extraction_method: FrameExtractionMethod
    caption: str | None = None
    transcript_context: str | None = None
    reused: bool = False


class FramesResult(BaseModel):
    """Result of deterministic frame extraction."""

    item_id: str
    frames: list[FrameRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FindFramesResult(BaseModel):
    """Result of vision-grounded smart moment discovery."""

    item_id: str
    intent: str
    model: str
    reasoning_effort: ReasoningEffort
    frames: list[FrameRecord] = Field(default_factory=list)
    inspected_candidates: int = 0
    summary: str = ""
    not_found_reason: str | None = None


class YouTubeSearchEntry(BaseModel):
    """One result from YouTube search."""

    video_id: str
    title: str
    url: str
    channel: str = ""
    channel_id: str | None = None
    published_at: str | None = None
    duration_seconds: float | None = None
    resource_type: Literal["video", "channel", "playlist"] = "video"


class YouTubeSearchResult(BaseModel):
    """Result of YouTube search."""

    query: str
    backend: Literal["api", "ytdlp", "ytdlp_fallback"]
    entries: list[YouTubeSearchEntry] = Field(default_factory=list)
    degraded_filters: list[str] = Field(default_factory=list)
    quota_exhausted: bool = False
    next_page_token: str | None = None


class WatchRecord(BaseModel):
    """One tracked source/author/feed/channel with its saved watermark."""

    id: str
    name: str
    url: str
    kind: Literal["feed", "youtube_channel", "site_author", "site"]
    author: str | None = None
    created_at: str
    last_checked_at: str | None = None
    seen_urls: list[str] = Field(default_factory=list)


class WatchCheckItem(BaseModel):
    """Result for one watch during `watch check`."""

    watch_id: str
    name: str
    discovered: int = 0
    saved: int = 0
    skipped: int = 0
    failed: int = 0
    capped: bool = False
    remaining_candidates: int = 0
    saved_item_ids: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class WatchCheckResult(BaseModel):
    """Aggregate result of `watch check`."""

    checked: int
    results: list[WatchCheckItem] = Field(default_factory=list)


class AuthStatus(BaseModel):
    """Status of authenticated website transports (live bridge and standalone profile)."""

    bridge_configured: bool
    bridge_reachable: bool
    bridge_detail: str
    profile_dir: str
    profile_exists: bool
    playwright_installed: bool
    site_authenticated: bool | None = None
    youtube_cookies_path: str | None = None
    youtube_cookies_saved: bool = False
    detail: str


class EnrichItemResult(BaseModel):
    """Result of enriching one saved item."""

    item_id: str
    summary: str
    tags: list[str] = Field(default_factory=list)
    related: list[str] = Field(default_factory=list)
    title_updated: bool = False
    model: str
    reasoning_effort: ReasoningEffort


class EnrichBatchResult(BaseModel):
    """Result of enriching one or more saved items."""

    enriched: list[EnrichItemResult] = Field(default_factory=list)
    skipped: int = 0
    failed: list[dict[str, str]] = Field(default_factory=list)


class FindCitation(BaseModel):
    """One deterministically verified citation returned by `find`."""

    item_id: str
    title: str
    markdown_path: str
    source: str
    excerpt: str
    timestamp_links: list[str] = Field(default_factory=list)
    keyframe_paths: list[str] = Field(default_factory=list)


class FindResult(BaseModel):
    """Result of grounded cross-source librarian retrieval (`find`)."""

    query: str
    answer: str
    citations: list[FindCitation] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    model: str
    reasoning_effort: ReasoningEffort


class FetchCandidate(BaseModel):
    """One candidate article discovered by `fetch`."""

    url: str
    title: str = ""
    published: str | None = None
    already_saved: bool = False


class FetchResult(BaseModel):
    """Result of model-backed member-site discovery (`fetch`)."""

    site: str
    query: str | None = None
    author: str | None = None
    dry_run: bool = False
    transport: str
    candidates: list[FetchCandidate] = Field(default_factory=list)
    saved: list[SaveResult] = Field(default_factory=list)
    capped: bool = False
    remaining_candidates: int = 0
    remaining_candidates_known: bool = True
    pagination_stopped: bool = False
    watermark_updated: bool = False
    model: str
    reasoning_effort: ReasoningEffort


# endregion
