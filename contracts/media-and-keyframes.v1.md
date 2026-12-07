# YouTube, Media Transcripts, and Keyframe Capture Contract - v1

Status: Approved (2026-12-06; amended 2026-12-07 with explicit owner sign-off)
Relies on: `docs/00-vision.md`, `contracts/invocation.v1.md`, and `contracts/library-and-format.v1.md`.

**Who relies on this:** People and agents saving YouTube videos, tutorials, talks, and podcasts, especially in visual domains like AI art, design, and technical walkthroughs where inspecting specific frames matters as much as reading the transcript.

**The promise:** Saving a video produces a clean Markdown item with complete metadata, timecoded captions, title card, and keyframes for every provided chapter by default without forcing full-video downloads, lets callers pull a local video or audio copy whenever requested, and lets both people and AI agents extract additional exact visual moments on demand.

**Example:** You save a 25-minute AI art workflow video that has 8 chapters. Keep saves the clean transcript, raw timecoded captions, title card, and 8 chapter keyframes with clickable timestamp links in seconds without storing a huge `.mp4`. Later, you ask Keep to pull PNG frames where the creator explains the ControlNet depth setup (deterministic transcript match), find the actual frames showing the node graph and final lighting render (vision-verified smart discovery), or pull a full local video copy of that saved item to keep offline.

## Commitments

1. **Lightweight, complete default video capture (`save <media-url>`).**
   Saving a YouTube video (or `yt-dlp`-supported media URL) deterministically captures:
   - **Complete metadata:** title, video ID, uploader/channel, channel ID, normalized publish date (`YYYY-MM-DD`), duration, description, chapters, and a timestamp deep-link template. Keep never silently emits blank uploader or publish date when `yt-dlp` provides them.
   - **Caption-first transcript and caller-supplied transcripts:** prefers manual subtitles over auto-generated captions in configured language priority, retains raw timecoded captions (`VTT`) alongside clean deduplicated prose, and clearly reports when a video genuinely has no caption tracks (never silently downloading full media unasked, while naming optional media-download/STT next steps). When a caption track exists but fetching fails (for example HTTP 429 or auth rejection), Keep fails loudly with safe structured diagnostics (stage, HTTP status, server `Retry-After` if supplied, retryability, and auth mode, never logging cookie values or signed query URLs), applies polite pacing and bounded retry on 429, and never overwrites a previously saved transcript. Callers who already have a complete transcript can pass `--transcript-file <path>` with the media URL: Keep resolves public video metadata and title card via `yt-dlp`, saves the supplied transcript with honest provenance (`transcript_source: "supplied"`, storing `source.vtt` only when genuine WebVTT was supplied and `captions_vtt: null` for plain timed text), and produces a real `video` record with timestamp deep-links. Plain `--from-file` imports paired with a media URL warn explicitly that they save as a plain `note` and name how to upgrade via `--refresh`.
   - **Authenticated media cookies in per-user state:** Keep supports two explicit, user-driven YouTube authentication paths stored strictly in per-user state (`0600`, never inside the shared library) without touching OS-locked browser cookie databases: (1) `keep auth youtube --import-cookies`, accepting a pasted DevTools `cookie:` header, `Copy as cURL`, or Netscape `cookies.txt` (documenting incognito/close-without-logout export to avoid instant YouTube cookie rotation), and (2) exporting cookies on demand from Keep's own `keep auth https://www.youtube.com` Playwright Chromium profile to an ephemeral `0600` Netscape file for `yt-dlp`. When saved per-user YouTube cookies exist, `keep save <youtube-url>` uses them automatically (overridable via `--cookies-file` or `--transport direct` for explicit anonymous requests). If explicit or saved cookies are missing, expired, or rejected, Keep fails loudly and never silently falls back to anonymous requests.
   - **Non-destructive note-to-video refresh:** Running `keep save <media-url> --refresh` against an earlier plain-note import of the same canonical URL upgrades it to a full `video` record (even if body text is unchanged), preserving its canonical `item_id`, archived prior snapshot, enrichment, and saved moments.
   - **Title card + all provided chapter keyframes by default:** downloads the highest-quality available title card thumbnail and, whenever the video provides chapters, extracts one keyframe for **every chapter** at each chapter's `start_time` (with no arbitrary chapter-count cap; optional `--chapter-offset` if a caller wants to nudge past transitions, and `--no-chapters` only if explicitly skipped). The Markdown renders the title card and chapter sections with relative image links and clickable timestamp deep-links.
   - **No forced full-video storage, with on-request local video/audio download:** By default, Keep extracts frames via targeted remote seeking (`ffmpeg` on a resolved stream URL, or storyboard fallback if `ffmpeg`/seeking is unavailable, recording extraction method and resolution in provenance). Whenever a caller explicitly requests a local media copy, either during initial `save` (`--keep-video` or `--keep-audio`) or later on an already-saved item (e.g., pulling the video for an existing item without losing its existing notes/tags/frames), Keep downloads the media into the item's local assets, records it in metadata/provenance, and reuses that local file for any subsequent frame extraction without hitting the network.
   - **Choice of image format (`jpg` or `png`):** supports both high-quality JPEG (compact default for network/NAS libraries) and lossless PNG (for crisp UI, node graphs, and prompt text), selectable per call (`--format jpg|png`) or via user config default.

