# CLI Reference

The CLI is a thin wrapper over the [library](01-library.md): one command per capability, taking the same arguments under the same names, and doing nothing the library does not. 
What each argument means and what a capability returns or raises is documented there. This page covers only what the CLI adds: the invocation shape, and what reaches stdout, stderr, and the exit code.

Results go to stdout and diagnostics to stderr. A failure the library can name prints its message and remedy to stderr and exits 1; a bad invocation exits 2.
Media failures append a secret-safe diagnostic tag with stage, HTTP status, actual
Retry-After seconds when supplied, retryability and auth mode. Cookies and signed
media/caption query strings are never printed.

`keep --version` (or `-V`) prints the distribution name and its installed version.

## Help

```
keep -h                 terse summary for a person: the commands, a line each
keep --help             the tool's skill, written for an agent driving it
keep <command> -h       terse summary of one command: its arguments and defaults
keep <command> --help   that command's skill, written for an agent about to call it
```

`--help` on the tool prints what `lib.skill()` returns and on a command what `lib.skill("<command>")` returns; the CLI adds nothing of its own.

## keep manifest

```bash
keep manifest
```

`lib.load_manifest()`, printed as JSON.

## keep init

`keep init [--library <location>] [--set-default] [--json]` calls `lib.init_library()`.
Creates a fresh library explicitly, or connects safely to an existing library (`created: false`).
Pass `--set-default` to persist the chosen location in per-user config so subsequent commands
use it without `--library`. Do not use to repair a disconnected mount.

## keep storage

`keep storage [status|auth|clear] [--library <location>] [--json]` calls the matching
`lib.storage_status`, `lib.storage_auth` or `lib.storage_clear` function. Auth reads
credentials from environment or hidden terminal input, never password arguments.
Without a terminal, missing credentials fail immediately with environment setup steps.

## keep doctor

`keep doctor [--library <location>] [--json]` awaits `lib.run_doctor()`.
Prints every check; missing required library health exits 1, missing optional tools do not.

## keep save

```text
keep save [TARGET] [--from-file <path>] [--source <url>] [--title <text>]
          [--author <text>] [--refresh] [--enrich] [--library <location>] [--json]
          [--format jpg|png] [--chapter-offset <seconds>] [--no-chapters]
          [--keep-video] [--keep-audio] [--cookies-file <path>] [--language <code>]
          [--transport auto|direct|browser-bridge|browser-profile]
          [--transcript-file <path>]
          [--agent-provider amplifier-agent] [--model PROVIDER/MODEL] [--reasoning-effort low|medium|high|xhigh|max]
```

Awaits `lib.save_source()`. An enrichment skip is a documented successful save
(exit 0) with an explicit structured reason and stderr diagnostic.
TARGET may be an existing item ID when adding a requested local media copy.
Warnings, including missing captions, are also printed to stderr.
`--transcript-file PATH` with a media URL saves a full video record from caller text,
including metadata/title card/chapters, without remote caption fetching. Genuine
WebVTT retains source.vtt; plain timed text/Markdown stays verbatim, with
transcript_source=supplied and captions_vtt=null. Combining with --from-file/capture
or a non-media URL fails. In contrast --from-file with YouTube saves a plain note
and warns. `keep save URL --refresh` upgrades it to video while preserving identity,
history, enrichment and saved moments, even when the body text is unchanged.
Caption fetch failures fail non-zero without overwriting existing items. HTTP 429
gets at most two resource retries with server-directed/exponential waits capped at
10 seconds each; genuinely absent caption tracks only warn.

## keep frames

```text
keep frames ITEM_ID [--at HH:MM:SS] [--range START-END --every 5s]
            [--matching "phrase"] [--format jpg|png] [--force]
            [--cookies-file PATH] [--library LOCATION] [--json]
```

Calls `lib.extract_frames()`. --at is repeatable; supply at least one selector.
JPEG is the default. No model provider is required.

## keep yt-search

```text
keep yt-search QUERY [--max-results N] [--order ORDER] [--duration DURATION]
               [--published-after TIMESTAMP] [--published-before TIMESTAMP]
               [--channel-id ID_OR_@HANDLE] [--region-code CODE] [--hd-only]
               [--video-caption CAPTION] [--resource-type video|channel|playlist]
               [--page-token TOKEN] [--force-backend api|ytdlp] [--json]
```

Calls `lib.youtube_search()`. Defaults: 10 results, relevance order and video type.
Uses YOUTUBE_API_KEY only for API searches. Backend/degradation are in the result.

## keep watch

