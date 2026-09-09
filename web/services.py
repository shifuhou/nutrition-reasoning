"""Backend services for the web layer — all the logic behind the API.

The FastAPI app in ``server.py`` stays thin: it only maps routes to the
functions here. This keeps a clean front/back boundary — the browser talks to a
small JSON/NDJSON API, and none of the engine logic leaks into the transport.

Everything is built lazily and cached:
    * a deterministic recommender (always available),
    * an LLM-judge recommender (Bedrock Claude, optional),
    * a chat engine (Bedrock Claude, optional).
The clinical graph is shared across all of them via ``get_graph()``.
"""

from __future__ import annotations

import json
import time
from typing import Iterator

from reasoning import Recommender, get_graph
from reasoning.recommender import EDGE_WEIGHT, META_PATHS

from .chat import ChatEngine
from .scripted import SCENARIOS, ScriptedToolProvider

# --------------------------------------------------------------------------
# Recommenders (deterministic always; LLM lazily, shares the cached graph)
# --------------------------------------------------------------------------
_det_rec: Recommender | None = None
_llm_rec: Recommender | None = None
_llm_tried = False


def deterministic() -> Recommender:
    global _det_rec
    if _det_rec is None:
        _det_rec = Recommender()
    return _det_rec


def llm_recommender() -> Recommender | None:
    """A recommender wired to the Bedrock Claude final-step judge, or None."""
    global _llm_rec, _llm_tried
    if not _llm_tried:
        _llm_tried = True
        try:
            from reasoning.llm import make_llm_hooks
            gate, judge = make_llm_hooks()   # gate is None by default
            if judge:
                _llm_rec = Recommender(llm_gate=gate, llm_select=judge)
        except Exception as e:  # pragma: no cover - defensive
            print(f"[web] LLM hooks unavailable: {e}")
    return _llm_rec


# --------------------------------------------------------------------------
# Chat engine (lazy; reuses the recommenders above)
# --------------------------------------------------------------------------
_chat_engine: ChatEngine | None = None
_chat_tried = False


def _chat_recommend(profile: dict, intent_symptoms: list, use_llm: bool):
    rec = (llm_recommender() if use_llm else None) or deterministic()
    return rec.recommend(profile, intent_symptoms=intent_symptoms or [])


def chat_engine() -> ChatEngine | None:
    global _chat_engine, _chat_tried
    if not _chat_tried:
        _chat_tried = True
        try:
            from reasoning.llm import get_llm_provider
            _chat_engine = ChatEngine(get_llm_provider(), _chat_recommend)
        except Exception as e:  # pragma: no cover - defensive
            print(f"[web] chat unavailable: {e}")
    return _chat_engine


# --------------------------------------------------------------------------
# API payloads
# --------------------------------------------------------------------------
def schema_payload() -> dict:
    """Meta-paths, edge weights, node inventory, and feature availability."""
    g = get_graph()
    type_counts: dict[str, int] = {}
    for n in g.nodes.values():
        t = n.get("type", "?")
        type_counts[t] = type_counts.get(t, 0) + 1
    meta_paths = [[{"relation": rel, "type": typ} for rel, typ in mp] for mp in META_PATHS]
    return {
        "node_type_counts": type_counts,
        "edge_weights": EDGE_WEIGHT,
        "meta_paths": meta_paths,
        "llm_available": llm_recommender() is not None,
        # Stopping-policy limits of the chat agent loop, for the demo's
        # "step n/N · tool calls m/M" counter.
        "agent_loop_limits": {"max_iterations": ChatEngine._MAX_AGENT_ITERATIONS,
                              "max_tool_calls": ChatEngine._MAX_TOOL_CALLS,
                              "max_seconds": ChatEngine._MAX_AGENT_SECONDS},
        "chat_available": bool(chat_engine() and chat_engine().available),
        # Credential-free replays of the agent loop for the /demo page.
        "demo_scenarios": [
            {"name": sc.name, "title": sc.title, "user_message": sc.user_message}
            for sc in SCENARIOS.values()
        ],
    }


def kg_payload(include_recipes: bool) -> dict:
    """The clinical graph as {nodes, edges}, with isolated nodes dropped.

    Most isolated nodes are auto-created ingredient FoodCategory nodes whose
    only link is a recipe ``contains`` edge, which is hidden unless
    ``include_recipes`` is on.
    """
    g = get_graph()
    nodes, keep_ids = [], set()
    for nid, n in g.nodes.items():
        t = n.get("type", "?")
        if t == "Recipe" and not include_recipes:
            continue
        keep_ids.add(nid)
        nodes.append({"id": nid, "type": t,
                      "label": n.get("label_es") or n.get("label") or nid})

    edges, seen, connected = [], set(), set()
    for src, outs in g._out.items():
        if src not in keep_ids:
            continue
        for e in outs:
            if e.target not in keep_ids:
                continue
            if not include_recipes and e.relation == "contains":
                continue
            key = (e.source, e.target, e.relation)
            if key in seen:
                continue
            seen.add(key)
            connected.add(e.source)
            connected.add(e.target)
            edges.append({"source": e.source, "target": e.target,
                          "relation": e.relation, "weight": EDGE_WEIGHT.get(e.relation, 0)})

    nodes = [n for n in nodes if n["id"] in connected]
    return {"nodes": nodes, "edges": edges}


