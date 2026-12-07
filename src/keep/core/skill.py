"""Skill: what the tool tells an agent that has decided to drive it."""

from importlib.metadata import metadata
from importlib.metadata import version as distribution_version
from pathlib import Path

from keep.core.manifest import MANIFEST_PATH, load_manifest
from keep.schemas import Capability, KeepError

DISTRIBUTION = "keep"

# One table drives the skill's capability list, so it cannot drift from what the CLI exposes.
# Every capability added to the library gets a row here, naming the capability's own skill:
# the Markdown in the `skills/` folder beside its code, at `capabilities/<name>/skills/skill_<capability>.md`.
CAPABILITIES = (
    Capability("init", "Initialize a portable library.", False, "capabilities/init/skills/skill_init.md"),
    Capability(
        "storage",
        "Inspect storage or manage SMB authentication.",
        False,
        "capabilities/storage/skills/skill_storage.md",
    ),
    Capability(
        "doctor",
        "Check library health and optional prerequisites.",
        False,
        "capabilities/doctor/skills/skill_doctor.md",
    ),
    Capability("save", "Save a URL or caller-supplied capture.", False, "capabilities/save/skills/skill_save.md"),
    Capability(
        "frames", "Capture explicit video moments without a model.", False, "capabilities/frames/skills/skill_frames.md"
    ),
    Capability(
        "yt-search",
        "Search YouTube with transparent backend selection.",
        False,
        "capabilities/yt_search/skills/skill_yt_search.md",
    ),
    Capability("watch", "Track feeds and channels incrementally.", False, "capabilities/watch/skills/skill_watch.md"),
    Capability("auth", "Inspect browser readiness or open sign-in.", False, "capabilities/auth/skills/skill_auth.md"),
    Capability(
        "enrich", "Add grounded summaries, tags and related links.", True, "capabilities/enrich/skills/skill_enrich.md"
    ),
    Capability(
        "fetch", "Discover member articles politely, feed first.", True, "capabilities/fetch/skills/skill_fetch.md"
    ),
    Capability(
        "find", "Answer from saved evidence with verified citations.", True, "capabilities/find/skills/skill_find.md"
    ),
    Capability(
        "find-frames",
        "Save pixel-verified visual video moments.",
        True,
        "capabilities/find_frames/skills/skill_find_frames.md",
    ),
    Capability("search", "Search saved content and metadata.", False, "capabilities/search/skills/skill_search.md"),
    Capability("list", "List saved items.", False, "capabilities/items/skills/skill_list.md"),
    Capability("get", "Read a bounded item slice.", False, "capabilities/items/skills/skill_get.md"),
    Capability("index", "Sync or rebuild the per-machine index.", False, "capabilities/index/skills/skill_index.md"),
    Capability(
        "manifest", "Print the tool's manifest as JSON.", model_backed=False, skill="core/skills/skill_manifest.md"
    ),
    Capability(
        "list-intelligence-models",
        "Print the models the model-backed capabilities run on, with their reasoning efforts, as JSON.",
        model_backed=False,
        skill="capabilities/intelligence_models/skills/skill_list_intelligence_models.md",
    ),
)

# Paths relative to the skill directory. Both ship inside the package, so both resolve after installation.
SKILL_RESOURCES = ("SMART_TOOL.md", "lib.py")


def skill_directory() -> Path:
    """The installed package root, resolved at runtime, where the tool's own files live."""
    return MANIFEST_PATH.parent.resolve()


def version() -> str:
    """The installed package's version, from its metadata."""
    return distribution_version(DISTRIBUTION)


def repository_url() -> str | None:
    """The tool's canonical source, from the package metadata, or None when the package declares none."""
    for entry in metadata(DISTRIBUTION).get_all("Project-URL") or []:
        label, _, url = str(entry).partition(",")
        if label.strip().lower() == "repository":
            return url.strip()
    return None


def capability(name: str) -> Capability:
    """The capability that answers to `name`, as the skill and the CLI both present it."""
    for entry in CAPABILITIES:
        if entry.name == name:
            return entry
    known = ", ".join(entry.name for entry in CAPABILITIES)
    raise KeepError(
        code="unknown-capability",
        message=f"'{name}' is not a capability of this tool.",
        remedy=f"Name one of: {known}.",
    )


def skill_resources() -> list[str]:
    """The files the skill lists, as paths relative to the skill directory."""
    return _installed(SKILL_RESOURCES)


def skill(capability: str | None = None) -> str:
    """The tool's skill, or one capability's skill when named."""
    if capability is None:
        return _tool_skill()
    return _capability_skill(capability)


def _tool_skill() -> str:
    """The tool's skill: the manifest body, the capability list, and where the tool's files are."""
    manifest = load_manifest()
    body = [
        manifest.body,
        "",
        "## Capabilities",
        "",
        f"Each has its own skill: `{manifest.name} <capability> --help`.",
        "",
    ]
    for entry in CAPABILITIES:
        kind = "model-backed" if entry.model_backed else "deterministic"
        body.append(f"- `{entry.name}` [{kind}] -- {entry.summary}")
    return _document(manifest.name, [], manifest.name, body, skill_resources())


def _capability_skill(name: str) -> str:
    """One capability's skill: the same shape as the tool's, scoped to what it takes, returns, and fails on."""
    entry = capability(name)
    tool = load_manifest().name
    # The body and the resources are checked together, so neither can name a file the package does not ship.
    body_path, *resources = _installed((entry.skill, *entry.resources))
    kind = "Model-backed." if entry.model_backed else "Deterministic."
    body = [kind, "", (skill_directory() / body_path).read_text(encoding="utf-8").strip()]
    return _document(
        f"{tool} {entry.name}",
        [f"Part of `{tool}`; `{tool} --help` is the tool's skill."],
        f"{tool} {entry.name}",
        body,
        resources,
    )


def _document(name: str, header: list[str], heading: str, body: list[str], resources: list[str]) -> str:
    """Render one skill, so the tool's and a capability's cannot drift apart in shape."""
    repository = repository_url()
    lines = [f'<skill_content name="{name}">', f"Skill directory: {skill_directory()}"]
    # A caller that can run the tool cannot always read its files, so the canonical source stands in for them.
    if repository:
        lines.append(f"Repository: {repository}")
    lines.append(f"Version: {version()}")
    lines.append("Relative paths in this skill are relative to the skill directory.")
    lines += header
    lines += ["", f"# {heading}", "", *body]
    if resources:
        lines += ["", "<skill_resources>"]
        lines += [f"  <file>{path}</file>" for path in resources]
        lines.append("</skill_resources>")
    lines.append("</skill_content>")
    return "\n".join(lines)


def _installed(paths: tuple[str, ...]) -> list[str]:
    """The given paths, checked against the installed package so a skill can never name a path that is not there."""
    root = skill_directory()
    missing = [path for path in paths if not (root / path).exists()]
    if missing:
        raise KeepError(
            code="skill-file-missing",
            message=f"The skill names paths that are not in the installed package: {', '.join(missing)}.",
            remedy=f"Ship them under {root} or drop them from the skill.",
        )
    return list(paths)
