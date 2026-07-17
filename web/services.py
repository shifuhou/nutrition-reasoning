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
from typing import Iterator

from reasoning import Recommender, get_graph
from reasoning.recommender import EDGE_WEIGHT, META_PATHS
from tools import ToolContext, registry as tool_registry

from .chat import ChatEngine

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
            from reasoning.llm import make_bedrock_hooks
            gate, judge = make_bedrock_hooks()   # gate is None by default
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
            from reasoning.llm import BedrockClaude
            _chat_engine = ChatEngine(BedrockClaude(), _chat_recommend)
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
        "chat_available": bool(chat_engine() and chat_engine().available),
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


def tools_payload() -> dict:
    """Descriptors used to build the per-recipe tools menu."""
    return {"tools": tool_registry.descriptors()}


def _resolve_recipe_node(recipe_id: str | None, recipe_index: int | None) -> dict | None:
    """Resolve a recipe from the authoritative graph, preferring its id."""
    g = get_graph()
    if recipe_id:
        node = g.node(recipe_id)
        if node and node.get("type") == "Recipe":
            return node
    if recipe_index is not None:
        node = g.node(f"recipe_{recipe_index}")
        if node and node.get("type") == "Recipe":
            return node
        for node_id in g.recipe_ids:
            node = g.node(node_id)
            if node and node.get("recipe_index") == recipe_index:
                return node
    return None


def tool_run_payload(name: str, *, recipe_id: str | None = None,
                     recipe_index: int | None = None,
                     patient_summary: str = "", params: dict | None = None) -> dict:
    """Run a registered tool against a server-resolved recipe."""
    if not name:
        return {"error": "missing 'tool'"}
    if tool_registry.get(name) is None:
        return {"error": f"unknown tool: {name}"}
    node = _resolve_recipe_node(recipe_id, recipe_index)
    if node is None:
        return {"error": "recipe not found"}
    context = ToolContext(
        recipe_id=node["id"],
        recipe_name=node.get("label_es") or node.get("label") or node["id"],
        recipe_index=node.get("recipe_index"),
        main_ingredients=node.get("main_ingredients") or [],
        seasonings=node.get("seasonings") or [],
        tipo_es=node.get("tipo_es", ""),
        patient_summary=patient_summary,
        params=params or {},
    )
    return tool_registry.run(name, context).to_jsonable()


def recommend_payload(profile: dict, intent_symptoms: list, use_llm: bool) -> dict:
    """Run the recommender and return the JSON-able result (+ llm_active flag)."""
    rec = (llm_recommender() if use_llm else None) or deterministic()
    llm_active = use_llm and rec is _llm_rec and _llm_rec is not None
    payload = rec.recommend(profile or {}, intent_symptoms=intent_symptoms or []).to_jsonable()
    payload["llm_active"] = llm_active
    return payload


def chat_stream(messages: list, profile: dict, use_llm: bool) -> Iterator[str]:
    """Yield the chat turn as NDJSON lines (one JSON event per line)."""
    engine = chat_engine()
    if engine is None or not engine.available:
        yield json.dumps({"type": "error", "text": "Chat needs Bedrock credentials (.env)."}) + "\n"
        yield json.dumps({"type": "done"}) + "\n"
        return
    for ev in engine.respond(messages or [], profile or {}, use_llm_judge=use_llm):
        yield json.dumps(ev, ensure_ascii=False) + "\n"


def warm_up() -> None:
    """Build the graph + deterministic recommender once at startup."""
    deterministic().recommend(
        {"basic_info": {}, "medical_info": {}, "dietary_info": {}}, intent_symptoms=[])
