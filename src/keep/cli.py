"""Command line entry point for Keep."""

import asyncio
from collections.abc import Callable
from functools import wraps
import io
import json as json_module
import os
from pathlib import Path
import sys
from typing import Annotated, Any, Literal

from pydantic import BaseModel
import typer

# Typer 0.27 vendors Click, so a command that overrides Click's own hooks has to speak the vendored types.
from typer._click import Context, Parameter
from typer._coercion import bool_flag_type_descriptor
from typer.core import TyperCommand, TyperOption
from typer.models import CommandFunctionType
import yaml

from keep import lib
from keep.core.skill import DISTRIBUTION
from keep.index.cache import SortOrder
from keep.schemas import AgentProvider, ImageFormat, KeepError, ReasoningEffort


class CapabilityCommand(TyperCommand):
    """Every capability answers `-h` with the generated summary and `--help` with its skill from the library."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["add_help_option"] = False
        super().__init__(*args, **kwargs)

    def get_params(self, ctx: Context) -> list[Parameter]:
        def short(ctx: Context, param: Parameter, value: bool) -> None:
            if value and not ctx.resilient_parsing:
                typer.echo(ctx.get_help())
                ctx.exit()

        def capability_skill(ctx: Context, param: Parameter, value: bool) -> None:
            if value and not ctx.resilient_parsing:
                typer.echo(lib.skill(self.name))
                ctx.exit()

        return [
            *super().get_params(ctx),
            TyperOption(
                param_decls=["--version", "-V"],
                type_descriptor=bool_flag_type_descriptor(),
                is_flag=True,
                is_eager=True,
                expose_value=False,
                callback=lambda ctx, param, value: _print_version(value),
                help="Print the version and exit.",
            ),
            TyperOption(
                param_decls=["-h"],
                type_descriptor=bool_flag_type_descriptor(),
                is_flag=True,
                is_eager=True,
                expose_value=False,
                callback=short,
                help="Terse summary of this capability.",
            ),
            TyperOption(
                param_decls=["--help"],
                type_descriptor=bool_flag_type_descriptor(),
                is_flag=True,
                is_eager=True,
                expose_value=False,
                callback=capability_skill,
                help="This capability's skill, for an agent about to call it.",
            ),
        ]


class SmartToolTyper(typer.Typer):
    """A Typer whose commands are CapabilityCommand by default, so a capability added later inherits the help split."""

    def command(
        self, *args: Any, cls: type[TyperCommand] | None = None, **kwargs: Any
    ) -> Callable[[CommandFunctionType], CommandFunctionType]:
        return super().command(*args, cls=cls or CapabilityCommand, **kwargs)


app = SmartToolTyper(
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    # `-h` is the terse summary and `--help` is the skill, at both scopes. On the root, the callback's parameter
    # claims `--help` and Click drops a help option name a parameter already took, which leaves the generated
    # summary on `-h`; on a capability, CapabilityCommand splits the two itself.
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _print_skill(value: bool) -> None:
    """Answer the root `--help` with the skill the library composes, leaving `-h` to Typer."""
    if value:
        typer.echo(lib.skill())
        raise typer.Exit()


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"{DISTRIBUTION} {lib.version()}")
        raise typer.Exit()


@app.callback()
def cli(
    version: Annotated[
        bool,
        typer.Option("--version", "-V", is_eager=True, callback=_print_version, help="Print the version and exit."),
    ] = False,
    help: Annotated[
        bool,
        typer.Option(
            "--help", is_eager=True, callback=_print_skill, help="This tool's skill, for an agent driving it."
        ),
    ] = False,
) -> None:
    """Save, enrich, and search articles, member publications, YouTube transcripts with keyframes, and notes in a portable Obsidian-compatible local or network knowledge library. Reach for it whenever an agent or user needs to save external material consistently or find what has already been saved across projects"""


@app.command()
def manifest() -> None:
    """Print the tool's manifest as JSON. Deterministic."""
    typer.echo(lib.load_manifest().model_dump_json(indent=2))


