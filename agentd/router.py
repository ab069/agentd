"""Smart task-to-subagent routing."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import AgentSpec, DaemonConfig


@dataclass(frozen=True)
class RouteDecision:
    agent_name: str
    reason: str
    score: int


def route_task(
    config: DaemonConfig,
    prompt: str,
    explicit_agent: str | None = None,
    disabled_agents: set[str] | None = None,
) -> RouteDecision:
    """Select the best sub-agent for a task prompt.

    Priority:
    1. Explicit agent requested by caller.
    2. Highest-scoring enabled agent whose `routes` patterns match `prompt`.
    3. `config.default_agent` (if enabled).
    4. First enabled agent in config.
    """
    disabled = disabled_agents or set()

    if explicit_agent:
        if explicit_agent not in config.agents:
            raise KeyError(f"Unknown agent '{explicit_agent}'")
        return RouteDecision(
            agent_name=explicit_agent,
            reason="explicit",
            score=100,
        )

    candidates: list[AgentSpec] = [
        spec
        for name, spec in config.agents.items()
        if spec.enabled and name not in disabled
    ]
    if not candidates:
        raise RuntimeError("No enabled sub-agents available to route task")

    lowered = prompt.lower()
    best_agent: AgentSpec | None = None
    best_score = 0
    best_match = ""

    for spec in candidates:
        score = 0
        matched_terms: list[str] = []
        for pattern in spec.routes:
            pat = pattern.strip()
            if not pat:
                continue
            # Support regex patterns wrapped in /.../ as well as plain keywords
            if len(pat) >= 2 and pat.startswith("/") and pat.endswith("/"):
                if re.search(pat[1:-1], prompt, flags=re.IGNORECASE):
                    score += 3
                    matched_terms.append(pat)
            else:
                if re.search(rf"\b{re.escape(pat.lower())}\b", lowered):
                    score += 2
                    matched_terms.append(pat)
                elif pat.lower() in lowered:
                    score += 1
                    matched_terms.append(pat)

        if score > best_score:
            best_score = score
            best_agent = spec
            best_match = ", ".join(matched_terms)

    if best_agent is not None:
        return RouteDecision(
            agent_name=best_agent.name,
            reason=f"matched: {best_match}",
            score=best_score,
        )

    if (
        config.default_agent
        and config.default_agent in config.agents
        and config.default_agent not in disabled
        and config.agents[config.default_agent].enabled
    ):
        return RouteDecision(
            agent_name=config.default_agent,
            reason="default",
            score=0,
        )

    return RouteDecision(
        agent_name=candidates[0].name,
        reason="fallback",
        score=0,
    )