def recommend_payload(profile: dict, intent_symptoms: list, use_llm: bool) -> dict:
    """Run the recommender and return the JSON-able result (+ llm_active flag)."""
    rec = (llm_recommender() if use_llm else None) or deterministic()
    llm_active = use_llm and rec is _llm_rec and _llm_rec is not None
    payload = rec.recommend(profile or {}, intent_symptoms=intent_symptoms or []).to_jsonable()
    payload["llm_active"] = llm_active
    return payload


def chat_stream(messages: list, profile: dict, use_llm: bool,
                scenario: str | None = None,
                last_search_result: dict | None = None) -> Iterator[str]:
    """Yield the chat turn as NDJSON lines (one JSON event per line).

    ``scenario`` (optional) names a credential-free replay from
    ``web/scripted.py``: the model is scripted, every tool still runs for
    real. ``last_search_result`` is the previous turn's search payload echoed
    back by the client (cross-turn tool memory, see ChatEngine.respond).
    """
    if scenario:
        sc = SCENARIOS.get(scenario)
        if sc is None:
            yield json.dumps({"type": "error", "text": f"unknown demo scenario {scenario!r}"}) + "\n"
            yield json.dumps({"type": "done"}) + "\n"
            return
        # Per request, never cached: the scripted provider carries a cursor.
        # The LLM judge is a real-model hook, so it is off in a scripted run.
        engine = ChatEngine(ScriptedToolProvider(sc), _chat_recommend)
        use_llm = False
    else:
        engine = chat_engine()
        if engine is None or not engine.available:
            yield json.dumps({"type": "error", "text": "Chat needs Bedrock credentials (.env)."}) + "\n"
            yield json.dumps({"type": "done"}) + "\n"
            return
    for ev in engine.respond(messages or [], profile or {}, use_llm_judge=use_llm,
                             last_search_result=last_search_result):
        yield json.dumps(ev, ensure_ascii=False) + "\n"


def tools_payload() -> list[dict]:
    """The chat agent's tool registry in three shapes: the harness's neutral
    dict (web/tool.py) and the two native wire formats it is converted into
    (Anthropic tool_use, OpenAI-style function calling) -- for the demo's
    "tool schema design" view. Uses the same converters the providers use."""
    from reasoning.llm import _neutral_tool_to_anthropic, _neutral_tool_to_openai

    engine = chat_engine()
    if engine is None:
        # No credentials: the registry is identical regardless of provider.
        engine = ChatEngine(ScriptedToolProvider(SCENARIOS["happy"]), _chat_recommend)
    out = []
    for tool in engine.tools.values():
        neutral = tool.metadata.to_neutral_dict()
        out.append({
            "neutral": neutral,
            "anthropic": _neutral_tool_to_anthropic(neutral),
            "openai": _neutral_tool_to_openai(neutral),
        })
    return out


def retry_demo_stream(scenario: str) -> Iterator[str]:
    """Credential-free demo of reasoning.llm.complete_structured()'s retry
    behavior (the structured-output retry gap), using a scripted fake model
    instead of a real provider — so it's visible in the browser with no
    AWS/DeepSeek credentials at all. Not part of the real chat path; the real
    path's retries are the "debug" events emitted by ChatEngine.respond().

    scenario:
        "recover" — the scripted model returns malformed JSON once, then a
                    valid reply; complete_structured should recover on the
                    2nd attempt.
        "exhaust" — the scripted model never returns anything valid;
                    complete_structured should give up after 3 attempts
                    (bounded, no infinite loop) rather than crash.
    """
    from reasoning.llm import StructuredOutputError, complete_structured

    scripted_replies = (
        ["not json, sorry"] * 3 if scenario == "exhaust"
        else ["not json, sorry", '{"intent": "recommend"}']
    )

    class _ScriptedProvider:
        """A fake LLMProvider standing in for a real, occasionally-flaky model."""
        def __init__(self, replies: list[str]):
            self.replies = list(replies)

        def complete(self, prompt: str, **kwargs) -> str:
            return self.replies.pop(0) if self.replies else "still not json"

    def _validate(parsed: dict) -> dict:
        if parsed.get("intent") not in ("recommend", "general"):
            raise ValueError('"intent" must be "recommend" or "general"')
        return parsed

    events: list[dict] = []

    def on_attempt(attempt: int, error: str | None) -> None:
        events.append({"type": "debug", "stage": "read", "attempt": attempt,
                       "ok": error is None, "error": error})

    def emit(event: dict) -> str:
        return json.dumps(event, ensure_ascii=False) + "\n"

    yield emit({"type": "status", "text": f"Simulating a '{scenario}' model reply…"})

    try:
        result = complete_structured(
            _ScriptedProvider(scripted_replies),
            build_prompt=lambda attempt, prior_error: "<scripted demo prompt>",
            validate=_validate,
            max_attempts=3,
            on_attempt=on_attempt,
        )
        outcome = f"✅ Recovered: {result}"
    except StructuredOutputError as e:
        outcome = (f"⚠️ Gave up safely after 3 attempts: {e} — in real chat this "
                   'falls back to intent="general" instead of crashing the turn.')

    # This is the SAME complete_structured() the real /api/chat path uses —
    # only the "model" is scripted. Events are already fully computed above;
    # the pacing below is purely so each attempt is visibly distinct in the
    # UI instead of arriving as one instant burst.
    for ev in events:
        time.sleep(0.6)
        yield emit(ev)
    yield emit({"type": "message", "text": outcome})
    yield emit({"type": "done"})


def warm_up() -> None:
    """Build the graph + deterministic recommender once at startup."""
    deterministic().recommend(
        {"basic_info": {}, "medical_info": {}, "dietary_info": {}}, intent_symptoms=[])
