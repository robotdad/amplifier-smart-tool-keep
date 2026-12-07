<p align="left">
  <img src="site/assets/logo-tile.svg" alt="Keep logo" width="64" height="64">
</p>

# Keep Smart Tool

Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects.

Website: <https://robotdad.github.io/amplifier-smart-tool-keep/>

This is a [Smart Tool](https://github.com/microsoft/amplifier-smart-tools) which is a library with a thin CLI over it and model-backed capabilities sit behind an interface so many providers can be used.
We support [Amplifier Agent](https://github.com/microsoft/amplifier-agent).

## Installation

Prerequisites:
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- For the model-backed capabilities:
  - `amplifier-agent` agent provider: the model provider's credentials, for instance `ANTHROPIC_API_KEY` for the default `anthropic/claude-haiku-5-5` model (or `OPENAI_API_KEY` for `openai/gpt-6-luna`). See [providers](https://github.com/microsoft/amplifier-agent/blob/main/docs/providers.md).
- (Optional) Install the Smart Tools skill so your agent knows about Smart Tools: `npx skills add microsoft/amplifier-smart-tools`

To get started:

```bash
# Install the Agent Skill so your agent knows about it.
npx skills add robotdad/amplifier-smart-tool-keep
# Install the tool
uv tool install "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep"
# Check the install; needs no credentials
keep manifest
```

## First-time setup

Initialize a library once on this machine. Pass `--set-default` to save your chosen path in per-user config (`~/.config/keep/config.json`) so every later command and agent uses it automatically without repeating `--library`:

```bash
# Local default library (~/.local/share/keep/library)
keep init

# Shared folder or mounted NAS: use a dedicated subfolder (Keep creates it if needed)
keep init --library ~/nas/home/keep --set-default

# Direct authenticated SMB NAS (prompts for credentials, stores in OS keyring)
keep storage auth --library "smb://host/share/keep"
keep init --library "smb://host/share/keep" --set-default

# Verify library health and optional prerequisites
keep doctor
```

Always point Keep at a dedicated subfolder (such as `.../keep`) rather than a general home directory holding unrelated files. Running `keep init --library <existing-library> --set-default` on another computer or in a new agent connects safely to the existing library (`created: false`) without overwriting saved items, and builds that machine's local search cache automatically.

To use it as a library:

```bash
uv add "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep"
```

To update:

```bash
npx skills update keep   # add -g for global installs
uv tool upgrade keep
```

To uninstall:

```bash
npx skills remove keep   # add -g for global installs
uv tool uninstall keep
```

## Interface

```bash
# Print the tool's manifest as JSON
keep manifest

# Print the models the model-backed capabilities can run on, as JSON
keep list-intelligence-models

# Initialize a new library, then save and search without model credentials
keep init --library /path/to/library
keep save https://example.org/article --library /path/to/library
keep search "reference" --library /path/to/library --json
```

Storage, direct/capture/authenticated browser saving, media transcripts and keyframes,
optional local media, YouTube search, watches, local search and bounded reads are
available without model credentials. Smart fetch, enrich, find and find-frames use
the optional amplifier-agent extra and configured provider, defaulting to low effort.
Find stays within saved evidence and returns verified citations or explicit gaps.

Install ffmpeg for frame extraction/conversion. For standalone browser login, install
the browser extra and run `playwright install chromium`, then `keep auth https://example.org`.
Alternatively configure a live browser bridge using AMPLIFIER_BROWSER_BRIDGE_HUB_URL
and AMPLIFIER_BROWSER_BRIDGE_TOKEN, or local Chrome with KEEP_BROWSER_CDP_URL.
Browser profiles stay in per-user state, outside the library. Collection is sequential
with randomized 2-4 second pacing; fetch exposes delay overrides and explicit caps.
YOUTUBE_API_KEY is optional for richer YouTube searches.

For authenticated YouTube capture, run `keep auth youtube --import-cookies` and paste a
DevTools `cookie:` request header or full Copy as cURL; `--from-file /private/cookies.txt`
also accepts Netscape exports. In DevTools > Network, reload YouTube and copy the
document request's Cookie header. Prefer a signed-in incognito/private window, then
close it WITHOUT logging out to avoid immediate cookie rotation. Cookies are stored
with 0600 permissions in per-user state, never in the library; remove them with
`keep auth youtube --clear-cookies`. Keep does not scrape OS-locked browser cookie
databases such as Windows Edge/Chrome or bypass OS protections.

`keep save <youtube-url>` uses saved cookies automatically; `--cookies-file` overrides
and `--transport direct` explicitly requests anonymous access. Rejected/expired
cookies fail loudly, never silently falling back to anonymous. Alternatively run
`keep auth https://www.youtube.com`, then save with `--transport browser-profile`;
Keep exports its own signed-in Chromium cookies to a temporary 0600 file and deletes it
after acquisition. A live browser bridge cannot serve yt-dlp media requests.

Already have a complete transcript? `keep save <media-url> --transcript-file PATH`
still captures video metadata, title card and chapters, skipping remote captions.
Plain timed text/Markdown stays verbatim with honest supplied provenance; only genuine
WebVTT creates source.vtt. In contrast --from-file with YouTube saves a plain note and
warns. `keep save <url> --refresh` upgrades that note to video even with unchanged
body text, preserving item identity, archived snapshot, enrichment and saved moments.
Media failures expose secret-safe stage/status, actual Retry-After, retryability and
auth-mode diagnostics. Caption-fetch failures never overwrite saved items; resource
HTTP 429 retries are bounded to two with waits capped at 10 seconds each.

```bash
keep save https://example.org/article --enrich
keep fetch --site https://example.org --query lighting --dry-run
keep enrich --unenriched --limit 5
keep find "What have I saved about lighting?" --json
keep find-frames ITEM_ID --intent "node graph" --format png
```

`save --enrich` still saves successfully if intelligence is unavailable, reporting the
skip reason and how to enrich later. Dedicated smart commands fail loudly instead.
The repeatable [evaluation suite](evals/README.md) includes negative coverage queries.

See the [CLI reference](docs/02-cli.md) for every flag and the [library reference](docs/01-library.md) for the Python surface.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for details on how to set up your development environment.