@app.command()
def list_intelligence_models() -> None:
    """Print the models the model-backed capabilities run on, with their reasoning efforts, as JSON. Deterministic."""
    typer.echo(lib.list_intelligence_models().model_dump_json(indent=2))


def _errors[**P](function: Callable[P, None]) -> Callable[P, None]:
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            function(*args, **kwargs)
        except KeepError as error:
            typer.echo(str(error), err=True)
            if error.details:
                tags = []
                for key in ("stage", "http_status", "retry_after_seconds", "retryable", "auth_mode"):
                    value = error.details.get(key)
                    if (
                        (key == "stage" and value in ("metadata", "captions", "thumbnail", "storyboard", "download"))
                        or (
                            key == "auth_mode"
                            and value
                            in ("anonymous", "cookies_file", "saved_cookies", "env_cookies", "browser_profile")
                        )
                        or (
                            key in ("http_status", "retry_after_seconds", "retryable")
                            and isinstance(value, (int, float, bool))
                        )
                    ):
                        tags.append(f"{key}={value}")
                if tags:
                    typer.echo("[" + " ".join(tags) + "]", err=True)
            raise typer.Exit(1) from None

    return wrapped


def _emit(result: BaseModel, as_json: bool) -> None:
    typer.echo(
        result.model_dump_json(indent=2)
        if as_json
        else yaml.safe_dump(
            result.model_dump(mode="json", exclude_none=True), sort_keys=False, allow_unicode=True
        ).rstrip()
    )


LibraryOption = Annotated[str | None, typer.Option("--library", help="Library path or smb:// location.")]
JsonOption = Annotated[bool, typer.Option("--json", help="Print structured JSON.")]
TransportOption = Annotated[Literal["auto", "direct", "browser-bridge", "browser-profile"], typer.Option("--transport")]


@app.command("init")
@_errors
def init_command(
    library: LibraryOption = None,
    set_default: Annotated[
        bool, typer.Option("--set-default", help="Persist the chosen library as this machine's default.")
    ] = False,
    json: JsonOption = False,
) -> None:
    """Initialize a fresh library or connect to an existing one. Deterministic."""
    _emit(lib.init_library(library, set_default=set_default), json)


@app.command("storage")
@_errors
def storage_command(
    action: Annotated[str, typer.Argument(help="status, auth, or clear.")] = "status",
    library: LibraryOption = None,
    json: JsonOption = False,
) -> None:
    """Inspect storage and manage SMB credentials. Deterministic."""
    if action == "status":
        result = lib.storage_status(library)
    elif action == "clear":
        result = lib.storage_clear(library)
    elif action == "auth":
        username, password = os.environ.get("KEEP_STORAGE_USERNAME"), os.environ.get("KEEP_STORAGE_PASSWORD")
        if username is None or password is None:
            if not sys.stdin.isatty():
                raise KeepError(
                    "storage-auth-required",
                    "No interactive terminal for SMB authentication.",
                    "Set KEEP_STORAGE_USERNAME and KEEP_STORAGE_PASSWORD, optionally KEEP_STORAGE_DOMAIN.",
                )
            username = typer.prompt("Storage username")
            password = typer.prompt("Storage password", hide_input=True)
        result = lib.storage_auth(library, username, password)
    else:
        raise KeepError("storage-action-invalid", "Unknown storage action.", "Use status, auth or clear.")
    _emit(result, json)


@app.command("doctor")
@_errors
def doctor_command(library: LibraryOption = None, json: JsonOption = False) -> None:
    """Check library health and optional prerequisites. Deterministic."""
    result = asyncio.run(lib.run_doctor(library))
    _emit(result, json)
    if not result.ok:
        raise typer.Exit(1)


