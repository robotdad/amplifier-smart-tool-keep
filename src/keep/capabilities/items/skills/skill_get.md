Read ITEM_ID from a verified library with bounded content.

Arguments: `--offset <count>` skips characters, `--limit <count>` bounds characters
(default 8000), `--section <heading>` restricts the slice to that Markdown heading
and its descendants. Offset is relative to the selected section.
`--library <location>` selects storage; `--json` prints ItemSliceResult.
`-V` / `--version` prints the version.

Returns frontmatter, markdown_path, assets, chapters, content, offset, limit, total_chars,
truncated and section. Unknown items or sections fail loudly.