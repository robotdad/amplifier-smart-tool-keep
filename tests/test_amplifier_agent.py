"""Drives the Amplifier Agent adapter with the SDK faked, so neither a provider key nor a network is needed."""

import asyncio
import base64
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime
from decimal import Decimal
import os
from pathlib import Path
import tempfile
from typing import Any, Literal

import pytest

pytest.importorskip("amplifier_agent")

from amplifier_agent import (
    BUILTIN_TOOLS,
    AgentError,
    AgentOptions,
    ApprovalRequest,
    ApprovalRequestEvent,
    Event,
    ImagePart,
    OutputDelta,
    Progress,
    ProviderRecord,
    ReasoningFinal,
    SessionRecord,
    TextPart,
    Tool,
    ToolCall,
    ToolCallEvent,
    ToolContext,
    ToolFailed,
    ToolResolution,
    ToolResultEvent,
    TurnInput,
    TurnResult,
    Usage,
    UsageEntry,
    UsageEvent,
)
from amplifier_agent import McpServer as AmplifierMcpServer

from keep.intelligence import amplifier_agent as adapter
from keep.intelligence.amplifier_agent import AmplifierAgentIntelligence
from keep.intelligence.interface import state_directory
from keep.intelligence.schemas import AgentEvent, AgentRequest, HostWorkspace, McpServer
from keep.schemas import KeepError

SESSION = "fake-session"
MODEL = "openai/gpt-6.1-sol"
SCHEMA = {"type": "object", "properties": {"score": {"type": "integer", "maximum": 100}}, "required": ["score"]}
State = Literal["success", "failure", "rejected", "cancelled"]


def agent_error(code: str = "provider_failed") -> AgentError:
    return AgentError(code=code, category="provider", message="The provider refused.", remedy="Check the key.")


class FakeTurn:
    """One turn whose events a script pushes, ending at the first TurnResult."""

    def __init__(self, world: "FakeWorld", options: AgentOptions, number: int) -> None:
        self.world = world
        self.options = options
        self.number = number
        self.cancelled = asyncio.Event()
        self.ended = False
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._sequence = 0

    def push(self, *payloads: Any) -> None:
        for payload in payloads:
            self._queue.put_nowait(payload)

    def finish(self, state: State = "success", text: str = "", error: AgentError | None = None) -> None:
        content = [TextPart(text=text)] if text else None
        self.push(TurnResult(state=state, content=content, error=error, usage=self.world.usage))

    async def submit(self, arguments: dict[str, Any]) -> None:
        """Call the submit tool the way the runtime does, reporting its resolution as events."""
        tool = self.options.tools[-1] if self.options.tools else None
        assert isinstance(tool, Tool)
        call_id = f"submit-{self.number}-{self._sequence}"
        self.push(ToolCallEvent(call=ToolCall(call_id=call_id, name=tool.name, source="caller", arguments=arguments)))
        try:
            reply = await tool.handler(arguments, ToolContext(call_id=call_id))
        except ToolFailed as failure:
            error = AgentError(code="tool_failed", category="tool", message=str(failure), remedy="")
            self.push(ToolResultEvent(resolution=ToolResolution(call_id=call_id, outcome="failed", error=error)))
            return
        assert isinstance(reply, str)
        self.push(ToolResultEvent(resolution=ToolResolution(call_id=call_id, outcome="completed", content=reply)))

    async def events(self) -> AsyncIterator[Event]:
        while True:
            payload = await self._queue.get()
            if isinstance(payload, Exception):
                raise payload
            self._sequence += 1
            self.ended = isinstance(payload, TurnResult)
            yield Event("turn-events/1", SESSION, f"turn-{self.number}", self._sequence, "event", payload)
            if self.ended:
                return

    async def cancel(self) -> None:
        self.world.cancels += 1
        self.cancelled.set()


Script = Callable[[FakeTurn], Coroutine[Any, Any, None]]


