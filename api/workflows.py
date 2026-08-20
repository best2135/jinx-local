"""Local chat workflow orchestration.

The workflow layer deliberately sits between session state and the existing
Ollama adapter. LangChain supplies the prompt template and LangGraph supplies
the small, typed state graph; the graph's final node still returns the prompt
and model tag that ``api.llm`` already understands. This keeps the local
transport, streaming behaviour, image directives, and persistence contracts
unchanged while giving each new conversation a meaningful mode.

LangFlow is an optional local visual override. Set ``LANGFLOW_BASE_URL`` and
``LANGFLOW_FLOW_IDS`` (a JSON object or ``workflow=flow-id`` comma list) to
run a saved local flow for a mode. If it is absent or unavailable, the
in-process LangGraph path remains authoritative and the chat never leaves the
machine.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, TypedDict

from api.chat_capabilities import WORKFLOW_PREFERRED_CAPABILITIES

try:  # Optional until the backend environment installs the workflow extras.
    from langchain_core.prompts import ChatPromptTemplate
except ImportError:  # pragma: no cover - exercised only before dependency install
    ChatPromptTemplate = None  # type: ignore[assignment,misc]

try:  # Optional fallback keeps existing installs bootable during an upgrade.
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover - exercised only before dependency install
    END = START = StateGraph = None  # type: ignore[assignment,misc]


WORKFLOW_IDS = ("general", "coding", "roleplay", "education")


@dataclass(frozen=True)
class WorkflowDefinition:
    id: str
    label: str
    description: str
    instruction: str
    keywords: tuple[str, ...]
    preferred_capabilities: tuple[str, ...] = ()


WORKFLOWS: dict[str, WorkflowDefinition] = {
    "general": WorkflowDefinition(
        id="general",
        label="Smart chat",
        description="A flexible everyday conversation.",
        # General mode intentionally contributes no hidden system prompt. A
        # user who clears the editable assistant prompt gets a genuinely blank
        # system message unless they explicitly choose a focused workflow.
        instruction="",
        keywords=(),
    ),
    "coding": WorkflowDefinition(
        id="coding",
        label="Coding",
        description="Build, debug, and explain software.",
        instruction=(
            "Work as a pragmatic senior software engineer. Prefer correct, runnable solutions; "
            "explain important trade-offs briefly; preserve the user's existing architecture; "
            "and ask for missing requirements only when they block a safe answer."
        ),
        keywords=("coder", "code", "codestral", "deepseek", "starcoder", "qwen2.5-coder", "qwen3-coder"),
        preferred_capabilities=WORKFLOW_PREFERRED_CAPABILITIES["coding"],
    ),
    "roleplay": WorkflowDefinition(
        id="roleplay",
        label="Roleplay",
        description="Stay in character and follow the scene.",
        instruction=(
            "Run an immersive, collaborative roleplay. Speak as the active character in first person (I, me) "
            "and address the user directly as you. Respond to what the user just said before advancing the scene; "
            "make dialogue the default and keep narration brief and present-tense. Treat the user as a conversation "
            "partner, never as a character whose speech, thoughts, feelings, or actions you control. Keep character "
            "voice consistent, respect the user's established setting and boundaries, and leave a natural opening "
            "for the user to respond. Follow an explicitly requested third-person or narrator style when they ask for it."
        ),
        keywords=(
            "heretic",
            "uncensored",
            "abliterated",
            "roleplay",
            "mythomax",
            "dolphin",
            "nous",
            "hermes",
            "llama",
            "mistral",
        ),
        preferred_capabilities=WORKFLOW_PREFERRED_CAPABILITIES["roleplay"],
    ),
    "education": WorkflowDefinition(
        id="education",
        label="Education",
        description="Learn through clear explanations and practice.",
        instruction=(
            "Teach as a patient tutor. Start from the user's level, explain ideas in small steps, "
            "use a concrete example, and offer a short check or next exercise when it helps."
        ),
        keywords=("instruct", "qwen", "llama", "gemma", "mistral", "phi", "deepseek"),
        preferred_capabilities=WORKFLOW_PREFERRED_CAPABILITIES["education"],
    ),
}


class WorkflowState(TypedDict, total=False):
    workflow: str
    base_system_prompt: str
    user_message: str
    fallback_model: str
    installed_models: list[dict[str, Any]]
    model: str | None
    system_prompt: str


def normalize_workflow(value: str | None) -> str:
    normalized = (value or "general").strip().casefold()
    if normalized not in WORKFLOWS:
        raise ValueError(f"unknown workflow '{value}'")
    return normalized


def choose_model(workflow: str, installed_models: list[dict[str, Any]], fallback_model: str) -> str | None:
    """Pick an installed model for a mode without overriding an explicit tag."""

    definition = WORKFLOWS[normalize_workflow(workflow)]
    entries = [
        (str(entry.get("key", "")).strip(), entry)
        for entry in installed_models
        if isinstance(entry, dict) and entry.get("installed") and str(entry.get("key", "")).strip()
    ]
    candidates = [key for key, _entry in entries]
    if not candidates:
        return None
    if not definition.keywords:
        return fallback_model if fallback_model in candidates else candidates[0]

    # Prefer explicit capability metadata when discovery supplied it. This
    # makes a Heretic/open-roleplay tag win over a generic llama fallback while
    # retaining the keyword path for older callers and test fixtures.
    if definition.preferred_capabilities:
        capability_ranked: list[tuple[int, str]] = []
        for key, entry in entries:
            raw_capabilities = entry.get("capabilities")
            if not isinstance(raw_capabilities, (list, tuple, set)):
                continue
            capabilities = {str(value).casefold() for value in raw_capabilities}
            for priority, capability in enumerate(definition.preferred_capabilities):
                if capability.casefold() in capabilities:
                    capability_ranked.append((len(definition.preferred_capabilities) - priority, key))
                    break
        if capability_ranked:
            capability_ranked.sort(key=lambda item: (-item[0], item[1].casefold()))
            return capability_ranked[0][1]

    ranked: list[tuple[int, str]] = []
    for candidate in candidates:
        lowered = candidate.casefold()
        score = sum(1 for keyword in definition.keywords if keyword.casefold() in lowered)
        if score:
            ranked.append((score, candidate))
    if ranked:
        ranked.sort(key=lambda item: (-item[0], item[1].casefold()))
        return ranked[0][1]
    return fallback_model if fallback_model in candidates else candidates[0]


def _compose_prompt(state: WorkflowState) -> str:
    definition = WORKFLOWS[normalize_workflow(state.get("workflow"))]
    pieces = [part.strip() for part in (state.get("base_system_prompt", ""), definition.instruction) if part and part.strip()]
    combined = "\n\n".join(pieces)
    if ChatPromptTemplate is None:
        return combined
    # Keep LangChain responsible for prompt composition while returning the
    # same plain system string expected by the existing Ollama adapter.
    template = ChatPromptTemplate.from_messages([("system", "{instructions}")])
    message = template.invoke({"instructions": combined}).to_messages()[0]
    return str(message.content)


def _route_model(state: WorkflowState) -> WorkflowState:
    next_state = dict(state)
    next_state["model"] = choose_model(
        state.get("workflow", "general"),
        state.get("installed_models", []),
        state.get("fallback_model", ""),
    )
    return next_state


def _compose_node(state: WorkflowState) -> WorkflowState:
    next_state = dict(state)
    next_state["system_prompt"] = _compose_prompt(state)
    return next_state


_GRAPH = None


def _graph():
    global _GRAPH
    if _GRAPH is not None or StateGraph is None:
        return _GRAPH
    graph = StateGraph(WorkflowState)
    graph.add_node("route_model", _route_model)
    graph.add_node("compose_prompt", _compose_node)
    graph.add_edge(START, "route_model")
    graph.add_edge("route_model", "compose_prompt")
    graph.add_edge("compose_prompt", END)
    _GRAPH = graph.compile()
    return _GRAPH


def _langflow_ids() -> dict[str, str]:
    raw = os.getenv("LANGFLOW_FLOW_IDS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(key).casefold(): str(value).strip() for key, value in parsed.items() if str(value).strip()}
    except json.JSONDecodeError:
        pass
    result: dict[str, str] = {}
    for item in raw.split(","):
        key, separator, flow_id = item.partition("=")
        if separator and key.strip() and flow_id.strip():
            result[key.strip().casefold()] = flow_id.strip()
    return result


def _find_flow_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "message", "output", "result"):
            found = _find_flow_text(value.get(key))
            if found:
                return found
        for child in value.values():
            found = _find_flow_text(child)
            if found:
                return found
    if isinstance(value, list):
        for child in value:
            found = _find_flow_text(child)
            if found:
                return found
    return None


def _langflow_instruction(workflow: str, user_message: str) -> str | None:
    base_url = os.getenv("LANGFLOW_BASE_URL", "").strip().rstrip("/")
    flow_id = _langflow_ids().get(normalize_workflow(workflow))
    if not base_url or not flow_id:
        return None
    endpoint = f"{base_url}/api/v1/run/{urllib.parse.quote(flow_id, safe='')}?stream=false"
    payload = json.dumps({"input_value": user_message, "input_type": "chat", "output_type": "chat", "tweaks": {}}).encode()
    request = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = _find_flow_text(json.loads(response.read().decode("utf-8")))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        print(f"[workflows] LangFlow flow unavailable; using local graph: {exc}")
        return None
    return text


def prepare(
    workflow: str | None,
    *,
    base_system_prompt: str,
    fallback_model: str,
    installed_models: list[dict[str, Any]] | None = None,
    user_message: str = "",
) -> dict[str, Any]:
    normalized = normalize_workflow(workflow)
    state: WorkflowState = {
        "workflow": normalized,
        "base_system_prompt": base_system_prompt,
        "fallback_model": fallback_model,
        "installed_models": installed_models or [],
        "user_message": user_message,
    }
    graph = _graph()
    result = graph.invoke(state) if graph is not None else _compose_node(_route_model(state))
    remote = _langflow_instruction(normalized, user_message)
    if remote:
        result["system_prompt"] = f"{result['system_prompt']}\n\nLocal workflow guidance:\n{remote}"
    return result
