"""Tiny stdlib web server for the nutrition reasoning demo.

Serves a single-page UI that lets you enter a patient profile, runs the
meta-path recommender, and visualizes the reasoning paths over the clinical
knowledge graph. No third-party runtime dependency (matches the engine).

Run from the repo root:

    python -m web.server            # http://127.0.0.1:8000
    python -m web.server 8080       # custom port

The optional LLM gate/select (Bedrock Claude) is used when available and the
request asks for it; otherwise the deterministic pipeline runs.
"""

from __future__ import annotations

import json
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from reasoning import Recommender, get_graph
from reasoning.recommender import EDGE_WEIGHT, META_PATHS
from .chat import ChatEngine

_HERE = pathlib.Path(__file__).resolve().parent
_INDEX = _HERE / "index.html"

# Node types that make up the clinical reasoning graph (everything except the
# huge Recipe/ingredient layer) — used for the KG explorer overview.
_CLINICAL_TYPES = {
    "CancerGroup", "CancerSubgroup", "Treatment", "Drug", "Symptom",
    "NutrientGoal", "Constraint", "FoodCategory", "Supplement",
    "NutritionalRisk", "AssessmentParam", "FeedingRoute", "ClinicalRationale",
}


# --------------------------------------------------------------------------
# Recommenders (deterministic always; LLM lazily, shares the cached graph)
# --------------------------------------------------------------------------
_det_rec: Recommender | None = None
_llm_rec: Recommender | None = None
_llm_tried = False


def _deterministic() -> Recommender:
    global _det_rec
    if _det_rec is None:
        _det_rec = Recommender()
    return _det_rec


def _llm() -> Recommender | None:
    """Build a recommender wired to Bedrock Claude, or None if unavailable."""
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
# Chat engine (lazy; shares the recommenders above)
# --------------------------------------------------------------------------
_chat_engine: ChatEngine | None = None
_chat_tried = False


def _chat_recommend(profile: dict, intent_symptoms: list, use_llm: bool):
    """The recommend function the chat engine calls (LLM judge optional)."""
    rec = (_llm() if use_llm else None) or _deterministic()
    return rec.recommend(profile, intent_symptoms=intent_symptoms or [])


def _chat() -> ChatEngine | None:
    """Build the chat engine backed by Bedrock Claude, or None if unavailable."""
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
# Payload builders
# --------------------------------------------------------------------------
def _schema_payload() -> dict:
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
        "llm_available": _llm() is not None,
        "chat_available": bool(_chat() and _chat().available),
    }


def _kg_payload(include_recipes: bool) -> dict:
    g = get_graph()
    keep_recipes = include_recipes
    nodes = []
    keep_ids = set()
    for nid, n in g.nodes.items():
        t = n.get("type", "?")
        if t == "Recipe" and not keep_recipes:
            continue
        keep_ids.add(nid)
        nodes.append({
            "id": nid,
            "type": t,
            "label": n.get("label_es") or n.get("label") or nid,
        })
    edges = []
    seen = set()
    connected: set[str] = set()
    for src, outs in g._out.items():
        if src not in keep_ids:
            continue
        for e in outs:
            if e.target not in keep_ids:
                continue
            if not keep_recipes and e.relation == "contains":
                continue
            key = (e.source, e.target, e.relation)
            if key in seen:
                continue
            seen.add(key)
            connected.add(e.source)
            connected.add(e.target)
            edges.append({
                "source": e.source, "target": e.target, "relation": e.relation,
                "weight": EDGE_WEIGHT.get(e.relation, 0),
            })
    # Drop isolated nodes (no edge in the shown subgraph). Most are auto-created
    # ingredient FoodCategory nodes whose only link is a recipe `contains` edge,
    # which is hidden unless include_recipes is on.
    nodes = [n for n in nodes if n["id"] in connected]
    return {"nodes": nodes, "edges": edges}


def _recommend_payload(body: dict) -> dict:
    profile = body.get("profile") or {}
    intent = body.get("intent_symptoms") or []
    use_llm = bool(body.get("use_llm"))
    rec = (_llm() if use_llm else None) or _deterministic()
    llm_active = use_llm and rec is _llm_rec and _llm_rec is not None
    result = rec.recommend(profile, intent_symptoms=intent)
    payload = result.to_jsonable()
    payload["llm_active"] = llm_active
    return payload


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quieter logs
        print(f"[web] {self.address_string()} {fmt % args}")

    def _send_json(self, obj, status=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self):
        data = _INDEX.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream_chat(self, body):
        """Stream one chat turn as NDJSON (one JSON event per line). Never
        raises: client disconnects and engine errors are swallowed so the
        outer handler can't try to send a second response."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def emit(ev):
            self.wfile.write((json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()

        try:
            engine = _chat()
            if engine is None or not engine.available:
                emit({"type": "error", "text": "Chat needs Bedrock credentials (.env)."})
                emit({"type": "done"})
                return
            for ev in engine.respond(
                body.get("messages") or [],
                body.get("profile") or {},
                use_llm_judge=bool(body.get("use_llm")),
            ):
                emit(ev)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client navigated away mid-stream
        except Exception as e:  # pragma: no cover - defensive
            try:
                emit({"type": "error", "text": str(e)})
                emit({"type": "done"})
            except Exception:
                pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/", "/index.html"):
                self._send_html()
            elif path == "/api/schema":
                self._send_json(_schema_payload())
            elif path == "/api/kg":
                include = "include_recipes=true" in self.path
                self._send_json(_kg_payload(include))
            else:
                self._send_json({"error": "not found"}, status=404)
        except Exception as e:  # pragma: no cover
            self._send_json({"error": str(e)}, status=500)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/recommend":
                self._send_json(_recommend_payload(body))
            elif path == "/api/chat":
                self._stream_chat(body)   # manages its own (streaming) response
            else:
                self._send_json({"error": "not found"}, status=404)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_json({"error": str(e)}, status=500)


def main():
    import os
    # Port:  argv[1]  > $WEB_PORT  > 8000
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("WEB_PORT", 8000))
    # Host:  argv[2]  > $WEB_HOST  > 127.0.0.1  (local-only by default)
    host = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("WEB_HOST", "127.0.0.1")
    print("[web] warming up graph + recommender ...")
    _deterministic().recommend(
        {"basic_info": {}, "medical_info": {}, "dietary_info": {}}, intent_symptoms=[])
    print(f"[web] LLM hooks: {'available' if _llm() is not None else 'unavailable (deterministic only)'}")
    print(f"[web] chat: {'available' if (_chat() and _chat().available) else 'unavailable (needs .env)'}")
    srv = ThreadingHTTPServer((host, port), Handler)
    shown = "127.0.0.1" if host in ("0.0.0.0", "") else host
    print(f"[web] serving on {host}:{port}  ->  http://{shown}:{port}  (Ctrl-C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[web] bye")


if __name__ == "__main__":
    main()