@app.command("save")
@_errors
def save_command(
    target: Annotated[str | None, typer.Argument(help="URL or capture path.")] = None,
    library: LibraryOption = None,
    refresh: bool = False,
    from_file: Annotated[Path | None, typer.Option("--from-file")] = None,
    transcript_file: Annotated[Path | None, typer.Option("--transcript-file")] = None,
    source: str | None = None,
    title: str | None = None,
    author: str | None = None,
    enrich: bool = False,
    image_format: Annotated[ImageFormat, typer.Option("--format")] = "jpg",
    chapter_offset: float = 0.0,
    include_chapters: Annotated[bool, typer.Option("--chapters/--no-chapters")] = True,
    keep_video: bool = False,
    keep_audio: bool = False,
    cookies_file: Path | None = None,
    languages: Annotated[list[str] | None, typer.Option("--language")] = None,
    transport: TransportOption = "auto",
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    json: JsonOption = False,
) -> None:
    """Save a URL or caller-supplied capture. Deterministic."""
    result = asyncio.run(
        lib.save_source(
            target=target,
            library=library,
            refresh=refresh,
            from_file=from_file,
            transcript_file=transcript_file,
            source=source,
            title=title,
            author=author,
            enrich=enrich,
            image_format=image_format,
            chapter_offset=chapter_offset,
            include_chapters=include_chapters,
            keep_video=keep_video,
            keep_audio=keep_audio,
            cookies_file=cookies_file,
            languages=languages,
            transport=transport,
            agent_provider=agent_provider,
            model=model,
            reasoning_effort=reasoning_effort,
        )
    )
    _emit(result, json)
    for warning in result.warnings:
        typer.echo(warning, err=True)
    if result.assets_failed:
        typer.echo(f"{result.assets_failed} image(s) failed; original URLs and errors remain in provenance.", err=True)


@app.command("search")
@_errors
def search_command(
    query: Annotated[str | None, typer.Argument()] = None,
    library: LibraryOption = None,
    url: str | None = None,
    tag: str | None = None,
    author: str | None = None,
    site: str | None = None,
    source_type: Annotated[str | None, typer.Option("--type")] = None,
    since: str | None = None,
    until: str | None = None,
    has_images: bool | None = None,
    sort: SortOrder = "relevance",
    limit: int = 20,
    json: JsonOption = False,
) -> None:
    """Search local FTS5 and structured metadata. Deterministic."""
    _emit(
        lib.search_library(
            query=query,
            library=library,
            url=url,
            tag=tag,
            author=author,
            site=site,
            source_type=source_type,
            since=since,
            until=until,
            has_images=has_images,
            sort=sort,
            limit=limit,
        ),
        json,
    )


@app.command("list")
@_errors
def list_command(
    library: LibraryOption = None, limit: int = 20, sort: SortOrder = "chronological", json: JsonOption = False
) -> None:
    """List saved item metadata. Deterministic."""
    _emit(lib.list_items(library=library, limit=limit, sort=sort), json)


@app.command("get")
@_errors
def get_command(
    item_id: str,
    library: LibraryOption = None,
    offset: int = 0,
    limit: int = 8000,
    section: str | None = None,
    json: JsonOption = False,
) -> None:
    """Read a bounded item slice. Deterministic."""
    _emit(lib.get_item(item_id=item_id, library=library, offset=offset, limit=limit, section=section), json)


@app.command("index")
@_errors
def index_command(library: LibraryOption = None, rebuild: bool = False, json: JsonOption = False) -> None:
    """Sync or rebuild the per-machine index. Deterministic."""
    _emit(lib.sync_index(library=library, rebuild=rebuild), json)


