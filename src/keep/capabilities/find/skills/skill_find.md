Ask a saved-library question with `keep find QUERY`. This never searches the web.
Accepts --tag, --author, --site, --type, --since, --until, --library, --agent-provider,
--model, --reasoning-effort and --json. Python await find_in_library(...) also accepts
injected intelligence.

Returns FindResult: answer, deterministically verified citations (item ID, authoritative
title/path/source, verbatim excerpt, timestamp links and existing saved keyframes),
coverage gaps, model and effort. No coverage returns citations=[] and explicit gaps.
Invalid output gets at most one repair retry, then a loud invalid-find-output failure.
Per-user find_context_items (20) and find_slice_chars (8000) bound read-only evidence.
-V / --version prints the version.