"""The contract every model-backed capability runs through, so the implementation is swappable."""

from collections.abc import AsyncIterator
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Protocol

from keep.core.skill import DISTRIBUTION, repository_url
from keep.intelligence.schemas import IMAGE_MEDIA_TYPES, AgentEvent, AgentRequest, AgentResult, Steering
from keep.schemas import AGENT_PROVIDERS, AgentProvider, KeepError

# The import each agent provider's SDK answers to; its extra is named after the agent provider.
SDK_MODULES: dict[AgentProvider, str] = {
    "amplifier-agent": "amplifier_agent",
}


class AgentRun(Protocol):
    """One running agent: what it does as it happens, a way to talk to it, and how it ended."""

    @property
    def session_id(self) -> str | None:
        """The session a later run resumes, once the agent provider has made it; None before."""
        ...

    def events(self) -> AsyncIterator[AgentEvent]:
        """Every event from the start, then live ones until the run ends with `terminal`."""
        ...

    async def steer(self, message: str) -> None:
        """Send a message to the agent while it works; the implementation's `steering` says how it lands."""
        ...

    async def cancel(self) -> None:
        """End the run and drain it, so its session can still be resumed."""
        ...

    async def result(self) -> AgentResult:
        """Wait for the run to end.

        When the request carries an output schema, the result either holds a conforming
        `output` or an `error`; retry mechanics are the implementation's own business.
        """
        ...


class Intelligence(Protocol):
    """Runs agents against models; the library depends on this contract, never on an SDK."""

    implementation: str
    steering: Steering

    def preflight(self) -> None:
        """Raise KeepError naming exactly what to configure when the implementation cannot run."""
        ...

    async def start(self, request: AgentRequest) -> AgentRun:
        """Start one agent and return once it runs; failures after that end the run with `AgentResult.error`."""
        ...


class RunDirectory:
    """Where one run's agent works: the request's workspace, else a new temporary folder that is never the caller's.

    An implementation makes one as its run is created, gives `path` to its SDK as the working directory, and calls
    `remove` once the run has ended, in the one place every ending passes through: after the result, after a cancel,
    and when the start fails. A temporary folder is gone by the time `result()` or `cancel()` returns, and `start()`
    leaves none behind when it raises. `remove` deletes only a folder this made, never a workspace, and is safe to call
    again. Each run without a workspace gets a folder of its own, so runs at the same time share no files.

        self._directory = RunDirectory(request)
        ...
        finally:
            self._directory.remove()
    """

    def __init__(self, request: AgentRequest) -> None:
        self.temporary = request.workspace is None
        if request.workspace is None:
            self.path = Path(tempfile.mkdtemp(prefix=f"{DISTRIBUTION}-")).resolve()
        else:
            self.path = request.workspace.path.resolve()

    def remove(self) -> None:
        if self.temporary:
            shutil.rmtree(self.path, ignore_errors=True)


def installed(agent_provider: AgentProvider) -> bool:
    """Whether the agent provider's SDK is importable, without importing it."""
    return find_spec(SDK_MODULES[agent_provider]) is not None


def resolve_agent_provider(agent_provider: AgentProvider | None = None) -> AgentProvider:
    """The named agent provider when it is installed, else the first installed one in `AGENT_PROVIDERS` order."""
    if agent_provider is not None:
        if not installed(agent_provider):
            raise KeepError(
                code="agent-provider-not-installed",
                message=f"The {agent_provider} agent provider is not installed.",
                remedy=f"Install keep with it: `uv tool install {_install_source(agent_provider)}`, or "
                f"`uv add {_install_source(agent_provider)}` in a project that uses the library.",
            )
        return agent_provider
    for candidate in AGENT_PROVIDERS:
        if installed(candidate):
            return candidate
    raise KeepError(
        code="no-agent-provider",
        message="Model-backed capabilities need an agent provider and none is installed.",
        remedy=f"Install keep with it: `uv tool install {_install_source('all')}`, or "
        f"`uv add {_install_source('all')}` in a project that uses the library.",
    )


def resolve_intelligence(agent_provider: AgentProvider | None = None, model: str | None = None) -> Intelligence:
    """The shipped implementation for the agent provider `resolve_agent_provider` picks.

    `model` is what its preflight checks, when the implementation can check one before a run.
    """
    match resolve_agent_provider(agent_provider):
        case "amplifier-agent":
            from keep.intelligence.amplifier_agent import AmplifierAgentIntelligence

            return AmplifierAgentIntelligence() if model is None else AmplifierAgentIntelligence(model)


def select_intelligence(
    intelligence: Intelligence | None,
    agent_provider: AgentProvider | None,
    model: str | None,
    default_models: dict[AgentProvider, str],
) -> tuple[Intelligence, str]:
    """The intelligence a capability runs through and the model it asks for.

    An injected intelligence wins over `agent_provider`, which then only picks the default model; with neither
    named, that default is the first agent provider's, since nothing about an injected implementation says which
    agent provider it speaks for.
    """
    if intelligence is None:
        agent_provider = resolve_agent_provider(agent_provider)
        model = default_models[agent_provider] if model is None else model
        return resolve_intelligence(agent_provider, model), model
    return intelligence, default_models[agent_provider or AGENT_PROVIDERS[0]] if model is None else model


def state_directory(agent_provider: AgentProvider) -> Path:
    """The platform's per-user state location for the agent provider, where what a later run resumes lives."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / DISTRIBUTION / agent_provider


def agent_environment(request: AgentRequest) -> dict[str, str]:
    """The variables the agent runs with over this process's: the request's, and its path directories ahead of PATH."""
    variables = dict(request.environment)
    if request.path_directories:
        directories = [str(directory) for directory in request.path_directories]
        inherited = os.environ.get("PATH")
        variables["PATH"] = os.pathsep.join([*directories, inherited] if inherited else directories)
    return variables


def require_showable(images: list[Path]) -> None:
    """Raise unless every image is a file of a type an agent can be shown, before a run starts with it."""
    for image in images:
        if image.suffix.lower() not in IMAGE_MEDIA_TYPES:
            raise KeepError(
                code="image-not-supported",
                message=f"{image} cannot be shown to the agent.",
                remedy=f"Pass an image ending in one of: {', '.join(IMAGE_MEDIA_TYPES)}.",
            )
        if not image.is_file():
            raise KeepError(
                code="image-not-found",
                message=f"{image} is not a file.",
                remedy="Pass the path of an image that exists.",
            )


def _install_source(extra: str) -> str:
    url = repository_url()
    return f'"{DISTRIBUTION}[{extra}] @ git+{url}"' if url else f'"{DISTRIBUTION}[{extra}]"'