@app.command("frames")
@_errors
def frames_command(
    item_id: str,
    at: Annotated[list[str] | None, typer.Option("--at")] = None,
    time_range: Annotated[str | None, typer.Option("--range")] = None,
    every_seconds: Annotated[str | None, typer.Option("--every")] = None,
    matching: str | None = None,
    image_format: Annotated[ImageFormat, typer.Option("--format")] = "jpg",
    force: bool = False,
    cookies_file: Path | None = None,
    library: LibraryOption = None,
    json: JsonOption = False,
) -> None:
    """Extract timestamp, range or transcript-matched frames. Deterministic."""
    _emit(
        lib.extract_frames(
            item_id=item_id,
            at=at,
            time_range=time_range,
            every_seconds=every_seconds,
            matching=matching,
            image_format=image_format,
            force=force,
            cookies_file=cookies_file,
            library=library,
        ),
        json,
    )


@app.command("yt-search")
@_errors
def yt_search_command(
    query: str,
    max_results: int = 10,
    order: str = "relevance",
    duration: str | None = None,
    published_after: str | None = None,
    published_before: str | None = None,
    channel_id: str | None = None,
    region_code: str | None = None,
    hd_only: bool = False,
    video_caption: str | None = None,
    resource_type: str = "video",
    page_token: str | None = None,
    force_backend: str | None = None,
    json: JsonOption = False,
) -> None:
    """Search YouTube, reporting backend and degraded filters. Deterministic."""
    _emit(
        lib.youtube_search(
            query=query,
            max_results=max_results,
            order=order,
            duration=duration,
            published_after=published_after,
            published_before=published_before,
            channel_id=channel_id,
            region_code=region_code,
            hd_only=hd_only,
            video_caption=video_caption,
            resource_type=resource_type,
            page_token=page_token,
            force_backend=force_backend,
        ),
        json,
    )


@app.command("watch")
@_errors
def watch_command(
    action: Annotated[str, typer.Argument(help="add, list, check or remove.")] = "list",
    name_or_id: Annotated[str | None, typer.Argument(help="Name for add, watch ID for check/remove.")] = None,
    url: Annotated[str | None, typer.Argument()] = None,
    kind: Literal["feed", "youtube_channel", "site_author", "site"] | None = None,
    author: str | None = None,
    limit: int | None = None,
    library: LibraryOption = None,
    json: JsonOption = False,
) -> None:
    """Manage structured-source watches and watermarks. Deterministic."""
    if action == "add" and name_or_id and url:
        _emit(lib.watch_add(name=name_or_id, url=url, kind=kind, author=author, library=library), json)
    elif action == "list":
        watches = [watch.model_dump(mode="json") for watch in lib.watch_list(library=library)]
        typer.echo(json_module.dumps(watches, indent=2) if json else yaml.safe_dump(watches, sort_keys=False).rstrip())
    elif action == "check":
        _emit(asyncio.run(lib.watch_check(watch_id=name_or_id, limit=limit, library=library)), json)
    elif action == "remove" and name_or_id:
        removed = lib.watch_remove(watch_id=name_or_id, library=library)
        typer.echo(json_module.dumps({"removed": removed}) if json else f"removed: {str(removed).lower()}")
    else:
        raise KeepError(
            "watch-action-invalid", "Invalid watch invocation.", "Use add NAME URL, list, check [ID], or remove ID."
        )


@app.command("auth")
@_errors
def auth_command(
    site_or_status: Annotated[str, typer.Argument()] = "status",
    site: str | None = None,
    json: JsonOption = False,
    import_cookies: Annotated[bool, typer.Option("--import-cookies")] = False,
    clear_cookies: Annotated[bool, typer.Option("--clear-cookies")] = False,
    from_file: Annotated[Path | None, typer.Option("--from-file")] = None,
) -> None:
    """Inspect browser readiness or sign in directly. Deterministic."""
    if import_cookies or clear_cookies or from_file is not None or site_or_status == "youtube":
        if (
            site_or_status != "youtube"
            or import_cookies == clear_cookies
            or (from_file is not None and not import_cookies)
        ):
            raise KeepError(
                "auth-action-invalid",
                "Invalid YouTube cookie action.",
                "Use keep auth youtube --import-cookies [--from-file PATH] or --clear-cookies.",
            )
        if clear_cookies:
            result = lib.clear_youtube_cookies()
        elif from_file is not None:
            result = lib.import_youtube_cookies(from_file=from_file)
        else:
            if sys.stdin.isatty():
                typer.echo(
                    "In a signed-in YouTube incognito/private window, open DevTools > Network, reload, "
                    "select the document request and copy its cookie: request header or Copy as cURL. "
                    "Close the window without logging out to avoid cookie rotation. "
                    "Paste here, then end input with Ctrl-D (Ctrl-Z then Enter on Windows).",
                    err=True,
                )
            try:
                raw = sys.stdin.read()
            except (OSError, UnicodeError):
                raise KeepError(
                    "cookies-invalid",
                    "Cannot read cookie input from stdin.",
                    "Pipe a cookie header or pass --from-file PATH.",
                ) from None
            result = lib.import_youtube_cookies(raw=raw)
    else:
        result = lib.auth_status(site) if site_or_status == "status" else lib.auth_site(site_or_status)
    _emit(result, json)