2. **Deterministic on-demand frame capture (`keep frames <item-id>`).**
   Any person or calling agent can pull additional frames for a saved video with zero LLM credentials via three selectors (each supporting `--format jpg|png`):
   - **Explicit timestamps** (`--at 04:12`),
   - **Time ranges / interval sampling** (`--range 04:00-04:45 --every 5s`), and
   - **Transcript phrase matching** (`--matching "<query>"`, resolving matching cue timestamps from the saved timecoded captions and returning each frame alongside its timestamp, deep-link, and surrounding transcript lines).
   Extracted frames save into the item's local assets, link cleanly into the item's Markdown with timestamp context, and record provenance. Re-requesting an already-captured timestamp reuses the saved frame unless `--force` is passed.

3. **Vision-grounded smart moment discovery (`keep find-frames <item-id> --intent "..."`).**
   When a caller wants specific visual moments that the transcript alone cannot guarantee (for example, skipping talking-head shots to capture the actual node graph, artwork comparison, or lighting setup):
   - Keep narrows candidate moments using the saved timecoded captions, chapters, and description (or coarse visual sampling across the video when the requested visual is unspoken).
   - Keep extracts candidate frames and **must inspect actual pixels** through a vision-capable model (`AgentRequest.images`) to verify which frames genuinely show the requested subject, refine timestamps locally if needed for a clean unobstructed frame, and attach grounded captions to each saved frame.
   - If nothing matches, Keep reports an explicit empty match describing what was inspected rather than saving unrelated frames. If `ffmpeg` is missing or no vision-capable model is configured, Keep fails loudly naming the exact remedy.

4. **YouTube search, channel watching, and opt-in personal feeds.**
   - **`yt-search` (deterministic):** runs simple keyword searches via `yt-dlp` with zero credentials, and routes rich filtered searches (date range, channel/`@handle`, duration, sort order, caption availability, HD, resource type, pagination) to YouTube Data API v3 when `YOUTUBE_API_KEY` is configured, transparently reporting backend and any quota degradation.
   - **Channel watching:** watching a YouTube channel works deterministically without an API key (via channel feeds or `yt-dlp` channel listing) using stored watermarks.
   - **Personal account feeds:** watch later, liked, subscriptions, and history remain strictly opt-in through user-supplied browser session/cookies, never required for saving or channel watching.

## Check

- Save a public YouTube video with chapters and captions with all LLM keys unset: produces Markdown with populated uploader and publish date, raw VTT captions, title card, one keyframe for every chapter at `start_time`, clickable timestamp links, and no full `.mp4` stored.
- Request a local video copy (at save time via `--keep-video` and retroactively on an already-saved item): downloads the video into the item's assets without overwriting existing tags/summary/frames, records it in metadata/provenance, and subsequent `keep frames` extracts from the local file offline.
- Run `keep frames <item-id> --matching "<phrase>" --format png` and `keep frames <item-id> --at 01:30 --format jpg`: saves the frames in the requested formats, links them in Markdown, and records timestamps and extraction method in provenance.
- Run `keep find-frames <item-id> --intent "<visual subject>"` with a vision-capable model: verifies pixels, saves only matching frames with grounded captions, and updates the item's Markdown and provenance; with a text-only model or missing `ffmpeg`, fails loudly naming the remedy.
- Run `keep yt-search "query"` without `YOUTUBE_API_KEY` (succeeds via `yt-dlp`) and with `YOUTUBE_API_KEY` + date/channel filters (routes to YouTube Data API v3).

## Left Open

- Duplicate-timestamp reuse tolerance, preferred stream resolution/container defaults for frame seeking and `--keep-video`, exact CLI flag/subcommand spelling for retroactive media download on an existing item, internal subfolder/filename naming for chapter vs. moment assets, and optional pluggable Whisper/STT hooks for uncaptioned videos and podcasts (engineering choices owned by implementation).
