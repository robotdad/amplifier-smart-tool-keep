List metadata from a verified library without reading unbounded content.

Arguments: `--library <location>` selects storage, `--limit <count>` bounds entries,
`--sort relevance|chronological|alpha` selects ordering (chronological by default).
`--json` prints ItemListResult. `-V` / `--version` prints the version.

Returns total and items with item_id, title, source, source_type, site, author, dates,
tags, summary, markdown_path and assets_count.