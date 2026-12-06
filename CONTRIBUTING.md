# Contributing to Keep

## Development Setup

### Prerequisites

Install:

- [Git](https://git-scm.com/)
- [uv](https://docs.astral.sh/uv/getting-started/installation/): Manages Python environments
- [prek](https://github.com/j178/prek): Used for precommit hooks. Recommended to install through PyPI/uv with `uv tool install prek`. Use `uv tool upgrade prek` to update it.
- [Model provider credentials](https://github.com/microsoft/amplifier-agent/blob/main/docs/providers.md), such as `OPENAI_API_KEY`, for intelligent features through the `amplifier-agent` agent provider.

### Initial Setup

1. Clone this repository and change into it.

1. Run the development installation script (sets up the uv env, precommit hooks, and the `reference/` clones):

   ```bash
   uv run setup-for-dev.py
   ```

### Essential Development Commands

*Commands should be run from the repository root, unless otherwise specified.*

#### Precommit hooks

Setup precommit hooks:

```bash
prek install
```

Run precommit hooks manually:

```bash
prek run --all-files
```

#### Python Library Development

Create uv virtual environment and install dependencies:

```bash
uv sync --frozen --all-extras --all-groups
```

Lint code:

```bash
uv run ruff check --fix --config pyproject.toml
```

Format code (also formats code blocks in .md files):

```bash
uv run ruff format --config pyproject.toml
```

Type check:

```bash
uv run ty check .
```

Run tests:

```bash
uv run pytest
```

#### References

`reference/` holds gitignored clones of the repositories worth reading while developing this tool. `uv run setup-for-dev.py` clones any that are missing and moves each one present to its branch's latest commit.

#### Conformance

Run the spec's [conformance kit](https://github.com/microsoft/amplifier-smart-tools/tree/main/conformance) against this repository.
The outer `uv run` puts this project's `keep` on `PATH` for the kit to invoke; the inner one runs the kit with its own inline dependencies:

```bash
uv run -- uv run --no-project https://raw.githubusercontent.com/microsoft/amplifier-smart-tools/main/conformance/run.py .
```

## Dependency updates

To update dependencies and the lock file:

```bash
uv sync -U --all-extras --all-groups
```

Keep is also a library, so its dependency ranges are wide and leave room for the projects that install it. Do not pin a dependency. Keep each floor unless a release within the range breaks the tool or the code uses a feature from a newer release. When a new major is out, try it and raise the cap if the checks pass.

Verify the floors in a throwaway copy of the repository:

```bash
uv lock --resolution lowest-direct
uv sync --frozen --all-extras --all-groups
uv run --frozen pytest
```

`--frozen` keeps `uv run` on that lock; without it, uv resolves again to the newest releases.

## Version

The version in `pyproject.toml` and `metadata.version` in `skills/keep/SKILL.md` change together; `tests/test_agent_skill.py` holds them equal.