class FakeWorld:
    """Stands in for the SDK and records what the adapter asked of it."""

    def __init__(self, *scripts: Script) -> None:
        self.scripts = list(scripts)
        self.options: list[AgentOptions] = []
        self.inputs: list[TurnInput] = []
        self.turns: list[FakeTurn] = []
        self.calls: list[str] = []
        self.cancels = 0
        self.failure: Exception | None = None
        self.session_failure: Exception | None = None
        self.turn_failure: Exception | None = None
        self.usage: Usage | None = None
        self.providers: list[ProviderRecord] = []
        self.directories_existed: list[bool] = []
        self._tasks: set[asyncio.Task[None]] = set()

    async def create_agent(self, options: AgentOptions) -> Any:
        self.calls.append("create_agent")
        self.options.append(options)
        if options.working_directory is not None:
            self.directories_existed.append(Path(options.working_directory).is_dir())
        if self.failure is not None:
            raise self.failure
        world = self

        class Session:
            def __init__(self, session_id: str = SESSION) -> None:
                now = datetime.now(UTC)
                self.info = SessionRecord(
                    session_id, "durable", "openai", "m", working_directory=".", created_at=now, updated_at=now
                )
                self.current: FakeTurn | None = None

            async def start_turn(self, turn_input: TurnInput) -> FakeTurn:
                world.calls.append("start_turn")
                if self.current is not None and not self.current.ended:
                    raise AgentError(code="busy", category="state", message="A turn is active.", remedy="")
                if world.turn_failure is not None and self.current is not None:
                    raise world.turn_failure
                world.inputs.append(turn_input)
                turn = self.current = FakeTurn(world, options, len(world.turns))
                world.turns.append(turn)
                task = asyncio.create_task(world.scripts.pop(0)(turn))
                world._tasks.add(task)
                return turn

            async def close(self) -> None:
                world.calls.append("session.close")

        class Agent:
            async def create_session(self) -> Session:
                world.calls.append("create_session")
                if world.session_failure is not None:
                    raise world.session_failure
                return Session()

            async def resume_session(self, session_id: str) -> Session:
                world.calls.append(f"resume_session {session_id}")
                return Session(session_id)

            async def close(self) -> None:
                world.calls.append("agent.close")

        return Agent()

    async def list_providers(self) -> list[ProviderRecord]:
        return self.providers


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., FakeWorld]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def install(*scripts: Script) -> FakeWorld:
        fake = FakeWorld(*scripts)
        monkeypatch.setattr(adapter, "create_agent", fake.create_agent)
        monkeypatch.setattr(adapter, "list_providers", fake.list_providers)
        return fake

    return install


