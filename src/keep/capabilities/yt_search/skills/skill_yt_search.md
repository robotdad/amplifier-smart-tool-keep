Search YouTube with QUERY and optional `--max-results N` (default 10).
Simple relevance searches use yt-dlp with no API key or quota.

Rich filters: `--order relevance|date|viewCount|rating|title|videoCount`,
`--duration any|short|medium|long`, `--published-after ISO_TIMESTAMP`,
`--published-before ISO_TIMESTAMP`, `--channel-id ID_OR_@HANDLE`,
`--region-code COUNTRY`, `--hd-only`, `--video-caption any|closedCaption|none`,
`--resource-type video|channel|playlist`, and `--page-token TOKEN`.
Set YOUTUBE_API_KEY to use the Data API for these filters. Handles resolve through
the channels endpoint. `--force-backend api|ytdlp` overrides routing. Forced API
requires a key. The library additionally accepts api_key explicitly.

Returns YouTubeSearchResult with query, entries, backend, degraded_filters,
quota_exhausted and next_page_token. Quota exhaustion falls back to yt-dlp and
reports every unapplied filter; missing keys use yt-dlp with the same disclosure.
`--json` prints the structured result; `-h` lists options.
`-V` / `--version` prints the version.