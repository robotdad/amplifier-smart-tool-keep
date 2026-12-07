"""Command line entry point for Keep."""

import asyncio
from collections.abc import Callable
from functools import wraps
import io
import os
from pathlib import Path
import sys
from typing import Annotated, Any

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
from keep.schemas import KeepError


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


@app.command("init")
@_errors
def init_command(library: LibraryOption = None, json: JsonOption = False) -> None:
    """Initialize a fresh library. Deterministic."""
    _emit(lib.init_library(library), json)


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
    source: str | None = None,
    title: str | None = None,
    author: str | None = None,
    enrich: bool = False,
    json: JsonOption = False,
) -> None:
    """Save a URL or caller-supplied capture. Deterministic."""
    result = asyncio.run(
        lib.save_source(
            target=target,
            library=library,
            refresh=refresh,
            from_file=from_file,
            source=source,
            title=title,
            author=author,
            enrich=enrich,
        )
    )
    _emit(result, json)
    if result.enrichment_skipped_reason:
        typer.echo(result.enrichment_skipped_reason, err=True)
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
