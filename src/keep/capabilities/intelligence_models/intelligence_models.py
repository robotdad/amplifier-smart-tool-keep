"""The models the model-backed capabilities run on, and the reasoning efforts each takes."""

from keep.intelligence.interface import installed
from keep.schemas import (
    AGENT_PROVIDERS,
    DEFAULT_INTELLIGENCE_MODELS,
    DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    INTELLIGENCE_MODELS,
    IntelligenceChoice,
    IntelligenceModels,
    ReasoningEffort,
)


def list_intelligence_models() -> IntelligenceModels:
    """The models of the installed agent providers, each with its reasoning efforts, and what runs when given none."""
    # The one `resolve_agent_provider` picks when given none, or the first in order when none is installed.
    agent_provider = next((candidate for candidate in AGENT_PROVIDERS if installed(candidate)), AGENT_PROVIDERS[0])
    return IntelligenceModels(
        models=[model for model in INTELLIGENCE_MODELS if installed(model.agent_provider)],
        default=IntelligenceChoice(
            agent_provider=agent_provider,
            model=DEFAULT_INTELLIGENCE_MODELS[agent_provider],
            reasoning_effort=DEFAULT_INTELLIGENCE_REASONING_EFFORT,
        ),
    )


def reasoning_effort_for(
    model: str,
    reasoning_effort: ReasoningEffort | None,
    default: ReasoningEffort = DEFAULT_INTELLIGENCE_REASONING_EFFORT,
) -> ReasoningEffort | None:
    """The effort to send: the one named, else `default`, or none for a listed model that takes none."""
    if reasoning_effort is not None:
        return reasoning_effort
    listed = next((candidate for candidate in INTELLIGENCE_MODELS if candidate.id == model), None)
    if listed is not None and not listed.reasoning_efforts:
        return None
    return default
