Save TARGET, a public web URL or local HTML/MHTML/PDF/Markdown/text path, into an initialized library.
Direct web acquisition tries a Markdown twin then HTML extraction. Local images are recorded
with relative asset paths; failed images retain their original references and provenance.
No browser or model provider is required. Media URLs use yt-dlp for complete
metadata and caption-first capture: source.vtt, clean prose, a title card and all
provided chapter keyframes. No full video is stored by default.

Arguments: `--library <location>` selects storage. `--from-file <path>` supplies a captured file
instead of fetching TARGET. `--source <url>` pairs the capture with its canonical source.
`--title <text>` and `--author <text>` override extracted metadata.
`--refresh` explicitly updates existing content, preserving the prior snapshot and enrichment.
`--enrich` requests model-backed enrichment using --agent-provider, --model and
--reasoning-effort (default low). Missing intelligence/credentials completes the save
but reports enriched=false, an enrichment_skipped_reason and a stderr diagnostic.
Configure a provider and run `keep enrich <item-id>` later.
`--transport auto|direct|browser-bridge|browser-profile` defaults to auto: direct first,
then a configured live bridge or an existing Keep browser profile when needed.
Explicit browser selection wins. Browser sessions are sequential and politely paced.
`--json` prints SaveResult. `-V` / `--version` prints the version.

Returns item_id, status (saved/already_saved/unchanged/refreshed), title, source, source_type,
markdown_path, transport, asset counts, prior_snapshot and explicit enrichment outcome.
Without refresh, a duplicate URL returns its existing item without fetching or overwriting it.

Media options: `--format jpg|png` (default jpg), `--chapter-offset SECONDS`
(default 0), `--chapters` (default) / `--no-chapters`, `--keep-video`, `--keep-audio`,
`--cookies-file PATH` (Netscape format) and repeatable `--language CODE`
(default en). Manual captions are preferred over automatic captions in language
priority order. Missing captions produce an explicit warning, never a forced
media download. New chapter frames use ffmpeg targeted seeking or an available
storyboard fallback, recording extraction method and resolution.

`--transcript-file PATH` with a media URL skips remote caption fetching but still
captures video metadata, title card and chapters. Genuine WebVTT saves source.vtt;
plain timed text/Markdown stays verbatim, with captions_vtt=null. Both record
transcript_source=supplied, format and SHA-256 provenance. This option cannot combine
with --from-file or capture, or a non-media URL. --from-file with a YouTube URL saves
a plain note and warns; `keep save URL --refresh` upgrades it to video even when the
body is identical, preserving item_id, prior snapshot, enrichment and saved moments.

Media errors expose safe stage, HTTP status, actual Retry-After (when supplied),
retryability and auth mode in KeepError.details and CLI stderr. Caption-track fetch
failures abort without touching saved items, unlike genuinely absent tracks.
HTTP 429 gets at most two retries, with exponential/server-directed waits capped at
10 seconds each. No authentication failure is retried anonymously.

For YouTube, auto uses saved `keep auth youtube --import-cookies` cookies first,
then KEEP_YOUTUBE_COOKIES_FILE; --cookies-file overrides and --transport direct
explicitly requests anonymous access. Import a DevTools Cookie header, Copy as cURL
or Netscape file; use an incognito window and close without logging out to avoid
rotation. --clear-cookies removes saved cookies. See `keep auth --help`.
Alternatively sign in via `keep auth https://www.youtube.com`, then select
--transport browser-profile (ephemeral 0600 cookie export, always deleted).
Expired/rejected cookies fail loudly, with re-import/sign-in steps. Live browser-bridge
cannot acquire yt-dlp media. Keep never scrapes OS-locked cookie databases such as
Windows Edge/Chrome; imports and Keep's own profile avoid bypassing OS protections.

Pass an existing item's URL or ITEM_ID with --keep-video or --keep-audio to add
a local media copy without replacing tags, summary, related links, moments or
history. Downloads live in assets/media/ and are reused for later offline frames.
SaveResult includes media_file and warnings. ffmpeg is needed for media conversion.