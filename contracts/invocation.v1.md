# Invocation, Library Surface, and Provider Boundary Contract - v1

Status: Approved (2026-12-06)
Relies on: `docs/00-vision.md` and the Amplifier Smart Tools Specification.

**Who relies on this:** People, calling agents across any harness (Amplifier, Claude Code, Copilot, Codex), scripts, and downstream tools invoking `keep.lib` or the `keep` CLI across multiple computers.

**The promise:** Keep behaves as a standalone, library-first Smart Tool whose deterministic operations run with zero model credentials, whose model-backed capabilities run through `amplifier-agent` with economical default models and modest reasoning budgets, and whose failures always name the concrete cause and remedy.

## Commitments

1. **Library-first surface (`keep.lib`).**
   Every capability lives in `keep.lib` as typed Python functions returning structured models. Model-backed and network-heavy functions are `async def` and cancel cleanly when interrupted. The `keep` CLI is a thin wrapper over `keep.lib` responsible only for argument parsing, reading CLI file paths into library data payloads, readable stdout, `--json` structured output, stderr diagnostics, and non-zero exit codes on failure.

2. **Self-description as an Agent Skill and Smart Tool conformance.**
   - `smart-tool.json` at the distribution root names the manifest path (`SMART_TOOL.md`), `cli_argv`, and a zero-credential `deterministic_smoke` command (`manifest`).
   - `keep -h` and `keep <verb> -h` print terse, scannable summaries.
   - `keep --help` and `keep <verb> --help` render the library-owned Agent Skill carrying `Skill directory`, `Repository`, `Version`, when to use or avoid the tool/verb, required inputs, return shape, and whether the capability is deterministic or model-backed.
   - `keep -V` and `keep --version` print the exact version matching `SMART_TOOL.md` and `pyproject.toml` and exit 0.
   - `skills/keep/SKILL.md` ships as a thin discovery router pointing callers to `keep --help`.

3. **Explicit capability split (deterministic vs. model-backed).**
   v1 capability surface:

   ```text
   Deterministic (zero model credentials required; tool always loads without a provider):
   - manifest        Print the tool manifest as JSON.
   - doctor          Verify library reachability/sentinel/mount health, storage auth,
                     optional tools (yt-dlp, ffmpeg, Playwright, browser-bridge,
                     YOUTUBE_API_KEY), and AI provider status.
   - init            Initialize a fresh library (local path, mounted network share, or
                     authenticated remote URI such as smb:// or sftp://) and write its
                     root sentinel marker.
   - storage         Configure, test, and authenticate remote/NAS library locations
                     (OS keyring / SSH agent; never stores secrets in the library).
   - save            Collect and normalize a URL, feed entry, media URL, or caller-supplied
                     capture (HTML/MHTML/PDF/Markdown) with local images and deduplication.
   - frames          Extract video frames for a saved media item at explicit timestamps,
                     ranges/intervals, or transcript phrase matches (--format jpg|png).
   - auth            Open or inspect an authenticated session for a member website
                     (standalone headed browser profile or live browser-bridge status).
   - watch           Manage tracked sources/authors/feeds/channels and deterministically
                     check structured feeds/channels against saved watermarks.
   - search          Fast local FTS5/BM25 and structured metadata search (tags, author,
                     site, source_type, date range) plus URL/content existence checks.
   - list / get      List saved items and return bounded content slices, frontmatter,
                     asset paths, and video timestamp deep-links.
   - index           Sync or rebuild the per-machine local SQLite cache from the library.
   - yt-search       Search YouTube via yt-dlp (zero config) or YouTube Data API v3
                     when YOUTUBE_API_KEY is configured.

   Model-backed (explicitly marked; accept agent_provider, model, reasoning_effort):
   - enrich          Generate grounded summary, vocabulary-consistent tags, clean noisy
                     titles/byline chrome, and suggest related saved items.
   - fetch           Smart discovery for member or unstructured sites ("article on Y" or
                     "all articles by Z since last check"), handing found URLs to save.
   - find-frames     Vision-grounded frame discovery for a saved video ("show the lighting
                     setup / node graph / before-and-after"), saving verified moment frames.
   - find            Grounded cross-source retrieval and synthesis over the saved library
                     with exact file/quote/timestamp citations and explicit coverage gaps.
   ```

   - **Convenience `save --enrich` (documented partial-completion outcome):** `save` permits an explicit `--enrich` flag so callers can save and enrich in one step. If no AI provider is configured, `save --enrich` does **not** fail the save: it completes and persists the deterministic save cleanly, exits 0, and explicitly reports the partial outcome (`saved: true`, `enriched: false`, an `enrichment_skipped_reason` field, and a stderr diagnostic naming how to configure a provider and run `keep enrich <item-id>` later). Standalone `keep enrich` (and all other dedicated model-backed verbs) still fail loudly non-zero when no provider is configured.

