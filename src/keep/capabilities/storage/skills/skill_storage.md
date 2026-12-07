Inspect or authenticate library storage without storing secrets in the library.

Arguments: ACTION is `status` (default), `auth`, or `clear`.
`--library <path-or-smb-uri>` selects storage. `--json` prints StorageStatus.
`-V` / `--version` prints the version.

`auth` uses KEEP_STORAGE_USERNAME, KEEP_STORAGE_PASSWORD and optional KEEP_STORAGE_DOMAIN,
or prompts on a terminal with hidden password input. Credentials go to the OS keyring,
never command arguments. Environment credentials take precedence over keyring credentials.
`clear` removes only keyring credentials; it does not unset environment variables.

Returns library, backend, reachable, initialized, library_id, credential_source and detail.
Clear does not probe reachability; its detail explicitly reports that limitation.