@app.command("enrich")
@_errors
def enrich_command(
    item_id: Annotated[str | None, typer.Argument()] = None,
    unenriched: bool = False,
    limit: int | None = None,
    library: LibraryOption = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    json: JsonOption = False,
) -> None:
    """Add grounded summary, tags and related links. Model-backed."""
    if item_id and not unenriched:
        _emit(asyncio.run(lib.enrich_item(item_id, library, agent_provider, model, reasoning_effort)), json)
    else:
        result = asyncio.run(
            lib.enrich_items(item_id, unenriched, limit, library, agent_provider, model, reasoning_effort)
        )
        _emit(result, json)
        if result.failed:
            raise typer.Exit(1)


@app.command("fetch")
@_errors
def fetch_command(
    site: Annotated[str, typer.Option("--site")],
    query: str | None = None,
    author: str | None = None,
    since: str | None = None,
    since_last: bool = False,
    watch_id: str | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    transport: TransportOption = "auto",
    min_delay: float = 2.0,
    max_delay: float = 4.0,
    library: LibraryOption = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    json: JsonOption = False,
) -> None:
    """Discover and save member articles politely. Model-backed."""
    _emit(
        asyncio.run(
            lib.fetch_from_site(
                site,
                query,
                author,
                since,
                since_last,
                watch_id,
                limit,
                dry_run,
                transport,
                min_delay,
                max_delay,
                library,
                agent_provider,
                model,
                reasoning_effort,
            )
        ),
        json,
    )


@app.command("find")
@_errors
def find_command(
    query: str,
    tag: str | None = None,
    author: str | None = None,
    site: str | None = None,
    source_type: Annotated[str | None, typer.Option("--type")] = None,
    since: str | None = None,
    until: str | None = None,
    library: LibraryOption = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    json: JsonOption = False,
) -> None:
    """Answer from verified saved-library evidence only. Model-backed."""
    _emit(
        asyncio.run(
            lib.find_in_library(
                query, tag, author, site, source_type, since, until, library, agent_provider, model, reasoning_effort
            )
        ),
        json,
    )


@app.command("find-frames")
@_errors
def find_frames_command(
    item_id: str,
    intent: Annotated[str, typer.Option("--intent")],
    image_format: Annotated[ImageFormat, typer.Option("--format")] = "jpg",
    max_frames: int | None = None,
    cookies_file: Path | None = None,
    library: LibraryOption = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    json: JsonOption = False,
) -> None:
    """Inspect pixels and save verified video moments. Model-backed."""
    _emit(
        asyncio.run(
            lib.find_visual_frames(
                item_id,
                intent,
                image_format,
                max_frames,
                cookies_file,
                library,
                agent_provider,
                model,
                reasoning_effort,
            )
        ),
        json,
    )


def main() -> int:
    # A Windows console or pipe defaults to a legacy code page, which cannot encode much of what a tool prints.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    try:
        app()
    except KeepError as error:
        typer.echo(error, err=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