4. **`amplifier-agent` boundary, economical defaults, and vision routing.**
   - **Agent runtime:** All model-backed capabilities run through `keep.intelligence.interface.Intelligence` backed by `amplifier-agent` (`keep.intelligence.amplifier_agent`), never calling an LLM SDK directly or embedding private runtime workarounds.
   - **Economical default tier and modest thinking budget:** Keep's model-backed tasks (grounded summarization, vocabulary tagging, archive navigation, bounded research-librarian lookup, and visual frame verification) do not require flagship frontier models on maximum thinking budgets.
     - Default `reasoning_effort` is `"low"` (replacing the scaffold's `"high"` default), overridable per call via `--reasoning-effort low|medium|high|xhigh|max` or user configuration.
     - Recommended default models prefer **fast / lower-tier, vision-capable models** supported by the user's configured provider(s) (exact model IDs verified via provider model discovery rather than copied from static tables or obsolete names). Callers can always override `--model <provider>/<model>` per call (for example, escalating to a higher-tier model or `"medium"` effort for deep cross-source `find` synthesis).
   - **Explicit vision requirement:** `find-frames` (and any visual verification step) explicitly requires a vision-capable model (`AgentRequest.images`). If the selected model does not support image inputs, Keep fails loudly naming the gap and how to select a vision-capable model rather than guessing from text alone.
   - **No silent fallback on dedicated smart verbs:** Calling `enrich`, `fetch`, `find`, or `find-frames` with no provider configured exits non-zero with exact setup steps; it never silently degrades to deterministic output.

5. **Library resolution, state isolation, and non-interactive safety.**
   - Target library location (local path or storage URI such as `smb://...` or `sftp://...`) resolves in order: explicit `--library` / function argument, then `KEEP_LIBRARY` environment variable, then platform user config default. Keep never writes inside its installed package directory and never scatters files in an unrequested working directory.
   - Per-machine runtime state (local SQLite index cache, standalone browser profile, site session cookies, and storage credential references) lives in platform per-user config/cache/keyring directories, strictly outside the shared library.
   - Invoked with stdin closed, every capability except explicit interactive `auth <site>` and interactive `storage auth` completes or fails loudly; interactive auth commands themselves fail loudly with clear non-interactive alternatives (env vars, SSH agent, or live browser-bridge) when no interactive terminal or display is present.

## Check

- Run `keep manifest`, `keep doctor`, `keep init`, `keep save` (public fixture URL and local file), `keep search`, `keep get`, `keep list`, `keep index`, and `keep frames --at` with all LLM API keys unset: every command loads and succeeds cleanly.
- Run `keep save <url> --enrich` with no LLM provider configured: exits 0, saves the item cleanly, and explicitly reports `enriched: false` with the skip reason and `keep enrich <item-id>` remediation (never silent).
- Inspect `keep.schemas.DEFAULT_INTELLIGENCE_REASONING_EFFORT` and `keep.intelligence` defaults: reasoning effort defaults to `"low"` and default model selection resolves to a lower-tier vision-capable model rather than a flagship `"high"`-effort default.
- Run `keep enrich`, `keep fetch`, `keep find`, and `keep find-frames` with no provider configured: every command exits non-zero with a concrete configuration remedy and writes no silent degraded output.
- Run `keep find-frames` configured with a text-only model: fails loudly naming the vision-model requirement instead of guessing timestamps from text alone.
- Run the Smart Tools conformance kit against an installed package outside the source checkout: all current rules pass.

## Left Open

- Package distribution name if published publicly (`amplifier-smart-tool-keep` distribution with `keep` CLI entry point, avoiding PyPI name conflicts if published later).
- Exact lower-tier default model IDs per provider (selected during implementation by querying live provider model discovery and validating against the retrieval/enrichment eval fixtures).
- Optional per-verb model/effort overrides in user config (for example, keeping `enrich` on a fast/mini model at `"low"` while optionally running `find` at `"medium"`).
- Exact flag spellings, subcommand aliases, and optional MCP server adapter (which, if added later, remains a thin wrapper over `keep.lib`).
