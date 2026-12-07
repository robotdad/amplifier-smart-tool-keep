Extract frames from a saved video with no model credentials.

Pass ITEM_ID and at least one selector: repeat `--at HH:MM:SS` (or MM:SS or seconds),
`--range START-END --every 5s`, or `--matching "phrase"` against saved WebVTT.
Selectors can be combined. `--format jpg|png` defaults to high-quality JPEG.
`--force` replaces matching moments; otherwise existing moments in the requested
format within 1.0 seconds are reused. `--cookies-file PATH` supplies optional
Netscape cookies for stream resolution. `--library LOCATION` selects storage.

Returns FramesResult with item_id, frames and warnings. Each frame includes
local_path, timestamp_seconds, timestamp_display, moment_url, image_format,
extraction_method, transcript_context and reused. No transcript matches returns
an empty frames list. Local media is always preferred and needs no network.
Otherwise targeted stream seeking avoids storing the entire video. ffmpeg is
required for new frames. Markdown, provenance and the local index are updated.
`--json` prints the structured result; `-h` lists options.
`-V` / `--version` prints the version.