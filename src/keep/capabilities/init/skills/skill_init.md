Initialize a fresh library explicitly, or connect this machine to an existing library.
Do not use to repair a disconnected mount.

Arguments: `--library <path-or-smb-uri>` selects storage, otherwise Keep resolves
KEEP_LIBRARY, saved default_library, then the per-user data directory.
`--set-default` persists the resolved library path as `default_library` in this machine's
per-user config (`~/.config/keep/config.json`) so later commands use it without `--library`.
`--json` prints InitResult instead of readable text. `-V` / `--version` prints the version.

Guidance for agents: always point Keep at a dedicated subfolder (for example `<nas-home>/keep`
or `smb://host/share/keep`), not a general home directory holding unrelated files. `keep init`
creates missing folders automatically and is idempotent on an existing Keep library (`created: false`,
preserving its `library_id` and saved items), so `keep init --library <existing> --set-default`
safely connects a new machine or agent to an existing library.

Returns library, library_id, backend, created, cache_dir, and default_saved.
