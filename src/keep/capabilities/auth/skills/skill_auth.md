Inspect readiness with `keep auth status [--site URL]`, or open a standalone headed
Chromium window with `keep auth URL`. Sign in directly; Keep never requests passwords.
Close the Chromium window after signing in to finish the session.

Returns AuthStatus: bridge configuration/reachability, per-user profile directory and
existence, Playwright installation, and explicitly unverified site authentication.
youtube_cookies_path and youtube_cookies_saved report saved cookie readiness, not validity.
The profile stays outside the library. Install the browser extra and Chromium for
standalone sessions; live bridge/CDP and caller captures are alternatives.

SITE_OR_STATUS defaults to status; --site scopes the status description. --json prints
structured output. -V / --version prints the version.

YouTube media authentication (no model required):
`keep auth youtube --import-cookies [--from-file PATH]` accepts a DevTools `cookie:`
request header, full Copy as cURL (`-H`, `-b` or `--cookie`), raw name=value pairs,
or a Netscape cookies.txt file. Without --from-file it reads stdin to EOF; empty input
fails. In DevTools > Network, reload YouTube and copy the document request's Cookie
header. Export from a signed-in incognito/private window, then close it WITHOUT
logging out to avoid immediate cookie rotation.

Saved cookies live at KEEP_STATE_DIR/cookies/youtube.txt (platform user state by
default), outside the library, with 0600 permissions. `keep auth youtube --clear-cookies`
removes this file. Keep does not scrape OS-locked daily browser cookie databases
(for example Windows Edge/Chrome); explicit exports avoid bypassing OS protections.
Alternatively run `keep auth https://www.youtube.com`, close Keep's Chromium window,
then `keep save URL --transport browser-profile` to export that profile's cookies to
an ephemeral 0600 file deleted after acquisition.

Save auto-uses saved YouTube cookies; --cookies-file overrides, and --transport direct
explicitly requests anonymous access. Rejected/expired cookies fail loudly, never
silently downgrading to anonymous. Read `keep save --help` for --transcript-file,
structured media diagnostics and --refresh note-to-video upgrades.