"""Picks the agent provider and the model with the installed SDKs faked, so it runs on a bare install.

`FakeIntelligence` and `FakeRun` stand in for an agent provider in a capability's tests: the run's work is a script,
and a cancel stops it the way a drained session ends.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from importlib.machinery import ModuleSpec
from importlib.util import find_spec
from pathlib import Path
import tempfile
from typing import Any

import pytest

from keep.core.skill import repository_url
from keep.intelligence import interface
from keep.intelligence.events import EventLog, fresh_input
from keep.intelligence.interface import (
    AgentRun,
    Intelligence,
    RunDirectory,
    resolve_agent_provider,
    select_intelligence,
)
from keep.intelligence.schemas import AgentEvent, AgentEventKind, AgentRequest, AgentResult, HostWorkspace, Steering
from keep.intelligence.submission import submission_problem
from keep.schemas import AGENT_PROVIDERS, DEFAULT_INTELLIGENCE_MODELS, AgentProvider, KeepError

SESSION = "fake-session"


class FakeRun:
    """An agent run whose work is a script, which a cancel interrupts the way a drained session ends."""

    def __init__(self, request: AgentRequest, script: "Script") -> None:
        self.request = request
        self.steered: list[str] = []
        self.steer_arrived = asyncio.Event()
        self._log = EventLog()
        self._cancelled = asyncio.Event()
        self._task = asyncio.create_task(self._drive(script))

    @property
    def session_id(self) -> str | None:
        return SESSION

    def emit(self, kind: AgentEventKind, text: str = "", data: dict[str, Any] | None = None) -> None:
        self._log.emit(AgentEvent(kind=kind, text=text, data=data or {}))

    def events(self) -> AsyncIterator[AgentEvent]:
        return self._log.replay()

    async def steer(self, message: str) -> None:
        self.steered.append(message)
        self.steer_arrived.set()

    async def cancel(self) -> None:
        self._cancelled.set()
        await asyncio.wait([self._task])

    async def result(self) -> AgentResult:
        return await asyncio.shield(self._task)

    async def _drive(self, script: "Script") -> AgentResult:
        work = asyncio.create_task(script(self))
        cancelled = asyncio.create_task(self._cancelled.wait())
        await asyncio.wait([work, cancelled], return_when=asyncio.FIRST_COMPLETED)
        cancelled.cancel()
        if work.done():
            result = work.result()
        else:
            work.cancel()
            result = AgentResult(cancelled=True, session_id=SESSION)
        self.emit("terminal", result.error or result.text, result.model_dump(mode="json"))
        return result


Script = Callable[[FakeRun], Coroutine[Any, Any, AgentResult]]


async def answers(run: FakeRun) -> AgentResult:
    run.emit("message", "Done.")
    return AgentResult(text="Done.", session_id=SESSION)


async def waits_for_steering(run: FakeRun) -> AgentResult:
    run.emit("message", "Waiting.")
    await run.steer_arrived.wait()
    return AgentResult(text=f"Did: {run.steered[0]}", session_id=SESSION)


async def works_forever(run: FakeRun) -> AgentResult:
    run.emit("message", "Working.")
    await asyncio.Event().wait()
    raise AssertionError("unreachable")


class FakeIntelligence:
    def __init__(self, script: Script = answers) -> None:
        self.implementation = "fake"
        self.steering: Steering = "mid-turn"
        self.runs: list[FakeRun] = []
        self._script = script

    def preflight(self) -> None:
        pass

    async def start(self, request: AgentRequest) -> FakeRun:
        run = FakeRun(request, self._script)
        self.runs.append(run)
        return run


def request(workspace: Path | None = None) -> AgentRequest:
    return AgentRequest(
        initial_message="Do the work.",
        model="some-model",
        workspace=HostWorkspace(path=workspace) if workspace is not None else None,
        timeout_seconds=60,
    )


def only_installed(monkeypatch: pytest.MonkeyPatch, *agent_providers: AgentProvider) -> None:
    modules = {interface.SDK_MODULES[agent_provider] for agent_provider in agent_providers}

    def spec(name: str) -> ModuleSpec | None:
        return ModuleSpec(name, None) if name in modules else None

    monkeypatch.setattr(interface, "find_spec", spec)


@pytest.mark.parametrize("first", range(len(AGENT_PROVIDERS)))
def test_a_named_agent_provider_wins_and_without_a_name_the_first_installed_in_order_is_picked(
    monkeypatch: pytest.MonkeyPatch, first: int
) -> None:
    only_installed(monkeypatch, *AGENT_PROVIDERS[first:])

    assert resolve_agent_provider() == AGENT_PROVIDERS[first]
    assert resolve_agent_provider(AGENT_PROVIDERS[-1]) == AGENT_PROVIDERS[-1]


@pytest.mark.parametrize(
    ("named", "code", "extras"),
    [
        (None, "no-agent-provider", ["all"]),
        ("amplifier-agent", "agent-provider-not-installed", ["amplifier-agent"]),
    ],
)
def test_a_missing_agent_provider_names_the_install_command(
    monkeypatch: pytest.MonkeyPatch, named: AgentProvider | None, code: str, extras: list[str]
) -> None:
    only_installed(monkeypatch)

    with pytest.raises(KeepError) as failure:
        resolve_agent_provider(named)

    assert failure.value.code == code
    assert f'uv tool install "keep[{extras[0]}] @ git+{repository_url()}"' in failure.value.remedy
    for extra in extras:
        assert f"[{extra}]" in failure.value.remedy


@pytest.mark.parametrize("agent_provider", AGENT_PROVIDERS)
def test_an_injected_intelligence_wins_and_otherwise_the_agent_provider_resolves_with_its_default_model(
    monkeypatch: pytest.MonkeyPatch, agent_provider: AgentProvider
) -> None:
    default = DEFAULT_INTELLIGENCE_MODELS[agent_provider]
    if find_spec(interface.SDK_MODULES[agent_provider]) is not None:
        implementation = type(interface.resolve_intelligence(agent_provider, default))
        assert implementation.__module__.endswith(f"intelligence.{agent_provider.replace('-', '_')}")
    only_installed(monkeypatch)
    fake = FakeIntelligence()
    resolved: list[tuple[AgentProvider | None, str | None]] = []

    def resolve(named: AgentProvider | None, model: str | None) -> FakeIntelligence:
        resolved.append((named, model))
        return fake

    assert select_intelligence(fake, agent_provider, None, DEFAULT_INTELLIGENCE_MODELS) == (fake, default)
    assert select_intelligence(fake, None, "some-model", DEFAULT_INTELLIGENCE_MODELS) == (fake, "some-model")
    only_installed(monkeypatch, *AGENT_PROVIDERS)
    monkeypatch.setattr(interface, "resolve_intelligence", resolve)
    assert select_intelligence(None, agent_provider, None, DEFAULT_INTELLIGENCE_MODELS) == (fake, default)
    assert resolved == [(agent_provider, default)]


async def test_the_fake_keeps_the_contract_runs_steers_and_a_cancel_keeps_the_session() -> None:
    intelligence: Intelligence = FakeIntelligence()

    run: AgentRun = await intelligence.start(request())
    result = await run.result()
    steered = await FakeIntelligence(waits_for_steering).start(request())
    await steered.steer("Look again.")
    cancelled = await FakeIntelligence(works_forever).start(request())
    await cancelled.cancel()

    assert (result.text, result.session_id, result.cancelled) == ("Done.", SESSION, False)
    events = [event async for event in run.events()]
    assert [event.kind for event in events] == ["message", "terminal"]
    assert [event async for event in run.events()] == events
    assert (await steered.result()).text == "Did: Look again."
    stopped = await cancelled.result()
    assert (stopped.cancelled, stopped.session_id) == (True, SESSION)
    assert [event.kind async for event in cancelled.events()] == ["message", "terminal"]


def test_a_run_directory_is_a_new_temporary_folder_removed_once_done_or_the_workspace_never_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    base = tmp_path / "temporary"
    base.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(base))
    monkeypatch.chdir(tmp_path)

    first, second, workspace = RunDirectory(request()), RunDirectory(request()), RunDirectory(request(tmp_path))

    assert first.path != second.path
    assert {first.path.parent, second.path.parent} == {base.resolve()}
    assert workspace.path == tmp_path.resolve()
    (first.path / "note.txt").write_text("kept until the run ends", encoding="utf-8")
    for directory in (first, first, second, workspace):
        directory.remove()
    assert list(base.iterdir()) == []
    assert tmp_path.is_dir()


@pytest.mark.parametrize(
    ("submitted", "problem"),
    [
        ({"score": 80}, None),
        (None, "no answer was submitted"),
        ({"score": 120}, "the submission does not match the schema (120 is greater than the maximum of 100)"),
        ({}, "the submission does not match the schema ('score' is a required property)"),
    ],
)
def test_a_submission_is_judged_against_its_schema(submitted: dict[str, Any] | None, problem: str | None) -> None:
    schema = {"type": "object", "properties": {"score": {"type": "integer", "maximum": 100}}, "required": ["score"]}

    assert submission_problem(submitted, schema) == problem


@pytest.mark.parametrize(
    ("input_tokens", "cached", "fresh"),
    [(10, (3, 1), 6), (10, (None, 4), 6), (10, (), 10), (3, (4, 1), 0), (None, (3,), None)],
)
def test_fresh_input_is_the_input_neither_read_from_nor_written_to_a_cache(
    input_tokens: int | None, cached: tuple[int | None, ...], fresh: int | None
) -> None:
    assert fresh_input(input_tokens, *cached) == fresh


@pytest.mark.parametrize("agent_provider", ["amplifier-agent"])
def test_state_lives_in_the_platform_state_directory_under_the_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, agent_provider: AgentProvider
) -> None:
    monkeypatch.setattr(interface.sys, "platform", "linux")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    assert interface.state_directory(agent_provider) == tmp_path / "keep" / agent_provider
