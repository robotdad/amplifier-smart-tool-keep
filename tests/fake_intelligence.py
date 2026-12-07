"""Hermetic Intelligence doubles, including pixel-reading scripts."""

from collections.abc import AsyncIterator, Callable
from typing import Any

from keep.intelligence.schemas import AgentEvent, AgentRequest, AgentResult, Steering


class FakeRun:
    session_id: str | None = "fixture"

    def __init__(self, output: dict[str, Any] | str) -> None:
        self.output = output
        self.cancelled = False

    async def events(self) -> AsyncIterator[AgentEvent]:
        yield AgentEvent(kind="terminal")

    async def steer(self, message: str) -> None:
        pass

    async def cancel(self) -> None:
        self.cancelled = True

    async def result(self) -> AgentResult:
        return AgentResult(output=self.output) if isinstance(self.output, dict) else AgentResult(text=self.output)


class FakeIntelligence:
    implementation = "fixture-only"
    steering: Steering = "restart"
    vision = True

    def __init__(self, *outputs: dict[str, Any] | str | Callable[[AgentRequest], dict[str, Any]]) -> None:
        self.outputs = list(outputs)
        self.requests: list[AgentRequest] = []
        self.runs: list[FakeRun] = []
        self.preflights = 0

    def preflight(self) -> None:
        self.preflights += 1

    async def start(self, request: AgentRequest) -> FakeRun:
        self.requests.append(request)
        assert request.read_only
        assert request.output_retries == 0
        assert request.output_schema
        assert request.output_schema["additionalProperties"] is False
        output = self.outputs.pop(0)
        run = FakeRun(output if isinstance(output, (dict, str)) else output(request))
        self.runs.append(run)
        return run
