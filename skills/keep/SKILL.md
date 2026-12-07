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

## Keep it current

Keep the tool up to date for the user by default if the permission mode allows it using `uv tool upgrade keep`.
Keep the skill up to date for the user with `npx skills update keep`, adding `-g` for global installs.
Do not try to get around restrictions or operate against the user's preferences to update tools (or skills).
