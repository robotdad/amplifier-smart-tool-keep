Inspect readiness with `keep auth status [--site URL]`, or open a standalone headed
Chromium window with `keep auth URL`. Sign in directly; Keep never requests passwords.
Close the Chromium window after signing in to finish the session.

Returns AuthStatus: bridge configuration/reachability, per-user profile directory and
existence, Playwright installation, and explicitly unverified site authentication.
The profile stays outside the library. Install the browser extra and Chromium for
standalone sessions; live bridge/CDP and caller captures are alternatives.

SITE_OR_STATUS defaults to status; --site scopes the status description. --json prints
structured output. -V / --version prints the version.