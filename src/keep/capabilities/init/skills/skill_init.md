Initialize a fresh library explicitly. Do not use to repair a disconnected mount.

Arguments: `--library <path-or-smb-uri>` selects storage, otherwise Keep resolves
KEEP_LIBRARY, saved default_library, then the per-user data directory.
`--json` prints InitResult instead of readable text. `-V` / `--version` prints the version.

Returns library, library_id, backend, created, and cache_dir. Repeated init is idempotent.