```text
keep watch add NAME URL [--kind KIND] [--author TEXT] [--library LOCATION] [--json]
keep watch list [--library LOCATION] [--json]
keep watch check [WATCH_ID] [--limit N] [--library LOCATION] [--json]
keep watch remove WATCH_ID [--library LOCATION] [--json]
```

Calls the matching `lib.watch_add/list/check/remove` function. List prints an array;
remove prints a removed boolean; check prints WatchCheckResult, including failures
and any cap. Per-source failures are structured in the result, not a failed command.

## keep search

```text
keep search [QUERY] [--url <url>] [--tag <tag>] [--author <text>] [--site <host>]
            [--type <source-type>] [--since <date>] [--until <date>]
            [--has-images | --no-has-images] [--sort relevance|chronological|alpha]
            [--limit <count>] [--library <location>] [--json]
```

Calls `lib.search_library()`. Defaults: relevance sort, 20 hits.

## keep list

`keep list [--limit <count>] [--sort relevance|chronological|alpha]
[--library <location>] [--json]` calls `lib.list_items()`.
Defaults: 20 entries, newest first.

## keep get

`keep get ITEM_ID [--offset <count>] [--limit <count>] [--section <heading>]
[--library <location>] [--json]` calls `lib.get_item()`.
Defaults: offset 0, limit 8000 characters.

## keep index

`keep index [--rebuild] [--library <location>] [--json]` calls `lib.sync_index()`.
Rebuilds only the local cache, not the shared capture files.

These commands print readable text by default and structured result models
with `--json`. Each supports `-V` and `--version` in addition to the help split.

## keep auth

`keep auth [status|SITE_URL] [--site URL] [--json]` calls lib.auth_status or auth_site.
Sign in directly in the headed window, then close the Chromium window to finish.
No terminal/display fails with bridge/capture alternatives.

```bash
keep auth youtube --import-cookies
keep auth youtube --import-cookies --from-file /private/cookies.txt
keep auth youtube --clear-cookies
keep auth https://www.youtube.com
keep save "https://www.youtube.com/watch?v=VIDEO_ID" --transport browser-profile
```

Import reads stdin to EOF unless --from-file is supplied, accepting a DevTools
`cookie:` header, Copy as cURL, raw pairs or Netscape cookies.txt. Interactive stdin
prints instructions to stderr; empty piped input fails immediately. From DevTools >
Network, reload YouTube and copy the document request's Cookie header. Prefer an
incognito/private window; close it WITHOUT logging out after export to avoid rotation.
Saved cookies stay in per-user state outside the library with 0600 permissions.
Status/clear/import print AuthStatus including youtube_cookies_path/youtube_cookies_saved,
never values. Keep does not scrape OS-locked daily browser cookie databases such as
Windows Edge/Chrome; explicit imports and Keep's own profile avoid bypassing OS protections.

Save auto-uses saved YouTube cookies (then KEEP_YOUTUBE_COOKIES_FILE); --cookies-file
overrides. Expired/rejected cookies fail loudly without an anonymous downgrade.
--transport direct explicitly requests anonymous access. --transport browser-profile
requires Keep's signed-in Chromium profile and uses an ephemeral 0600 export deleted
after acquisition. browser-bridge is not a yt-dlp media transport.

## Model-backed commands

All accept --library, --agent-provider, --model, --reasoning-effort and --json.
Default effort is low; dedicated commands fail non-zero without a provider.

```text
keep enrich [ITEM_ID] [--unenriched] [--limit N]
keep fetch --site URL [--query TEXT] [--author TEXT] [--since DATE]
           [--since-last] [--watch-id ID] [--limit N] [--dry-run]
           [--transport auto|direct|browser-bridge|browser-profile]
           [--min-delay 2.0] [--max-delay 4.0]
keep find QUERY [--tag TAG] [--author TEXT] [--site HOST] [--type TYPE]
          [--since DATE] [--until DATE]
keep find-frames ITEM_ID --intent TEXT [--format jpg|png] [--max-frames N]
                 [--cookies-file PATH]
```

These await matching lib.enrich_item/enrich_items, fetch_from_site, find_in_library
and find_visual_frames functions. Enrichment batch failures exit 1 after structured
results. Find returns verified saved evidence or explicit gaps, never web results.
Find-frames requires ffmpeg and image-capable intelligence.

## keep list-intelligence-models

```bash
keep list-intelligence-models
```

`lib.list_intelligence_models()`, printed as JSON.

## Adding a command

Each command gets a section here: the invocation shape with its options and defaults, which library function it calls, and what it prints and exits with. Argument meanings belong in the library reference, not here.
