# CLI Reference

The CLI is a thin wrapper over the [library](01-library.md): one command per capability, taking the same arguments under the same names, and doing nothing the library does not. 
What each argument means and what a capability returns or raises is documented there. This page covers only what the CLI adds: the invocation shape, and what reaches stdout, stderr, and the exit code.

Results go to stdout and diagnostics to stderr. A failure the library can name prints its message and remedy to stderr and exits 1; a bad invocation exits 2.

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

`keep init [--library <location>] [--json]` calls `lib.init_library()`.
Creates a fresh library explicitly; do not use to repair a disconnected mount.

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
```

Awaits `lib.save_source()`. An enrichment skip is a documented successful save
(exit 0) with an explicit structured reason and stderr diagnostic.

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

These Phase 1 commands print readable text by default and structured result models
with `--json`. Each supports `-V` and `--version` in addition to the help split.

## keep list-intelligence-models

```bash
keep list-intelligence-models
```

`lib.list_intelligence_models()`, printed as JSON.

## Adding a command

Each command gets a section here: the invocation shape with its options and defaults, which library function it calls, and what it prints and exits with. Argument meanings belong in the library reference, not here.
