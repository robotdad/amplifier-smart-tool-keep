# Acquisition, Authenticated Transports, and Member Etiquette Contract - v1

Status: Approved (2026-12-06; amended 2026-12-07 with explicit owner sign-off)
Relies on: `docs/00-vision.md`, `contracts/invocation.v1.md`, and `contracts/library-and-format.v1.md`.

**Who relies on this:** People saving articles from public websites and paid member publications, agents running `save`, `watch`, or `fetch`, and site-access workflows that must stay polite, reliable, and clearly within personal-use boundaries.

**The promise:** Keep collects material through the lightest legitimate transport that works, generalizing across arbitrary member sites via feeds and real authenticated browser sessions, while enforcing personal-scale pacing and failing loudly rather than bypassing paywalls or scraping at scale.

**Example:** You ask an agent to go to a publication where you are a paying member and save all posts by a particular author since your last visit. Keep checks for a feed first; finding none, it uses your live browser session (or your signed-in Keep browser profile), steps politely through the author's archive, skips articles already saved, saves each new article with its images, and advances the watermark only for articles confirmed saved.

## Commitments

1. **Use the lightest working transport first.**
   Keep resolves any source through three ordered tiers (overridable when a caller specifies a transport explicitly), recording in provenance which transport was used:
   - **Direct / structured (no browser):** Native `.md` twins when offered, static HTML extraction preserving tables/code/images, RSS/Atom/JSON feeds (including private authenticated member feeds such as paid newsletters and podcasts), and media URLs via `yt-dlp`.
   - **Real authenticated browser session (dual transport):** Used when a page needs JavaScript rendering or an active member login. Keep supports both a **live browser bridge** (preferred when connected, reusing your real daily browser's logins, passkeys, 2FA, and image/Referer context) and a **standalone persistent headed Chromium profile** (`keep auth <site>` opens a real browser window where you sign in yourself; Keep never reads or stores site passwords, never bypasses OS browser cookie-database locks or protections, and keeps browser profile and imported media cookie state (`0600`) in per-user storage outside the library). For authenticated media (`yt-dlp`), see `contracts/media-and-keyframes.v1.md`.
   - **Caller-supplied capture (universal fallback):** `save` accepts already-captured HTML, MHTML, PDF, Markdown, or plain text paired with a canonical source URL so even the strictest sites can always be saved into the same library format.

2. **Respect paywalls, logins, and bot challenges without bypassing them.**
   Keep never implements paywall bypasses, archive-mirror circumvention, CAPTCHA solving, or stealth anti-bot evasion. If a fetch encounters a login wall, truncated paywall stub, expired session, or bot challenge, Keep refuses to save the truncated stub as a complete article, exits non-zero, and returns an actionable remedy: route through the live browser bridge, sign in via `keep auth <site>`, or pass a saved page capture.

3. **Enforce personal-scale pacing and explicit boundaries.**
   Authenticated browser collection runs sequentially on a single session (never parallel scraping bursts) with a configurable randomized human-paced delay between page navigations (defaulting to a few seconds). Multi-item runs are incremental against stored watermarks by default and honor caller-specified `--limit` caps; whenever a limit or site pagination boundary stops a run early, Keep reports that explicitly rather than presenting a partial run as complete.

4. **Separate deterministic feed/channel watching from smart member-site discovery.**
   - **`watch` (deterministic, zero LLM):** Tracks named feeds, private member RSS URLs, author archives, or YouTube channels alongside per-source watermarks (`last_checked_at` and seen canonical URLs). `watch check` deterministically saves unseen items from structured sources and advances a watermark only after confirmed saves.
   - **`fetch` (model-backed):** Handles generalized member-site requests such as *"save the article on topic Y from site X"* or *"save all articles by author Z since the last check."* It checks structured feeds first to avoid unnecessary browser work; when none exist, the embedded agent navigates the authenticated browser session politely to locate matching article URLs, filters out items already in the library or older than the watermark, saves each match through the deterministic `save` path, and advances the watermark only on confirmed saves. `fetch --dry-run` lists candidate matches without downloading or advancing watermarks.

5. **Keep Keep clean of private third-party scrapers.**
   Keep ships zero private code or reverse-engineered site-specific private API scrapers. Any external collector a user chooses to run can feed Keep solely through caller-supplied files or an external adapter without introducing private dependencies.

## Check

- Save a public `.md`-twin page and a static HTML article with no browser installed: both succeed via direct acquisition with local images saved.
- Attempt to save a paywalled article while signed out: Keep fails loudly naming the login/paywall state and writes no truncated stub to the library.
- Sign into a member site (via live browser bridge or `keep auth <site>`), run `keep fetch --site <site> --author "<name>" --since <date> --dry-run`, then run it for real: matched articles save sequentially with polite delays and local images, and a follow-up `--since-last` run finds zero new items without re-downloading.
- Pass an already-captured MHTML/HTML file plus source URL to `keep save`: produces the same Obsidian Markdown, local images, and provenance shape as a direct fetch.

## Left Open

- Exact default delay range and per-site pacing override knobs (configurable settings tuned during implementation).
- Wire protocol details for connecting to a live browser bridge (hub WebSocket/HTTP, local CDP endpoint, or caller-injected Python transport).
- Optional per-domain discovery caching (remembering a discovered feed or author-page pattern locally after the first `fetch`).
