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

Pass an existing item's URL or ITEM_ID with --keep-video or --keep-audio to add
a local media copy without replacing tags, summary, related links, moments or
history. Downloads live in assets/media/ and are reused for later offline frames.
SaveResult includes media_file and warnings. ffmpeg is needed for media conversion.