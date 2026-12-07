---
smart_tool_format: 1
name: keep
version: 0.1.0
description: >-
  Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects
use_cases:
  - >-
    Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects
platforms:
  - linux
  - macos
  - windows
requires:
  - name: amplifier-agent-provider-credentials
    purpose: >-
      The credentials of the model provider the amplifier-agent agent provider calls, for
      instance OPENAI_API_KEY for its default model. Without them, the model-backed
      capabilities cannot run through amplifier-agent.
    optional: true
    install: https://github.com/microsoft/amplifier-agent/blob/main/docs/providers.md
  - name: ffmpeg
    purpose: Frame extraction and media conversion; required for find-frames.
    optional: true
    install: https://ffmpeg.org/download.html
  - name: playwright
    purpose: Standalone persistent Chromium sign-in; live bridge or captures are alternatives.
    optional: true
    install: https://playwright.dev/python/docs/intro
  - name: YOUTUBE_API_KEY
    purpose: Rich YouTube Data API search filters; basic yt-dlp search needs no key.
    optional: true
    install: https://developers.google.com/youtube/v3/getting-started

---

Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects.

**The library is the tool.** `keep.lib` holds every capability. The CLI is a thin
wrapper over it, so anything you can do from the shell you can also do from Python.

## When to reach for it

- Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects.

## Before writing code

Every capability has its own skill. Read `keep <command> --help` before calling it: it
carries how to call it and what it returns. Do not fill gaps from memory. The library source beside this file, `lib.py`, carries the signatures. The
repository's `docs/01-library.md` and `docs/02-cli.md` carry the rest.

## Install

```bash
# as a CLI
uv tool install "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep"

# as a library, from another project
uv add "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep"

# once, without installing
uvx --from "keep[all] @ git+https://github.com/robotdad/amplifier-smart-tool-keep" keep --help
```

`[all]` brings the agent provider the model-backed capabilities run through. Drop it for the
deterministic capabilities only.

Verify with `keep manifest`, which needs no credentials. To upgrade, run
`uv tool upgrade keep`.

## Prerequisites

Direct saving and local retrieval need no optional browser or model runtime.
Install ffmpeg for explicit frame extraction, find-frames and media conversion.
The browser extra needs `playwright install chromium` for standalone sessions;
`keep auth URL` needs a terminal and display. A live browser bridge (hub URL/token)
or local Chrome KEEP_BROWSER_CDP_URL is an alternative. Profiles/cookies stay in
per-user state outside the shared library. YOUTUBE_API_KEY is optional for rich search.
Model-backed capabilities run through the
`amplifier-agent` agent provider:

- `amplifier-agent`: [Amplifier Agent](https://github.com/microsoft/amplifier-agent), calling
  the model provider named in the model `<provider>/<model>` with that provider's credentials,
  for instance `OPENAI_API_KEY` for the default `openai/...` models. See its
  [providers](https://github.com/microsoft/amplifier-agent/blob/main/docs/providers.md).

Without one, a model-backed capability fails immediately and names what to configure; it
never falls back to a deterministic answer.

Runs on Linux, macOS, and Windows.

## Straight and smart paths

Deterministic capabilities run with no provider configured. Model-backed capabilities go
through Amplifier Agent, and say so in their help text.
`fetch` checks feeds first, then browses sequentially with polite pacing and explicit
caps. `enrich` preserves originals. `find` uses bounded read-only saved context with
verified citations and gaps, never external web search. `find-frames` inspects actual
images with a vision model before saving matches. Defaults use low reasoning effort.
`save --enrich` preserves a completed save when no provider is available and reports
enriched=false plus a concrete remediation; dedicated smart commands fail loudly.

## Output and failure contract

Results go to stdout, diagnostics to stderr. A failure prints a message naming what went
wrong and how to fix it, and exits non-zero: 1 for a failure the tool can name, 2 for a
bad invocation. Never treat an empty result as success.

## Choosing a surface

Import the library from Python. Shell out to the CLI from anything that cannot import
Python in-process: a shell script, a CI job, or an agent that can run commands but not
load a Python object. Both reach the same capabilities.
