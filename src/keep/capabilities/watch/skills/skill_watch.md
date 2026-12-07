Track structured sources incrementally with no model credentials.
ACTION selects add, list, check or remove. NAME_OR_ID is the name on add or
the watch ID on check/remove. URL is required on add.

`keep watch add NAME URL [--kind feed|youtube_channel|site_author|site] [--author TEXT]`
returns a WatchRecord. Omitted kind detects YouTube channels or probes RSS/Atom/
JSON feeds; remaining URLs become site_author when author is supplied, else site.
Each record is stored separately in watches/ with created_at, last_checked_at and
seen_urls. Private feed URLs may contain credentials: protect library access.

`keep watch list` returns all records.
`keep watch remove WATCH_ID` returns removed (false if already absent).
`keep watch check [WATCH_ID] [--limit N]` checks one or all sources sequentially.
The limit bounds attempted new saves across the run, including failed attempts.
Unstructured sites are reported as unsupported, not silently scraped.

Check returns WatchCheckResult with checked and per-source results: discovered,
saved, skipped, failed, capped, remaining_candidates, saved_item_ids and errors.
Seen URLs and canonical library URLs are skipped. Watermarks advance only after
confirmed saves; each confirmation is persisted immediately. Failed saves remain
retryable. Capped runs report all remaining discovered candidates.
All actions accept `--library LOCATION` and `--json`; `-h` lists options.
`-V` / `--version` prints the version.