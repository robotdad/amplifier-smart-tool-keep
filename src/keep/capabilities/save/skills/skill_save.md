Save TARGET, a public web URL or local HTML/MHTML/PDF/Markdown/text path, into an initialized library.
Direct web acquisition tries a Markdown twin then HTML extraction. Local images are recorded
with relative asset paths; failed images retain their original references and provenance.
No browser or model provider is required. YouTube acquisition follows in Phase 2.

Arguments: `--library <location>` selects storage. `--from-file <path>` supplies a captured file
instead of fetching TARGET. `--source <url>` pairs the capture with its canonical source.
`--title <text>` and `--author <text>` override extracted metadata.
`--refresh` explicitly updates existing content, preserving the prior snapshot and enrichment.
`--enrich` requests enrichment; Phase 1 completes the save but reports enriched=false,
an enrichment_skipped_reason and a stderr diagnostic. Configure a provider and run
`keep enrich <item-id>` after installing Phase 4.
`--json` prints SaveResult. `-V` / `--version` prints the version.

Returns item_id, status (saved/already_saved/unchanged/refreshed), title, source, source_type,
markdown_path, transport, asset counts, prior_snapshot and explicit enrichment outcome.
Without refresh, a duplicate URL returns its existing item without fetching or overwriting it.