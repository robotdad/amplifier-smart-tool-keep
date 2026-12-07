# Keep Smart Tool

Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects.

This is a [Smart Tool](https://github.com/microsoft/amplifier-smart-tools) which is a library with a thin CLI over it and model-backed capabilities sit behind an interface so many providers can be used.
We support [Amplifier Agent](https://github.com/microsoft/amplifier-agent).

## Installation

Prerequisites:
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- For the model-backed capabilities:
  - `amplifier-agent` agent provider: the model provider's credentials, for instance `OPENAI_API_KEY` for the default `openai/...` models. See [providers](https://github.com/microsoft/amplifier-agent/blob/main/docs/providers.md).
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

Storage, direct web/capture saving, media transcripts and keyframes, optional local
media downloads, YouTube search, structured-source watches, local search and bounded
reads are implemented. Install ffmpeg for explicit frame extraction and media
conversion. Authenticated browser transports and model-backed enrichment/retrieval
follow in later phases.

See the [CLI reference](docs/02-cli.md) for every flag and the [library reference](docs/01-library.md) for the Python surface.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for details on how to set up your development environment.
