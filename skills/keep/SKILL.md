---
name: keep
description: >-
  Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects. Drive it from the command line as `keep`, or from Python through
  `keep.lib`. Triggers on "keep".
metadata:
  version: "0.1.0"
  repository: https://github.com/robotdad/amplifier-smart-tool-keep
---

# Using keep

Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects.

## Install

```bash
# as a CLI
uv tool install "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep"

# as a library, from another project
uv add "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep"

# once, without installing
uvx --from "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep" keep --help
```
## First-time setup

When helping a user set up Keep for the first time (or connecting a new machine to an existing library):
- Ask whether they want a local library or already have a shared/NAS folder to use.
- Always point Keep at a dedicated subfolder (for example `<nas-home>/keep` or `smb://host/share/keep`), not a general home directory holding unrelated files. `keep init` creates missing folders automatically.
- Run `keep init --library <path> --set-default` to initialize a new library or safely connect to an existing one (`created: false`, preserving all existing items) and save it as this machine's default library. For direct `smb://` storage, run `keep storage auth --library "smb://..."` interactively first so credentials stay in the OS keyring.
- Verify with `keep doctor`.

## Use it

Run `keep --help`. It prints the tool's skill: when to use it, every capability, sharp
edges, and which files to read. Follow it. Then read the capability's own skill with
`keep <command> --help` before calling it: it carries how to call it and what
it returns. Never work from memory.

Direct save/search/get/watch/frames need no model credentials. For signed-in sites,
read `keep auth --help` and `keep save --help`; profiles stay outside the library.
For smart discovery, enrichment, grounded recall or pixel-verified moments read
`keep fetch --help`, `keep enrich --help`, `keep find --help` or
`keep find-frames --help`. These need the optional amplifier-agent provider;
find-frames also requires ffmpeg and vision support. Playwright is optional for
standalone browser sessions; YOUTUBE_API_KEY is optional for rich YouTube search.

For authenticated YouTube saves, use `keep auth youtube --import-cookies`
(stdin DevTools Cookie header, Copy as cURL, or `--from-file` Netscape export).
Export from incognito/private browsing, then close without logging out to avoid
cookie rotation. `--clear-cookies` removes the saved per-user 0600 export.
Save uses it automatically; rejected/expired cookies fail loudly without anonymous
downgrade. `--cookies-file` overrides; `--transport direct` explicitly goes anonymous.
Alternatively `keep auth https://www.youtube.com` then save with
`--transport browser-profile` uses a temporary export of Keep's own Chromium profile.
Keep does not scrape OS-locked Windows Edge/Chrome cookie databases or bypass locks.
Use `save URL --transcript-file PATH` for a full video record from supplied text
(source.vtt only for genuine WebVTT); --from-file with YouTube instead warns and saves
a plain note. `save URL --refresh` upgrades that note, preserving identity, history,
enrichment and moments. Media failures include secret-safe structured stage/status,
Retry-After, retryability and auth-mode diagnostics; 429 retries are bounded.

## Keep it current

Keep the tool up to date for the user by default if the permission mode allows it using `uv tool upgrade keep`.
Keep the skill up to date for the user with `npx skills update keep`, adding `-g` for global installs.
Do not try to get around restrictions or operate against the user's preferences to update tools (or skills).
