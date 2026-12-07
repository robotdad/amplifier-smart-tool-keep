Run `keep enrich ITEM_ID` or `keep enrich --unenriched [--limit N]` to add a
source-grounded 2-4 sentence summary, vocabulary-consistent lowercase tags, an
optional cleaned title and verified related wikilinks.

Accepts --library, --agent-provider, --model, --reasoning-effort and --json.
Python: await enrich_item(...) returns EnrichItemResult; await enrich_items(...)
returns EnrichBatchResult with enriched results, skipped count and per-item failures.
Both accept injected intelligence for deterministic tests. Default effort is low.
Original body, assets, captions, snapshots and provenance remain intact; before/after
enrichment history and the local index are updated. No provider is a loud failure.
--unenriched skips items with summaries; --limit bounds attempted items.
-V / --version prints the version.