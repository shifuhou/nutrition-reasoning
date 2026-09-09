"""Scripted tool-calling provider + demo scenarios for the harness demo.

``ScriptedToolProvider`` satisfies the ``reasoning.llm.LLMProvider`` contract
(``complete`` and ``complete_with_tools``) with canned replies, so the full
chat path -- ``ChatEngine.respond()`` -> ``_agent_loop`` -> real tools over
the real knowledge graph -- runs with no model credentials at all. Only the
model is fake; every tool call executes for real.

Each ``Scenario`` is a short script of what "the model" decides on each
``complete_with_tools`` call. The provider sleeps ``latency_s`` before
answering so the demo UI's Decision stage stays visibly lit, the way it does
while a real model composes a tool call.

Used by ``web/services.py`` when a chat request carries a ``scenario`` field,
and by ``tests/``.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from reasoning.llm import ToolCall, ToolTurn


@dataclass
class Step:
    """One scripted model decision: a tool call (``tool`` set) or plain text."""
    tool: str | None = None
    args: dict = field(default_factory=dict)
    text: str | None = None


def call(tool: str, **args) -> Step:
    return Step(tool=tool, args=args)


def say(text: str) -> Step:
    return Step(text=text)


@dataclass
class Scenario:
    name: str
    title: str
    user_message: str
    # What the intake step returns (profile update + intent).
    read_json: dict
    # Ordered decisions for complete_with_tools(); exhausted -> plain text.
    steps: list[Step] = field(default_factory=list)
    final_reply: str = "Aquí tienes algunas opciones."
    # Set when a step's args must be resolved from the running history
    # (e.g. a recipe_id that only exists once the real search has run).
    resolvers: dict[int, Callable[[list[ToolTurn]], dict]] = field(default_factory=dict)


def _first_recipe_id(history: list[ToolTurn]) -> dict:
    """Pull the first ``recipe_id: …`` out of the latest tool_result text --
    the same text the real model reads, so this is exactly what it would do."""
    for turn in reversed(history):
        if turn.role == "tool_result" and turn.tool_result:
            m = re.search(r"recipe_id: (\S+?)[,)]", turn.tool_result)
            if m:
                return {"recipe_id": m.group(1)}
    return {}


_READ_RECOMMEND = {
    "profile": {},
    "intent": "recommend",
    "intent_symptoms": ["náuseas"],
    "missing": [],
}

SCENARIOS: dict[str, Scenario] = {
    "general": Scenario(
        name="general",
        title="General question: routed straight to a reply, no tools",
        user_message="Hola, ¿qué es la mucositis?",
        read_json={"profile": {}, "intent": "general", "intent_symptoms": [], "missing": []},
        steps=[],
        final_reply=("La mucositis es la inflamación de la mucosa de la boca y el tubo digestivo, "
                     "un efecto secundario frecuente de la quimioterapia. Cuando quieras, dime qué "
                     "síntomas tiene ahora y busco recetas adecuadas."),
    ),
    "happy": Scenario(
        name="happy",
        title="Happy path: one search, then answer",
        user_message="Mi hija de 6 años con leucemia tiene náuseas, ¿qué puede comer?",
        read_json=_READ_RECOMMEND,
        steps=[call("search_and_score", intent_symptoms=["náuseas"]),
               say("Tengo suficiente para responder.")],
    ),
    "followup": Scenario(
        name="followup",
        title="Follow-up in one turn: search, then explain one recipe",
        user_message="¿Qué puede comer para las náuseas y por qué?",
        read_json=_READ_RECOMMEND,
        steps=[call("search_and_score", intent_symptoms=["náuseas"]),
               call("get_reasoning_path"),  # recipe_id resolved from history
               say("Listo.")],
        resolvers={1: _first_recipe_id},
    ),
    "followup2": Scenario(
        name="followup2",
        title="Cross-turn follow-up: explain a recipe from the previous turn",
        user_message="¿Por qué me recomendaste el atole de arroz?",
        read_json={"profile": {}, "intent": "recommend", "intent_symptoms": [], "missing": []},
        # No search this turn: the model only knows the name the caregiver
        # used, and the previous turn's result arrives via last_search_result.
        steps=[call("get_reasoning_path", recipe_id="atole"),
               say("Listo.")],
    ),
    "price": Scenario(
        name="price",
        title="Price lookup without a search",
        user_message="¿Cuánto cuesta el atole de arroz?",
        read_json={"profile": {}, "intent": "recommend", "intent_symptoms": [], "missing": []},
        steps=[call("check_price", recipe="atole"),
               say("Listo.")],
        final_reply="El atole de arroz cuesta aproximadamente lo indicado arriba.",
    ),
    "repeat": Scenario(
        name="repeat",
        title="Stopping policy: identical call repeated",
        user_message="¿Qué puede comer para las náuseas?",
        read_json=_READ_RECOMMEND,
        steps=[call("search_and_score", intent_symptoms=["náuseas"]),
               call("search_and_score", intent_symptoms=["náuseas"]),
               say("Listo.")],
    ),
    "budget": Scenario(
        name="budget",
        title="Stopping policy: tool-call budget exhausted",
        user_message="¿Qué puede comer para las náuseas, la diarrea y el estreñimiento?",
        read_json={"profile": {}, "intent": "recommend",
                   "intent_symptoms": ["náuseas", "diarrea", "estreñimiento"], "missing": []},
        # Each symptom must return a different top-5 from the previous ones,
        # or the loop's no_progress guard fires before the budget does. These
        # three do, for the default profiles, under every hash seed tried;
        # "mucositis" does not (it ties with the profile's own "náuseas").
        steps=[call("search_and_score", intent_symptoms=["náuseas"]),
               call("search_and_score", intent_symptoms=["diarrea"]),
               call("search_and_score", intent_symptoms=["estreñimiento"]),
               call("search_and_score", intent_symptoms=["vómito"])],
    ),
    "bad_args": Scenario(
        name="bad_args",
        title="Invalid tool arguments, then recovery",
        user_message="¿Qué puede comer para las náuseas?",
        read_json=_READ_RECOMMEND,
        steps=[call("get_reasoning_path"),  # missing required recipe_id
               call("search_and_score", intent_symptoms=["náuseas"]),
               say("Listo.")],
    ),
}


class ScriptedToolProvider:
    """A fake ``LLMProvider`` that replays one ``Scenario``.

    ``complete()`` serves the plain-text steps of a turn in the order the
    engine makes them: the first call is the intake step and gets the
    scenario's ``read_json``; every later one is reply composition and gets
    ``final_reply``. A provider instance is therefore one turn -- build a new
    one per request. ``complete_with_tools()`` pops the next scripted step;
    once the script is exhausted it answers with plain text, which the loop
    treats as "done".
    """

    def __init__(self, scenario: Scenario, latency_s: float = 1.5):
        self.scenario = scenario
        self.latency_s = latency_s
        self._cursor = 0
        self._calls = 0
        self._completes = 0

    def complete(self, prompt: str, **kwargs) -> str:
        self._pause()
        self._completes += 1
        if self._completes == 1:
            return json.dumps(self.scenario.read_json, ensure_ascii=False)
        return self.scenario.final_reply

    def complete_with_tools(self, system: str, history: list[ToolTurn], tools: list[dict],
                            **kwargs) -> ToolTurn:
        self._pause()
        i = self._cursor
        self._cursor += 1
        if i >= len(self.scenario.steps):
            return ToolTurn(role="assistant", text="Listo.")
        step = self.scenario.steps[i]
        if step.tool is None:
            return ToolTurn(role="assistant", text=step.text or "Listo.")
        args = dict(step.args)
        resolver = self.scenario.resolvers.get(i)
        if resolver is not None:
            args.update(resolver(history))
        self._calls += 1
        return ToolTurn(role="assistant",
                        tool_call=ToolCall(id=f"scripted_{self._calls}", name=step.tool, input=args))

    def _pause(self) -> None:
        if self.latency_s > 0:
            time.sleep(self.latency_s)
