"""Grounded, vocabulary-aware augmentation preserving original captures."""

import json
from pathlib import Path
import re

from pydantic import Field

from keep.index.cache import IndexCache, load_vocabulary
from keep.intelligence.interface import Intelligence
from keep.intelligence.tasks import StrictOutput, prepare, structured
from keep.schemas import (
    DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    AgentProvider,
    EnrichBatchResult,
    EnrichItemResult,
    KeepError,
    ReasoningEffort,
)
from keep.storage.backend import open_backend
from keep.storage.config import load_user_config
from keep.storage.library import LibraryStore, now_iso


class EnrichmentOutput(StrictOutput):
    summary: str = Field(min_length=1)
    tags: list[str]
    cleaned_title: str | None = None
    related_ids: list[str]


async def enrich_item(
    item_id: str,
    library: str | Path | None = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    intelligence: Intelligence | None = None,
) -> EnrichItemResult:
    chosen, model = prepare(intelligence, agent_provider, model)
    store = LibraryStore(open_backend(library))
    marker = store.require_sentinel()
    index = IndexCache(marker.library_id)
    index.sync(store)
    front, metadata, body = store.read_item(item_id)
    bound = int(str(load_user_config().get("enrich_body_chars", 8000)))
    if bound < 1:
        raise KeepError("enrich-bound-invalid", "enrich_body_chars must be positive.", "Repair the per-user config.")
    titles = [{"id": saved_id, "title": store.read_item(saved_id)[0].title} for saved_id in store.list_item_ids()]
    prompt = (
        "Enrich this item. Produce 2-4 grounded sentences in summary. Tags must be lowercase hyphenated slugs; "
        "prefer the existing vocabulary. Suggest related_ids only from existing items, never self. "
        "Set cleaned_title only for a broken/Untitled title or obvious extraction chrome; otherwise null.\n"
        + json.dumps(
            {
                "frontmatter": front.model_dump(),
                "metadata": metadata.model_dump(),
                "body": body[:bound],
                "body_truncated": len(body) > bound,
                "vocabulary": load_vocabulary(marker.library_id),
                "existing_items": titles,
            }
        )
    )
    output = await structured(chosen, model, prompt, EnrichmentOutput, reasoning_effort)
    if any(not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", tag) for tag in output.tags):
        raise KeepError(
            "invalid-enrichment-output",
            "The model returned invalid tag slugs.",
            "Retry enrichment with lowercase hyphenated tags.",
        )
    # Re-read after inference so concurrent notes/assets are not replaced by stale copies.
    front, metadata, body = store.read_item(item_id)
    fields = ("title", "summary", "tags", "related")
    before = {field: getattr(front, field) for field in fields}
    ids = set(store.list_item_ids()) - {item_id}
    front.summary = output.summary
    front.tags = list(dict.fromkeys(output.tags))
    front.related = [f"[[{related_id}]]" for related_id in dict.fromkeys(output.related_ids) if related_id in ids]
    title_updated = bool(output.cleaned_title and output.cleaned_title.strip() and output.cleaned_title != front.title)
    if title_updated and output.cleaned_title:
        front.title = output.cleaned_title.strip()
    metadata.enrichment_history.append(
        {
            "at": now_iso(),
            "model": model,
            "before": before,
            "after": {field: getattr(front, field) for field in fields},
        }
    )
    metadata.updated_at = now_iso()
    paths = [store.markdown_path(item_id), f"items/{item_id}/metadata.json"]
    previous = {path: store.backend.read_bytes(path) for path in paths}
    try:
        store.write_item_update(front, metadata, body)
        index.sync(store)
    except Exception:
        for path, data in previous.items():
            store.backend.write_bytes_atomic(path, data)
        index.sync(store)
        raise
    return EnrichItemResult(
        item_id=item_id,
        summary=front.summary,
        tags=front.tags,
        related=front.related,
        title_updated=title_updated,
        model=model,
        reasoning_effort=reasoning_effort or DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    )


async def enrich_items(
    item_id: str | None = None,
    unenriched: bool = False,
    limit: int | None = None,
    library: str | Path | None = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    intelligence: Intelligence | None = None,
) -> EnrichBatchResult:
    from keep import lib

    chosen, model = prepare(intelligence, agent_provider, model)
    if limit is not None and limit < 1:
        raise KeepError("enrich-limit-invalid", "Limit must be positive.", "Omit limit or use at least 1.")
    if item_id is None and not unenriched:
        raise KeepError(
            "enrich-selector-required", "No enrichment selector supplied.", "Pass an item ID or --unenriched."
        )
    store = LibraryStore(open_backend(library))
    ids = [item_id] if item_id else store.list_item_ids()
    result = EnrichBatchResult()
    for saved_id in ids:
        if unenriched and store.read_item(saved_id)[0].summary:
            result.skipped += 1
            continue
        if limit is not None and len(result.enriched) + len(result.failed) >= limit:
            result.skipped += 1
            continue
        try:
            result.enriched.append(
                await lib.enrich_item(saved_id, library, agent_provider, model, reasoning_effort, chosen)
            )
        except KeepError as error:
            result.failed.append({"item_id": saved_id, "code": error.code, "error": str(error)})
    return result
