Discover member-site articles with `keep fetch --site URL [--query TEXT] [--author TEXT]`.
Accepts --since DATE, --since-last, --watch-id ID, --limit N, --dry-run,
--transport auto|direct|browser-bridge|browser-profile, --min-delay (2 seconds),
--max-delay (4 seconds), --library, --agent-provider, --model, --reasoning-effort, --json.
Python await fetch_from_site(...) also accepts injected intelligence.

Returns FetchResult: candidates with already_saved flags, saved results, transport,
capped/remaining_candidates, watermark_updated, model and effort. A pagination boundary
is reported as capped even when the number of undiscovered articles is unknown.
Feeds are checked before browser navigation. Browser collection is sequential.
Dry-run never saves or advances a watch. Seen URLs advance per confirmed save;
the date watermark advances only on a complete uncapped successful batch.
-V / --version prints the version.