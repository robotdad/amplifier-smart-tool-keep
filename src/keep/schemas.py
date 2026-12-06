from typing import Literal, NamedTuple

from pydantic import BaseModel, Field

ReasoningEffort = Literal["low", "medium", "high", "xhigh", "max"]
AgentProvider = Literal["amplifier-agent"]
# Also the order an agent provider is picked in when none is named.
AGENT_PROVIDERS: tuple[AgentProvider, ...] = ("amplifier-agent",)

DEFAULT_INTELLIGENCE_MODELS: dict[AgentProvider, str] = {
    "amplifier-agent": "openai/gpt-6.2-sol",
}
DEFAULT_INTELLIGENCE_REASONING_EFFORT: ReasoningEffort = "high"


class IntelligenceModel(BaseModel):
    """One model the model-backed capabilities run on, and the reasoning efforts it takes."""

    agent_provider: AgentProvider
    id: str = Field(description="The agent provider's own model ID")
    label: str
    reasoning_efforts: list[ReasoningEffort]
    vision: bool = Field(description="Whether the model can be shown images")


# The models the model-backed capabilities support and recommend, not a mirror of what an agent provider offers.
INTELLIGENCE_MODELS: tuple[IntelligenceModel, ...] = (
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6.2-sol",
        label="GPT-6.2 Sol",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6.2-astra",
        label="GPT-6.2 Astra",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6.1-sol",
        label="GPT-6.1 Sol",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="openai/gpt-6-astra",
        label="GPT-6 Astra",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="anthropic/claude-sonnet-5-5",
        label="Claude Sonnet 5.5",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
    IntelligenceModel(
        agent_provider="amplifier-agent",
        id="anthropic/claude-opus-5-5",
        label="Claude Opus 5.5",
        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
        vision=True,
    ),
)


class IntelligenceChoice(BaseModel):
    """What runs a model-backed capability: the agent provider, the model, and the reasoning effort."""

    agent_provider: AgentProvider
    model: str
    reasoning_effort: ReasoningEffort


class IntelligenceModels(BaseModel):
    """The models to pick from for the model-backed capabilities."""

    models: list[IntelligenceModel] = Field(description="Those of the agent providers that are installed")
    default: IntelligenceChoice = Field(
        description="What a model-backed capability runs with when given no agent provider, model, or reasoning effort"
    )


SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"
SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"


class KeepError(Exception):
    """Raised for any failure the library can name and explain how to fix.

    `code` is stable and kebab-case, for a caller to branch on; `message` says what went wrong and `remedy` how to
    fix it.
    """

    def __init__(self, code: str, message: str, remedy: str) -> None:
        super().__init__(code, message, remedy)
        self.code = code
        self.message = message
        self.remedy = remedy

    def __str__(self) -> str:
        return f"{self.message} {self.remedy}"


# region: Manifest


class ManifestRequirement(BaseModel):
    """One environment prerequisite; `install` references documentation, never a command."""

    name: str
    purpose: str
    install: str
    optional: bool = False


class Manifest(BaseModel):
    """The structured form of SMART_TOOL.md."""

    smart_tool_format: int
    name: str = Field(pattern=SLUG_PATTERN)
    version: str = Field(pattern=SEMVER_PATTERN)
    description: str
    use_cases: list[str]
    platforms: list[str]
    requires: list[ManifestRequirement] = Field(default_factory=list)
    body: str = Field(description="The Markdown below the frontmatter: the skill `--help` renders")


# endregion

# region: Skill


class Capability(NamedTuple):
    """One capability of the tool: its line in the skill's capability list and its own skill."""

    name: str
    summary: str
    model_backed: bool
    skill: str  # the capability's skill body, a Markdown file relative to the skill directory
    resources: tuple[str, ...] = ()  # the files and folders that skill refers to, relative to the skill directory


# endregion
