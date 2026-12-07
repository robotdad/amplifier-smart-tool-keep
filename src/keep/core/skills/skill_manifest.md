`manifest` prints the tool's manifest as JSON. It takes no arguments and needs no credentials,
so use it to verify an install: JSON on stdout and exit 0 mean the tool is installed and runs.

```bash
keep manifest
```

From Python: `load_manifest()` in `keep.lib`.

`-V` / `--version` prints the version.

## Result

JSON with `smart_tool_format`, `name`, `version`, `description`, `use_cases`, `platforms`,
`requires`, and `body`, the Markdown the tool's skill renders.
