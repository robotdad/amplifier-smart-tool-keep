Sync the per-machine SQLite FTS5 index from shared plain files.

Arguments: `--library <location>` selects storage; `--rebuild` reindexes every item.
`--json` prints IndexResult. `-V` / `--version` prints the version.

Returns library_id, cache_path, mode, total_items, added, updated, removed and vocabulary_tags.
The cache and sorted tag vocabulary live under the per-user Keep cache directory,
never inside the library. Deleting that cache loses no durable content.