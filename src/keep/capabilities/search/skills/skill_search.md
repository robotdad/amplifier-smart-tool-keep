Search a verified library using local FTS5/BM25 and structured metadata.

Arguments: optional QUERY is an FTS5 expression (quote literal phrases).
`--url <url>` checks canonical URL identity, stripping tracking parameters.
`--tag <tag>`, `--author <text>`, `--site <host>`, `--type <source-type>`,
`--since <YYYY-MM-DD>`, `--until <YYYY-MM-DD>` filter metadata.
`--has-images` / `--no-has-images` filters successful image captures.
`--sort relevance|chronological|alpha` selects ordering; `--limit <count>` bounds returned hits.
`--library <location>` selects storage; `--json` prints SearchResult.
`-V` / `--version` prints the version.

Returns query, total (before limit), hits with snippets and scores, and synced_items.
Each access incrementally syncs this machine's disposable cache; no database lives on the share.