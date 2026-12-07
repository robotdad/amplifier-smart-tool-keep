# Keep Vision

Status: Approved (2026-12-06)

Keep is an Amplifier Smart Tool for building and querying a personal, multi-machine knowledge library across disparate sources. Given a web article, a member-only publication page, a YouTube video, a podcast, a feed, or a local file, it saves each source in one consistent Obsidian-compatible Markdown format with local images, video keyframes, provenance, tags, and summaries. Stored in one shared location (local disk or authenticated network/NAS storage), it lets any AI agent across any computer or project find what has already been saved and save new material consistently.

Most personal reference piles fragment quickly: browser bookmarks in one place, a brittle site-specific scraper in another, raw transcripts in a downloads folder, broken hotlinked images, and workspace-local instructions that only one harness knows how to follow. Keep packages both the deterministic collection/storage discipline and the model-backed discovery, enrichment, and retrieval intelligence into a single standalone tool that works identically across machines and agent harnesses.

## Core thesis: portable shared files, pluggable acquisition, smart discovery and recall

Keep separates what must remain durable and shared across machines from how material is acquired, indexed, and searched:

- **Portable shared files (source of truth, network-storage safe):** Every saved item lives as a self-contained directory containing Obsidian-compatible Markdown with YAML frontmatter, locally saved images referenced by relative path, optional timecoded captions and extracted video keyframes, and a provenance sidecar. Only plain, atomically written files live on shared/NAS storage; each machine maintains its own fast local search index cache synced from those files, avoiding network-filesystem database locking bugs entirely.
- **Pluggable, polite acquisition (not mass scraping):** Items enter through the lightest transport that works: direct HTTP, `.md` twins, RSS and private member feeds, `yt-dlp`, a real authenticated browser session (preferring a live browser bridge when available, with a standalone persistent headed Chromium profile as fallback), or a caller-supplied capture (HTML, MHTML, PDF, text). Keep treats member-site collection as a logged-in member saving a personal copy, never bypassing paywalls or scraping at scale.
- **Smart discovery, enrichment, and recall (why it is a Smart Tool):** Deterministic verbs cover saving, syncing local indexes, searching, watching structured feeds, and extracting explicit video frames with zero model credentials. Model-backed verbs add the judgment static code cannot: navigating an authenticated member site to locate an article on a topic or an author's posts since the last check, augmenting saved items with grounded summaries and consistent tags, finding specific visual moments inside a video by inspecting frames, and answering cross-source questions across the library with exact citations and honest gaps.

## Goals

Each goal names an outcome a person or calling agent can verify:

1. **One consistent Obsidian-compatible Markdown artifact across every source.** Web articles, paywalled member posts, YouTube videos, podcasts, PDFs, and local notes all land in the same Markdown + YAML frontmatter + local `assets/` layout with URL and content-hash deduplication.
2. **First-class network and multi-computer storage.** Support one shared library across computers, whether via an OS-mounted share (SMB, NFS, SSHFS, synced folder) or direct authenticated NAS access (`smb://`) with credentials managed safely in the OS keyring or headless environment variables, with local per-machine index caching and loud disconnect detection.
3. **Generalize authenticated member collection without per-site scrapers.** Support "go to member site X and save the article on Y" and "save all articles by author Z since the last check" through private member feeds when available, and through real authenticated browser sessions (both live browser bridge and standalone headed profile) with tracked watermarks when feeds do not exist.
4. **Treat video as both transcript and visual reference.** Capture YouTube metadata, timecoded captions, clean transcript, title card, and all chapter keyframes by default without requiring full-video storage; support deterministic on-demand frame capture by timestamp, range, or transcript phrase (in JPEG or PNG); and support vision-grounded smart frame discovery so an agent or user can pull exact visual moments (such as artwork comparisons, lighting setups, or node graphs) directly into the saved item.
5. **Make the saved library effortless for any agent in any project.** Provide instant local FTS5/BM25 keyword and metadata search, bounded slice reads, vocabulary-consistent tagging and summaries, and grounded cross-source agentic retrieval (`find`) that cites exact saved items and video timestamps while naming what the library does not cover.

## Non-Goals

What Keep deliberately leaves out of scope:

- **Karpathy-style LLM wiki generation or article rewriting.** Keep saves primary source captures and augments them with structured summaries, tags, and links; it does not synthesize or maintain a separate generated wiki corpus.
- **Code repository indexing or vendor API documentation mirroring.** Repository knowledge bases and full-site developer-doc mirrors are separate concerns with different update and query shapes.
- **Mass scraping, paywall bypass, or anti-bot evasion.** Keep operates strictly at personal scale for content the user is authorized to access. If a site requires sign-in or presents a bot challenge, Keep fails loudly with a clear remediation step rather than attempting workarounds.
- **Creative asset management or interactive mood-board curation.** Visual reference banks and design galleries belong to dedicated creative-reference tools; Keep focuses on knowledge items (articles, videos, transcripts, visual frames tied to those videos, and research notes).
- **Mandatory web UI or background daemon.** A lightweight local viewer may exist later as an optional adapter, never started automatically and never required to browse or use the library.

## Principles

- **The library is the tool.** Every capability lives in `keep.lib`; the CLI and any optional surface (Agent Skill, MCP, or later viewer) are thin wrappers over it.
- **Deterministic paths require zero model credentials.** Saving URLs/files, managing site/storage auth, tracking structured feeds, syncing the local index, searching locally, and capturing explicit timestamps run with no AI provider configured.
- **Intelligence behind a clean multi-provider interface.** Model-backed capabilities run through `keep.intelligence` using the public `amplifier-agent` SDK (supporting explicit provider/model routing, modest default reasoning effort, and vision inspection where needed) plus a shipped Agent Skill, never hardcoding a single vendor or silently degrading to deterministic output.
- **Shared data stays clean; secrets stay local.** Session cookies, browser profiles, NAS credentials, and per-machine index caches live in platform per-user config/cache/keyring outside the shared library so the library itself remains pure, portable Markdown + assets safe on any NAS or synced drive.
- **Cross-platform from the start.** Keep works cleanly across Linux, macOS, and Windows.

## Contracts

Contracts are reviewed and approved individually before dependent implementation begins:

- `contracts/invocation.v1.md` (Approved): library/CLI surface, deterministic vs. model-backed split, self-description as an Agent Skill, `amplifier-agent` and lower-tier/modest-effort defaults, vision boundary, library-location resolution, and failure semantics.
- `contracts/library-and-format.v1.md` (Approved): fresh portable library layout, first-class network/NAS storage backends and storage auth, per-machine local index caching, Obsidian-compatible YAML frontmatter, local image saving with relative Markdown links, provenance sidecars, and deduplication.
- `contracts/acquisition-and-transports.v1.md` (Approved): tiered acquisition (direct HTTP/feeds/`yt-dlp`, dual authenticated browser transports, caller-supplied capture), personal-scale member etiquette and pacing, deterministic watch/watermarks, and smart member-site discovery.
- `contracts/media-and-keyframes.v1.md` (Approved): YouTube/media metadata, captions, title card and all-chapter keyframe defaults, on-request local video/audio download, configurable JPEG/PNG frame output, deterministic on-demand frame capture (timestamps, ranges, transcript matches), vision-grounded smart moment discovery, and optional YouTube Data API search / cookie feeds.
- `contracts/enrichment-and-retrieval.v1.md` (Draft): deterministic search/slice reads, vocabulary-consistent enrichment (summaries, tags, cleanup, related links), grounded cross-source retrieval (`find`), optional viewer boundary, and retrieval verification bar.
