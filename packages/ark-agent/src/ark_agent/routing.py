"""The `tier` -> model route: deterministic, no classifier in front (ADR 0003).

A chat request may name a tier (`auto` / `fast` / `chat` / `deep`); this
module is the whole routing decision. `auto` is the conversation model with
zero extra latency — nothing classifies the message first. `fast` and `deep`
pick their configured model when there is one and fall back to the
conversation model when there is not, recording that they did, so the
trajectory can always answer "which model actually served this turn?".

`deep_reasoning_effort` travels only when the deep model itself serves: it
describes how hard the deep model should think, and a chat fallback that
carried it would be sending the conversation model a setting it never
agreed to.
"""

from dataclasses import dataclass

from ark_core.config import Config

#: The tier a request may name. `auto` and `chat` are the same route; the
#: protocol keeps both words so a client can say "you pick" explicitly.
TIERS = ("auto", "fast", "chat", "deep")


@dataclass(frozen=True)
class RouteDecision:
    """Where one turn's model calls go, and how the choice came about."""

    requested_tier: str
    tier: str  # the tier that actually serves: always a configured one
    model: str | None
    api_base: str | None
    fallback: bool  # the requested tier had no model; chat served instead
    reasoning_effort: str | None


def resolve_tier(requested_tier: str, config: Config) -> RouteDecision:
    """The model for `requested_tier`, chosen without asking any model first.

    A tier configured without its own `*_api_base` is served from the chat
    model's endpoint: same provider, different model name — and it is the only
    endpoint this vault is known to reach.
    """
    if requested_tier == "auto" or requested_tier == "chat":
        return RouteDecision(
            requested_tier=requested_tier,
            tier="chat",
            model=config.chat_model,
            api_base=config.chat_api_base,
            fallback=False,
            reasoning_effort=None,
        )
    if requested_tier == "fast":
        if config.fast_model:
            return RouteDecision(
                requested_tier=requested_tier,
                tier="fast",
                model=config.fast_model,
                api_base=config.fast_api_base or config.chat_api_base,
                fallback=False,
                reasoning_effort=None,
            )
    elif requested_tier == "deep":
        if config.deep_model:
            return RouteDecision(
                requested_tier=requested_tier,
                tier="deep",
                model=config.deep_model,
                api_base=config.deep_api_base or config.chat_api_base,
                fallback=False,
                reasoning_effort=config.deep_reasoning_effort,
            )
    else:
        raise ValueError(f"unknown tier {requested_tier!r}; expected one of {', '.join(TIERS)}")
    # A named tier with no model behind it: the conversation model serves, and the
    # trajectory records the substitution rather than failing the turn.
    return RouteDecision(
        requested_tier=requested_tier,
        tier="chat",
        model=config.chat_model,
        api_base=config.chat_api_base,
        fallback=True,
        reasoning_effort=None,
    )
