# Enrichment, Cross-Source Retrieval, and Verification Contract - v1

Status: Approved (2026-12-06)
Relies on: `docs/00-vision.md`, `contracts/invocation.v1.md`, and `contracts/library-and-format.v1.md`.

**Who relies on this:** Any AI agent across any project or computer asking *"what have I saved about X?"*, people organizing a growing personal library without manual filing overhead, and reviewers checking that retrieval stays grounded and honest.

**The promise:** Saved items are searchable immediately without an LLM, cleanly augmented with grounded summaries and consistent tags on demand, and answerable across all saved sources with verifiable citations and explicit coverage gaps.

**Example:** An agent working in a separate project asks Keep what you have saved on AI-art lighting setups. Keep searches across your saved articles, member posts, YouTube transcripts, and notes, returns the matching items with exact file paths, short quotes, video timestamp deep-links, and saved keyframe paths, and explicitly notes if you have nothing saved on a specific sub-topic rather than inventing an answer from model memory.

## Commitments

1. **Instant deterministic search and bounded reading (`search`, `list`, `get`).**
   With zero model credentials configured:
   - `search` runs full-text keyword and structured metadata filtering (tags, author, site, source type, date range, has images) against the machine's synced local index, and supports direct canonical URL lookup so calling agents can check whether a source is already saved before collecting it.
   - `get` returns an item's metadata, asset inventory (including saved images, keyframes, and timestamps), and **bounded content slices** (by section, heading, line range, or character window) so agents can inspect long articles or transcripts without flooding their context window.

2. **Vocabulary-consistent enrichment (`enrich`) that never corrupts originals.**
   - `enrich` (for a single item or `--unenriched` batch) produces a concise, source-grounded summary (2-4 sentences reflecting what the source actually says), consistent tags drawn preferentially from the library's existing tag vocabulary (avoiding near-duplicate tag sprawl), optional cleanup of obvious extraction noise (such as broken `"Untitled"` titles or leftover site chrome, with original provenance preserved), and optional `related` wikilinks verified to point only to existing items in the library.
   - Enrichment writes updated frontmatter atomically to the shared library and updates the local index cache; it never deletes saved assets, raw captions, prior snapshots, or original provenance.

3. **Grounded cross-source retrieval (`find`) with strict citation verification.**
   - Given a natural-language question or topic (with optional metadata filters), `find` runs a bounded read-only librarian over the configured library, combining local index search with targeted slice reads across articles, transcripts, and notes.
   - Every returned claim or item carries verifiable citations: item ID, path, source URL, short supporting excerpt, and (for video items) timestamp deep-links and relevant saved keyframe paths when present.
   - Every cited item ID and file path is verified deterministically against the library before returning; malformed output or an unverified citation gets at most one bounded repair retry before failing loudly.
   - When the library only partially covers or does not cover the question, `find` explicitly reports what is missing under coverage gaps rather than filling in from model training memory. `find` searches only the configured library; external web search belongs to the calling agent or explicit `fetch`.

4. **Optional viewer boundary.**
   Standard Markdown editors and Obsidian are the primary human browsing interface; agents consume `keep.lib` and the `keep` CLI directly. A lightweight local viewer may be added later as an optional adapter over `keep.lib`, never required for v1 and never started automatically as a side effect of any other command.

5. **Verification and retrieval evaluation bar.**
   - Deterministic capabilities are verified with hermetic local fixture tests covering web/image saving, offline relative-image integrity, duplicate protection and `--refresh` snapshot preservation, SMB/mounted multi-machine local cache sync, dropped-mount loud failure, paywall loud failure, YouTube all-chapter/keyframe and on-request video downloads, and Smart Tools conformance outside the source checkout.
   - Model-backed retrieval (`find`), enrichment (`enrich`), and visual moment discovery (`find-frames`) are verified against a small repeatable fixture evaluation suite with known expected matches and explicit negative queries that must report coverage gaps rather than hallucinate.
   - Human review remains required to judge subjective summary usefulness, tag quality, and whether visual moment frames match aesthetic intent.

## Check

- Run `keep search` and `keep get` on a multi-source fixture library (articles, YouTube transcripts, notes) with all LLM keys unset: returns ranked matches, exact URL-existence checks, and bounded slices cleanly.
- Run `keep enrich` on related saved items with an existing tag vocabulary: adds grounded summaries, reuses existing tag slugs instead of fragmenting synonyms, preserves original provenance/assets, and links only verified existing items.
- Run `keep find` for a topic present in the fixture library and a topic absent from it: the present topic returns verified citations (including video timestamp links and saved keyframes where relevant); the absent topic reports an explicit coverage gap with zero invented citations.
- Run `keep find` with no provider configured: fails loudly non-zero with setup instructions instead of silently substituting `keep search`.

## Left Open

- Emergent vs. user-seeded tag vocabulary file details, configurable turn/token budgets for `find`, exact retrieval evaluation fixture corpus, and any future optional local viewer implementation.
