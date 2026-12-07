# Library, Storage, and Format Contract - v1

Status: Approved (2026-12-06)
Relies on: `docs/00-vision.md` and `contracts/invocation.v1.md`.

**Who relies on this:** People browsing their saved collection across computers (in Obsidian or any Markdown editor), calling agents saving and reading items across projects, and anyone hosting a shared library on local disk or a personal NAS.

**The promise:** Every saved item is a self-contained, Obsidian-compatible Markdown capture with local images and provenance stored as plain files on local or authenticated network storage, safely shared across computers without losing prior captures or putting database locks on a network share.

**Example:** You save an illustrated article from a desktop computer into a library hosted in your personal folder on a NAS. Later, an agent on a laptop searches your library, finds the article immediately from the laptop's synced local index, reads its Markdown and local images offline, and if you later ask to re-save an updated version of that URL, your earlier snapshot is preserved rather than silently overwritten.

## Commitments

1. **Obsidian-compatible Markdown as the durable source of truth.**
   Every saved item is stored as a readable Markdown document with YAML frontmatter compatible with Obsidian Properties, standard editors, and plain-text tools. Core metadata captures identity, clean title, canonical source URL, source type (`article`, `video`, `podcast`, `pdf`, `note`), site, author, publish date, collection timestamp, and content hash; enrichment metadata carries summary, tags, and Obsidian wikilink `related` references; source-specific extras (such as video ID, duration, caption file, chapter count, and timestamp link template) live alongside without breaking the common shape. The metadata schema remains extensible as new sources or fields are added.

2. **Save images locally so captures stay readable offline.**
   Saving an article or media item downloads referenced content images (skipping obvious tracking pixels) alongside the item and links them via relative paths in the Markdown body so the saved capture renders offline in Obsidian, viewers, and agent vision passes even if remote URLs expire or block hotlinking. Original remote image URLs, hashes, and asset roles remain recorded in provenance metadata. Any image that fails to download is reported explicitly rather than silently dropped, keeping its original URL in place.

3. **First-class shared network storage with NAS authentication.**
   A library can live on local disk, an OS-mounted network/synced share (SMB, NFS, SSHFS, synced drive), or directly on an authenticated **SMB (`smb://`)** personal NAS folder without requiring OS mount setup. Storage access sits behind a pluggable storage interface so additional remote backends can be added later without changing the library format. Storage credentials are managed through `keep storage auth` using the OS native keyring (macOS Keychain, Windows Credential Manager, Linux Secret Service) or explicit environment variables for headless hosts, never stored inside the library, logs, or CLI arguments.

4. **Multi-computer safety: plain shared files, local per-machine index.**
   Shared storage holds only plain, atomically written files (saved items, their assets and provenance, per-source watch state, and a library identity marker). Live databases, lockfiles, browser profiles, cookies, and credentials never live in the shared library. Each machine maintains its own fast local search index in the OS user-cache directory, incrementally synced from the shared library on access and fully rebuildable from the shared files on demand. Concurrent saves of different items from multiple computers never corrupt each other or lock the network share.

5. **Fail loud on disconnected or unmounted storage.**
   Every operation against an existing library verifies the library's root identity marker before reading or writing. If a mounted NAS or network share disconnects (leaving an empty mount directory) or network authentication fails, Keep fails loudly naming the unreachable location or auth remedy. It never silently treats a dropped mount as an empty library or initializes a second library over the mountpoint.

6. **Protect saved captures from duplicates and silent overwrites.**
   Canonical URL normalization (stripping tracking query parameters while keeping identity parameters) prevents saving duplicate copies of the same source.
   - Re-saving a URL that is already in the library returns the existing item without overwriting it by default, reporting that it is already saved (and noting if the caller did not request a refresh).
   - When a caller explicitly requests a refresh (`--refresh`), unchanged content is a clean no-op (`unchanged`), while changed content **preserves the prior snapshot** (retaining previous Markdown/provenance in item history) and carries forward existing user or enriched `tags`, `summary`, `related` links, and extracted video moment frames unless explicitly asked to replace them.

## Check

- Save an illustrated article from one machine to an authenticated SMB NAS library (or mounted share fixture), disconnect the network from the upstream website, and open the saved Markdown on a second machine: Obsidian/Markdown renders every saved image locally, no database or credential files appear on the NAS, and the second machine's local index syncs and finds the item cleanly.
- Simulate a dropped NAS mount (empty directory missing the library identity marker) and run `keep search` and `keep save`: both fail loudly naming the disconnected/uninitialized library rather than returning 0 results or creating a new library.
- Save the same URL twice (with and without tracking parameters): only one item exists and the second call returns the existing item without overwriting it.
- Modify the fixture page and run `keep save <url> --refresh`: the updated content is saved, the prior snapshot is retained in item history, and existing tags, summary, and related links remain intact.
- Delete the local cache directory and run `keep index`: the local search index rebuilds completely from the shared Markdown files with zero data loss.

## Left Open

- Internal on-disk directory layout, exact sentinel and history filenames, slug/collision naming rules, incremental sync mechanics, and local SQLite/FTS5 indexing details (engineering choices owned by the implementation so long as the promises above hold).
