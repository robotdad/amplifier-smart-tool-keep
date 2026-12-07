"""Feed-first member discovery, sequential saving, and confirmation-only progress."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import httpx

from keep.acquisition.browser import PolitePacer, select_browser_transport
from keep.acquisition.feeds import FeedEntry, parse_feed
from keep.index.cache import IndexCache
from keep.intelligence.interface import Intelligence
from keep.intelligence.tasks import StrictOutput, prepare, structured
from keep.schemas import (
    DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    AgentProvider,
    FetchCandidate,
    FetchResult,
    KeepError,
    ReasoningEffort,
)
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, canonicalize_url, now_iso


class CandidateOutput(StrictOutput):
    url: str
    title: str
    published: str | None


class DiscoveryOutput(StrictOutput):
    candidates: list[CandidateOutput]
    next_page_url: str | None = None


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None
    return date.replace(tzinfo=UTC) if date.tzinfo is None else date.astimezone(UTC)


async def _feed_first(site: str) -> list[FeedEntry] | None:
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            response = await client.get(site)
            response.raise_for_status()
            try:
                return parse_feed(response.content)
            except KeepError:
                pass
            soup = BeautifulSoup(response.text, "html.parser")
            for link in soup.select('link[rel~="alternate"][href]'):
                if str(link.get("type", "")).lower() in (
                    "application/rss+xml",
                    "application/atom+xml",
                    "application/feed+json",
                ):
                    feed = await client.get(urljoin(str(response.url), str(link["href"])))
                    feed.raise_for_status()
                    return parse_feed(feed.content)
    except (httpx.HTTPError, KeepError):
        return None
    return None


async def fetch_from_site(
    site: str,
    query: str | None = None,
    author: str | None = None,
    since: str | None = None,
    since_last: bool = False,
    watch_id: str | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    transport: str = "auto",
    min_delay: float = 2.0,
    max_delay: float = 4.0,
    library: str | Path | None = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    intelligence: Intelligence | None = None,
) -> FetchResult:
    from keep import lib

    if (
        urlsplit(site).scheme not in ("http", "https")
        or (limit is not None and limit < 1)
        or transport not in ("auto", "direct", "browser-bridge", "browser-profile")
    ):
        raise KeepError(
            "fetch-options-invalid",
            "Invalid site URL, limit or transport.",
            "Use an HTTP URL, positive limit and a supported transport.",
        )
    if since and _date(since) is None:
        raise KeepError("fetch-date-invalid", "Invalid since date.", "Use an ISO date or timestamp.")
    pacer = PolitePacer(min_delay, max_delay)
    chosen, model = prepare(intelligence, agent_provider, model)
    store = LibraryStore(open_backend(library))
    index = IndexCache(store.require_sentinel().library_id)
    index.sync(store)
    watch = store.read_watch(watch_id) if watch_id else None
    if since_last and watch is None:
        matches = [
            record
            for record in store.list_watches()
            if canonicalize_url(record.url) == canonicalize_url(site) and record.author == author
        ]
        if len(matches) != 1:
            raise KeepError(
                "fetch-watch-required",
                "Since-last needs one matching watch.",
                "Pass --watch-id or add a watch for this site/author.",
            )
        watch = matches[0]
    if watch and canonicalize_url(watch.url) != canonicalize_url(site):
        raise KeepError(
            "fetch-watch-mismatch",
            "The watch belongs to a different site.",
            "Use the watch's URL or select the matching watch.",
        )
    author = author or (watch.author if watch else None)
    complete_watch_scope = watch is not None and not query and author == watch.author
    cutoff = _date(since) or (_date(watch.last_checked_at) if since_last and watch and complete_watch_scope else None)
    result = FetchResult(
        site=site,
        query=query,
        author=author,
        dry_run=dry_run,
        transport="feed",
        model=model,
        reasoning_effort=reasoning_effort or DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    )
    entries = await _feed_first(site)
    # An author/date request cannot be answered deterministically by a feed that omits those fields.
    feed_answers = entries is not None and all(
        (not author or entry.author) and (not cutoff or _date(entry.published)) for entry in entries
    )
    raw: list[CandidateOutput] = []
    boundary = False
    browser = None
    if feed_answers and entries is not None:
        for entry in entries:
            text = " ".join((entry.title, entry.content_html or ""))
            if author and author.casefold() not in (entry.author or "").casefold():
                continue
            if query and not all(word in text.casefold() for word in query.casefold().split()):
                continue
            raw.append(CandidateOutput(url=entry.url, title=entry.title, published=entry.published))
    else:
        if transport == "direct":
            raise KeepError(
                "fetch-feed-unavailable",
                "No structured feed answers the request.",
                "Use --transport auto or an authenticated browser transport.",
            )
        browser = select_browser_transport(transport, pacer)
        root = store.backend.resolve_local_path("")
        profile = getattr(browser, "profile_dir", None)
        if root is not None and profile is not None and profile.resolve().is_relative_to(root.resolve()):
            raise KeepError(
                "profile-inside-library",
                "Browser profile cannot be inside the library.",
                "Set KEEP_STATE_DIR outside the library.",
            )
        result.transport = browser.name
        next_url: str | None = site
        visited: set[str] = set()
        try:
            while next_url:
                if canonicalize_url(next_url) in visited:
                    boundary = True
                    break
                visited.add(canonicalize_url(next_url))
                page = await browser.fetch_page(next_url)
                output = await structured(
                    chosen,
                    model,
                    "Identify article URLs matching this request; return only links present in the supplied page. "
                    "Use next_page_url only for a same-site archive continuation. Return published dates when present.\n"
                    + json.dumps(
                        {
                            "query": query,
                            "author": author,
                            "since": cutoff.isoformat() if cutoff else None,
                            "seen_urls": watch.seen_urls if watch else [],
                            "page": page.model_dump(),
                        }
                    ),
                    DiscoveryOutput,
                    reasoning_effort,
                )
                links = {canonicalize_url(link["url"]) for link in page.links}
                for candidate in output.candidates:
                    candidate.url = urljoin(page.final_url, candidate.url)
                    if (
                        urlsplit(candidate.url).scheme not in ("http", "https")
                        or canonicalize_url(candidate.url) not in links
                    ):
                        raise KeepError(
                            "invalid-fetch-output",
                            "Discovery returned an article URL absent from the page.",
                            "Use only observed page links.",
                        )
                    raw.append(candidate)
                next_url = urljoin(page.final_url, output.next_page_url) if output.next_page_url else None
                if next_url and (
                    urlsplit(next_url).netloc != urlsplit(site).netloc or canonicalize_url(next_url) not in links
                ):
                    boundary = True
                    break
                unseen_count = len(
                    {
                        canonicalize_url(entry.url)
                        for entry in raw
                        if not index.find_by_canonical_url(canonicalize_url(entry.url))
                        and not (watch and canonicalize_url(entry.url) in watch.seen_urls)
                        and (not cutoff or ((published := _date(entry.published)) is not None and published >= cutoff))
                    }
                )
                if next_url and limit is not None and unseen_count >= limit:
                    boundary = True
                    break
        finally:
            close = getattr(browser, "aclose", None)
            if close is not None:
                await close()
    unique: dict[str, FetchCandidate] = {}
    for candidate in raw:
        date = _date(candidate.published)
        if cutoff and (date is None or date < cutoff):
            continue
        url = canonicalize_url(candidate.url)
        if urlsplit(url).scheme not in ("http", "https"):
            raise KeepError(
                "invalid-fetch-output", "Discovery returned a non-HTTP URL.", "Use observed HTTP article links."
            )
        unique[url] = FetchCandidate(
            url=url,
            title=candidate.title,
            published=date.isoformat() if date else None,
            already_saved=bool(index.find_by_canonical_url(url) or (watch and url in watch.seen_urls)),
        )
    unseen = [candidate for candidate in unique.values() if not candidate.already_saved]
    selected = unseen if limit is None else unseen[:limit]
    result.remaining_candidates = len(unseen) - len(selected)
    result.remaining_candidates_known = not boundary
    result.pagination_stopped = boundary
    result.capped = boundary or result.remaining_candidates > 0
    result.candidates = [candidate for candidate in unique.values() if candidate.already_saved or candidate in selected]
    if dry_run:
        return result
    for candidate in selected:
        saved = await lib.save_source(
            candidate.url, library=library, transport=result.transport if browser else "auto", pacer=pacer
        )
        if not saved.saved:
            raise KeepError(
                "fetch-save-unconfirmed",
                "A candidate was not confirmed saved; watermark not advanced.",
                "Retry the candidate URL.",
            )
        result.saved.append(saved)
        if watch:
            watch.seen_urls = list(dict.fromkeys([*watch.seen_urls, candidate.url, canonicalize_url(saved.source)]))
            store.write_watch(watch)
            result.watermark_updated = True
    if watch and result.saved and not result.capped and complete_watch_scope:
        watch.last_checked_at = now_iso()
        store.write_watch(watch)
    return result