@pytest.fixture
def temporary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Where a run without a workspace makes its folder, with the caller working somewhere else."""
    (tmp_path / "temporary").mkdir()
    (tmp_path / "caller").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temporary"))
    monkeypatch.chdir(tmp_path / "caller")
    return tmp_path / "temporary"


def answers(*deltas: str) -> Script:
    async def script(turn: FakeTurn) -> None:
        turn.push(*(OutputDelta(content=[TextPart(text=delta)]) for delta in deltas))
        turn.finish(text="".join(deltas))

    return script


def ends(state: State, text: str = "", error: AgentError | None = None) -> Script:
    async def script(turn: FakeTurn) -> None:
        turn.finish(state, text, error)

    return script


async def keeps_working(turn: FakeTurn) -> None:
    turn.push(OutputDelta(content=[TextPart(text="Working.")]))
    await turn.cancelled.wait()
    error = AgentError(code="turn_cancelled", category="cancelled", message="The caller cancelled the turn.", remedy="")
    turn.finish("cancelled", "Working.", error)


async def finishes_anyway(turn: FakeTurn) -> None:
    await turn.cancelled.wait()
    turn.finish(text="Already done.")


def submits(*attempts: dict[str, Any], text: str = "") -> Script:
    async def script(turn: FakeTurn) -> None:
        for arguments in attempts:
            await turn.submit(arguments)
        turn.finish(text=text)

    return script


def request(workspace: Path | None = None, **fields: Any) -> AgentRequest:
    workspace_ = HostWorkspace(path=workspace) if workspace is not None else None
    return AgentRequest(initial_message="Do the work.", model=MODEL, workspace=workspace_, timeout_seconds=60, **fields)


async def test_bounded_read_only_task_has_only_submit_and_no_hidden_repair_turns(
    world: Callable[..., FakeWorld],
) -> None:
    fake = world(submits({"score": 999}))
    run = await AmplifierAgentIntelligence().start(request(output_schema=SCHEMA, read_only=True, output_retries=0))
    result = await run.result()
    assert result.error
    assert "No valid submission after 0 retries" in result.error
    assert len(fake.options[0].tools or []) == 1
    assert len(fake.inputs) == 1


async def test_cancellation_while_starting_drains_the_created_run(
    monkeypatch: pytest.MonkeyPatch,
    temporary: Path,
) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def blocked_create(options: AgentOptions) -> Any:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(adapter, "create_agent", blocked_create)
    monkeypatch.setattr(adapter, "DRAIN_SECONDS", 0)
    task = asyncio.create_task(AmplifierAgentIntelligence().start(request()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set()
    assert not list(temporary.iterdir())


async def collect(run: adapter.AmplifierAgentRun) -> list[AgentEvent]:
    return [each async for each in run.events()]


def texts(turn_input: TurnInput) -> list[str]:
    return [part.text for part in turn_input.content if isinstance(part, TextPart)]


async def test_a_run_in_a_workspace_gets_its_agent_options_and_its_sdk_events_become_events_ending_in_one_terminal(
    world: Callable[..., FakeWorld], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def script(turn: FakeTurn) -> None:
        empty = Usage(entries=[UsageEntry(provider="openai", model="gpt-6.1-sol")])
        failed = AgentError(code="tool_failed", category="tool", message="no such file", remedy="")
        turn.push(
            UsageEvent(snapshot=empty),
            ReasoningFinal(text=""),
            OutputDelta(content=[TextPart(text="Let me ")]),
            OutputDelta(content=[TextPart(text="look.")]),
            ReasoningFinal(text="Think."),
            ToolCallEvent(call=ToolCall(call_id="1", name="bash", source="built-in", arguments={"command": "ls"})),
            ApprovalRequestEvent(request=ApprovalRequest(request_id="a", summary="bash")),
            Progress(data={"context": {"compacted": True}}),
            ToolResultEvent(resolution=ToolResolution(call_id="1", outcome="completed", content="x" * 2000)),
            ToolCallEvent(call=ToolCall(call_id="m1", name="mcp_notes_find", source="mcp", arguments={"q": "kiwi"})),
            ToolResultEvent(resolution=ToolResolution(call_id="m1", outcome="failed", error=failed)),
            OutputDelta(content=[TextPart(text="Done")]),
            OutputDelta(content=[TextPart(text=".")]),
        )
        turn.finish(text="Let me look.Done.")

    fake = world(script)
    cost = {"USD": Decimal("0.0125")}
    entry = UsageEntry(
        provider="openai", model="gpt-6.1-sol", tokens_in=10, tokens_out=2, cache_read_tokens=4, cost=cost
    )
    fake.usage = Usage(entries=[entry])
    monkeypatch.setenv("PATH", "/usr/bin")
    image = tmp_path / "shot.JPG"
    image.write_bytes(b"\xff\xd8 not really a jpeg")
    servers = {
        "notes": McpServer(command="notes", args=["--stdio"], env={"T": "x"}, cwd=tmp_path),
        "plain": McpServer(command="p"),
    }
    asked = request(
        tmp_path,
        reasoning_effort="max",
        skill_directories=[tmp_path / "skills", tmp_path / "more"],
        session_directory=tmp_path / "session",
        mcp_servers=servers,
        images=[image],
        path_directories=[tmp_path / "shim"],
        environment={"TOOL_RUN_ID": "run-1"},
    )

    run = await AmplifierAgentIntelligence().start(asked)
    known_once_started = run.session_id
    result = await run.result()
    events = await collect(run)

    assert (known_once_started, result.error, result.session_id) == (SESSION, None, SESSION)
    assert result.text == "Let me look.Done."
    [options] = fake.options
    expected = {
        "provider": "openai",
        "model": "gpt-6.1-sol",
        "reasoning_effort": "max",
        "working_directory": tmp_path.resolve(),
        "sessions_directory": tmp_path / "session",
        "skills": [str(tmp_path / "skills"), str(tmp_path / "more")],
        "approvals": "allow",
        "smart_tools": False,
        "tools": None,
        "environment": {"PATH": f"{tmp_path / 'shim'}{os.pathsep}/usr/bin", "TOOL_RUN_ID": "run-1"},
        "mcp_servers": [
            AmplifierMcpServer(name="notes", transport="stdio", command="notes", args=["--stdio"], env={"T": "x"}),
            AmplifierMcpServer(name="plain", transport="stdio", command="p", args=[], env=None),
        ],
    }
    assert {name: getattr(options, name) for name in expected} == expected
    assert "TOOL_RUN_ID" not in os.environ
    picture = ImagePart(media_type="image/jpeg", data=base64.b64encode(image.read_bytes()).decode())
    assert fake.inputs[0].content == [TextPart(text="Do the work."), picture]
    assert fake.calls[-2:] == ["session.close", "agent.close"]

    kinds = "message reasoning tool_call tool_result tool_call tool_result message usage terminal"
    assert [each.kind for each in events] == kinds.split()
    said, thought, call, outcome, mcp_call, mcp_failure, done, usage, terminal = events
    assert (said.text, thought.text, done.text, outcome.text) == ("Let me look.", "Think.", "Done.", "x" * 2000)
    assert call.data == {"tool_call_id": "1", "tool_name": "bash", "arguments": {"command": "ls"}, "source": "built-in"}
    assert (mcp_call.text, mcp_call.data["source"]) == ('mcp_notes_find {"q": "kiwi"}', "mcp")
    assert (mcp_failure.text, mcp_failure.data["success"], mcp_failure.data["error"]) == (
        "no such file",
        False,
        "no such file",
    )
    assert (usage.data["model"], usage.data["fresh_input_tokens"], usage.data["cost"]) == (MODEL, 6, {"USD": 0.0125})
    assert terminal.data == result.model_dump(mode="json")
    assert all(each.time.tzinfo is not None for each in events)
    assert await collect(run) == events


async def test_without_a_workspace_a_run_and_a_resume_each_work_in_a_temporary_folder_removed_after_the_result(
    world: Callable[..., FakeWorld], temporary: Path
) -> None:
    fake = world(answers("done"), answers("again"))

    first = await (await AmplifierAgentIntelligence().start(request(reasoning_effort=None))).result()
    resume = request(resume="earlier", mcp_servers={"notes": McpServer(command="notes")})
    again = await (await AmplifierAgentIntelligence().start(resume)).result()

    assert (first.text, again.text, again.session_id) == ("done", "again", "earlier")
    assert fake.calls.count("create_session") == 1
    assert "resume_session earlier" in fake.calls
    created, resumed = fake.options
    assert {Path(str(each.working_directory)).parent for each in (created, resumed)} == {temporary.resolve()}
    assert (created.reasoning_effort, created.skills) == (None, [])
    # A named sessions directory holds the session by id alone, whichever folder the agent works in.
    assert created.sessions_directory == resumed.sessions_directory == state_directory("amplifier-agent")
    assert resumed.mcp_servers == [AmplifierMcpServer(name="notes", transport="stdio", command="notes", args=[])]
    assert fake.directories_existed == [True, True]
    assert list(temporary.iterdir()) == []


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"model": "gpt-6.1-sol"}, "amplifier-agent-model-invalid"),
        ({"model": "openai/"}, "amplifier-agent-model-invalid"),
        (
            {"mcp_servers": {"notes": McpServer(command="notes", cwd=Path("/srv"))}},
            "amplifier-agent-mcp-cwd-not-supported",
        ),
        (
            {"workspace": True, "mcp_servers": {"notes": McpServer(command="notes", cwd=Path("/srv"))}},
            "amplifier-agent-mcp-cwd-not-supported",
        ),
        ({"images": ["notes.txt"]}, "image-not-supported"),
        ({"images": ["missing.png"]}, "image-not-found"),
        ({"failure": agent_error("engine_unavailable")}, "amplifier-agent-start-failed"),
        ({"session_failure": RuntimeError("disk full")}, "amplifier-agent-start-failed"),
    ],
)
async def test_a_run_that_cannot_start_is_refused_by_name_and_leaves_no_folder(
    world: Callable[..., FakeWorld], temporary: Path, fields: dict[str, Any], code: str
) -> None:
    fake = world()
    fake.failure = fields.pop("failure", None)
    fake.session_failure = fields.pop("session_failure", None)
    (temporary.parent / "notes.txt").write_text("not an image", encoding="utf-8")
    images = [temporary.parent / image for image in fields.pop("images", [])]
    workspace = temporary.parent if fields.pop("workspace", False) else None
    model = fields.pop("model", MODEL)
    asked = request(workspace, images=images, **fields).model_copy(update={"model": model})

    with pytest.raises(KeepError) as failure:
        await AmplifierAgentIntelligence().start(asked)

    assert (failure.value.code, bool(failure.value.remedy)) == (code, True)
    starting = fake.failure is not None or fake.session_failure is not None
    assert fake.directories_existed == ([True] if starting else [])
    assert list(temporary.iterdir()) == []


@pytest.mark.parametrize("first", [keeps_working, finishes_anyway], ids=["cancels-the-turn", "arrives-as-it-ends"])
async def test_a_steer_restarts_the_turn_with_the_message_in_the_same_session(
    world: Callable[..., FakeWorld], first: Script
) -> None:
    fake = world(first, answers("Went left."))

    run = await AmplifierAgentIntelligence().start(request())
    await run.steer("Go left.")
    result = await run.result()

    assert AmplifierAgentIntelligence().steering == "restart"
    assert (result.text, result.error, result.cancelled) == ("Went left.", None, False)
    assert (fake.cancels, [texts(each) for each in fake.inputs]) == (1, [["Do the work."], ["Go left."]])
    assert fake.calls.count("create_session") == 1
    with pytest.raises(KeepError) as failure:
        await run.steer("Too late.")
    assert (failure.value.code, SESSION in failure.value.remedy) == ("agent-run-finished", True)


@pytest.mark.parametrize("stop", ["cancel", "timeout"])
async def test_a_cancel_or_a_timeout_cancels_and_drains_the_turn_keeps_the_session_and_removes_the_temporary_folder(
    world: Callable[..., FakeWorld], temporary: Path, stop: str
) -> None:
    fake = world(keeps_working)

    run = await AmplifierAgentIntelligence().start(
        request().model_copy(update={"timeout_seconds": 0.05 if stop == "timeout" else 60})
    )
    if stop == "cancel":
        assert len(list(temporary.iterdir())) == 1
        await run.cancel()
    result = await run.result()

    assert (result.cancelled, result.session_id) == (stop == "cancel", SESSION)
    assert (fake.cancels, fake.turns[0].ended) == (1, True)
    if stop == "cancel":
        assert (result.error, result.text) == (None, "Working.")
    else:
        assert result.error is not None
        assert "0.05 seconds" in result.error
        assert SESSION in result.error
    assert fake.calls[-2:] == ["session.close", "agent.close"]
    assert (await collect(run))[-1].kind == "terminal"
    assert list(temporary.iterdir()) == []


async def breaks_off(turn: FakeTurn) -> None:
    entry = UsageEntry(provider="openai", model="gpt-6.1-sol", tokens_in=7, tokens_out=2)
    turn.push(UsageEvent(snapshot=Usage(entries=[entry])), RuntimeError("stream broke"))


@pytest.mark.parametrize(
    ("scripts", "error", "usage"),
    [
        ([ends("failure", "Partial.", agent_error())], "provider_failed: The provider refused. Check the key.", None),
        ([ends("rejected")], "The turn ended rejected.", None),
        ([breaks_off], "RuntimeError: stream broke", (7, 2, True)),
        ([submits(), ends("success")], "RuntimeError: disk full", None),
    ],
    ids=["failed-turn", "rejected-turn", "stream-breaks", "next-turn-does-not-start"],
)
async def test_a_failure_during_the_run_is_the_result_s_error_and_everything_closes(
    world: Callable[..., FakeWorld],
    temporary: Path,
    scripts: list[Script],
    error: str,
    usage: tuple[int, int, bool] | None,
) -> None:
    fake = world(*scripts)
    fake.turn_failure = RuntimeError("disk full")

    run = await AmplifierAgentIntelligence().start(request(output_schema=SCHEMA))
    result = await run.result()
    events = await collect(run)

    assert (result.error, result.cancelled) == (error, False)
    used = [
        (each.data["input_tokens"], each.data["output_tokens"], each.data["incomplete"])
        for each in events
        if each.kind == "usage"
    ]
    assert used == ([usage] if usage else [])
    assert fake.calls[-2:] == ["session.close", "agent.close"]
    assert events[-1].kind == "terminal"
    assert list(temporary.iterdir()) == []


async def test_an_output_schema_adds_a_permissive_submit_tool_and_an_invalid_submission_fails_the_tool_in_the_same_turn(
    world: Callable[..., FakeWorld],
) -> None:
    fake = world(submits({"score": 120}, {"score": 90}, text="Graded."))

    run = await AmplifierAgentIntelligence().start(request(output_schema=SCHEMA))
    result = await run.result()

    assert (result.output, result.text, result.error, len(fake.inputs)) == ({"score": 90}, "Graded.", None, 1)
    tools = fake.options[0].tools
    assert tools is not None
    assert tools[:-1] == list(BUILTIN_TOOLS)
    submit = tools[-1]
    assert isinstance(submit, Tool)
    assert (submit.name, submit.input_schema["type"], "properties" in submit.input_schema) == (
        "submit",
        "object",
        False,
    )
    assert '"maximum": 100' in submit.description
    outcomes = [each for each in await collect(run) if each.kind == "tool_result"]
    assert [each.data["success"] for each in outcomes] == [False, True]
    assert "does not match the schema" in outcomes[0].data["error"]


def provider(name: str, credentials: Literal["found", "missing"], variables: list[str]) -> ProviderRecord:
    return ProviderRecord(name, name, True, credentials, variables)


@pytest.mark.parametrize(
    ("model", "credentials", "failure", "code"),
    [
        (MODEL, "found", None, None),
        ("azure-openai/my-deployment", "missing", None, None),
        ("chat-completions/org/model", "found", None, None),
        (MODEL, "missing", None, "amplifier-agent-unavailable"),
        (MODEL, "found", agent_error("selector_rejected"), "amplifier-agent-unavailable"),
        ("gpt-6.1-sol", "found", None, "amplifier-agent-model-invalid"),
    ],
)
async def test_preflight_makes_an_agent_without_tools_and_names_missing_credentials_and_a_bad_model(
    world: Callable[..., FakeWorld],
    model: str,
    credentials: Literal["found", "missing"],
    failure: Exception | None,
    code: str | None,
) -> None:
    fake = world()
    fake.providers = [
        provider("openai", credentials, ["OPENAI_API_KEY"]),
        provider("azure-openai", credentials, []),
        provider("chat-completions", credentials, []),
    ]
    fake.failure = failure

    if code is None:
        AmplifierAgentIntelligence(model).preflight()
        [options] = fake.options
        assert f"{options.provider}/{options.model}" == model
        assert (options.tools, options.smart_tools, fake.calls[-1]) == ([], False, "agent.close")
        return
    with pytest.raises(KeepError) as raised:
        AmplifierAgentIntelligence(model).preflight()
    assert raised.value.code == code
    if credentials == "missing":
        assert ("OPENAI_API_KEY" in raised.value.remedy, fake.calls) == (True, [])
    if failure is not None:
        assert "selector_rejected: The provider refused. Check the key." in raised.value.message
