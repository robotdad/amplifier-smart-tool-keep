"""The models to pick from, with the installed SDKs faked, so it runs on a bare install."""

from importlib.machinery import ModuleSpec
import json

import pytest
from typer.testing import CliRunner

from keep import lib
from keep.capabilities.intelligence_models.intelligence_models import reasoning_effort_for
from keep.cli import app
from keep.intelligence import interface
from keep.schemas import (
    AGENT_PROVIDERS,
    DEFAULT_INTELLIGENCE_MODELS,
    DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    INTELLIGENCE_MODELS,
    AgentProvider,
)

runner = CliRunner()


def only_installed(monkeypatch: pytest.MonkeyPatch, *agent_providers: AgentProvider) -> None:
    modules = {interface.SDK_MODULES[agent_provider] for agent_provider in agent_providers}

    def find_spec(name: str) -> ModuleSpec | None:
        return ModuleSpec(name, None) if name in modules else None

    monkeypatch.setattr(interface, "find_spec", find_spec)


def test_an_unnamed_reasoning_effort_follows_the_model() -> None:
    listed = DEFAULT_INTELLIGENCE_MODELS[AGENT_PROVIDERS[0]]

    assert reasoning_effort_for(listed, "low") == "low"
    assert reasoning_effort_for(listed, None) == DEFAULT_INTELLIGENCE_REASONING_EFFORT
    assert reasoning_effort_for("some-model", None) == DEFAULT_INTELLIGENCE_REASONING_EFFORT


@pytest.mark.parametrize(
    "installed", [[], *([agent_provider] for agent_provider in AGENT_PROVIDERS), list(AGENT_PROVIDERS)]
)
def test_only_the_installed_agent_providers_models_are_listed_and_the_first_one_s_default_is_the_default(
    monkeypatch: pytest.MonkeyPatch, installed: list[AgentProvider]
) -> None:
    only_installed(monkeypatch, *installed)

    models = lib.list_intelligence_models()

    assert models.models == [model for model in INTELLIGENCE_MODELS if model.agent_provider in installed]
    first = installed[0] if installed else AGENT_PROVIDERS[0]
    assert models.default.model_dump() == {
        "agent_provider": first,
        "model": DEFAULT_INTELLIGENCE_MODELS[first],
        "reasoning_effort": DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    }
    if installed:
        assert models.default.model in [model.id for model in models.models]


def test_the_command_prints_the_list_as_json_and_its_help_is_its_skill() -> None:
    listed = runner.invoke(app, ["list-intelligence-models"])
    helped = runner.invoke(app, ["list-intelligence-models", "--help"])

    assert (listed.exit_code, helped.exit_code) == (0, 0)
    assert json.loads(listed.stdout) == lib.list_intelligence_models().model_dump(mode="json")
    assert helped.stdout.startswith('<skill_content name="keep list-intelligence-models">')
    assert "`list-intelligence-models` lists the models the model-backed capabilities run on" in helped.stdout
