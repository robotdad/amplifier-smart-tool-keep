Inspect required library reachability/identity and storage authentication, plus optional
yt-dlp, ffmpeg, Playwright, browser-bridge endpoint, YouTube API key and amplifier-agent credentials.
It does not launch browsers or make model calls. TCP reachability does not prove browser pairing.

Arguments: `--library <location>` selects storage. `--json` prints DoctorReport.
`-V` / `--version` prints the version.

Returns ok, library and checks with name, ok, required, detail and remedy. Missing optional
features do not fail overall health; a missing library exits nonzero.