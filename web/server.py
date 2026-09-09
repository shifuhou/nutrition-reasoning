"""FastAPI web server for the nutrition reasoning demo.

Thin routing only — all logic lives in ``services.py`` (backend) and
``static/`` (frontend), so the two sides stay cleanly separated:

    GET  /                     -> the single-page app (static/index.html)
    GET  /static/...           -> css / js assets
    GET  /api/schema           -> meta-paths, edge weights, feature flags
    GET  /api/kg               -> clinical graph {nodes, edges}
    POST /api/recommend        -> ranked recipes + reasoning paths (JSON)
    POST /api/chat             -> one chat turn, streamed as NDJSON
                                  (optional "scenario": credential-free
                                  scripted replay for the demo page)
    GET  /api/tools            -> the agent's tool registry in neutral,
                                  Anthropic and OpenAI wire formats
    GET  /demo                 -> the harness demo page (static/demo.html)
    POST /api/debug/retry-demo -> credential-free demo of the structured-
                                  output retry mechanism, streamed as NDJSON

Run from the repo root:

    ./start.sh                          # background, http://127.0.0.1:39247
    python -m web.server                # foreground, http://127.0.0.1:8000
    python -m web.server 8080 0.0.0.0   # custom port / host
"""

from __future__ import annotations

import os
import pathlib
import sys
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import services

_STATIC = pathlib.Path(__file__).resolve().parent / "static"

app = FastAPI(title="Nutrition Reasoning", docs_url="/api/docs")


# ---- request models (front/back contract) --------------------------------
class RecommendRequest(BaseModel):
    profile: dict = {}
    intent_symptoms: list[str] = []
    use_llm: bool = False


class ChatRequest(BaseModel):
    messages: list[dict] = []
    profile: dict = {}
    use_llm: bool = False
    # typing.Optional (not `X | None`): pydantic evaluates these at runtime
    # and the project still runs on Python 3.9.
    scenario: Optional[str] = None            # web/scripted.py replay, no credentials
    last_search_result: Optional[dict] = None  # previous turn's search payload, echoed back


class RetryDemoRequest(BaseModel):
    scenario: str = "recover"  # "recover" | "exhaust"


# ---- routes --------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(_STATIC / "index.html")


@app.get("/demo")
def demo():
    return FileResponse(_STATIC / "demo.html")


@app.get("/api/schema")
def api_schema():
    return services.schema_payload()


@app.get("/api/tools")
def api_tools():
    return services.tools_payload()


@app.get("/api/kg")
def api_kg(include_recipes: bool = False):
    return services.kg_payload(include_recipes)


@app.post("/api/recommend")
def api_recommend(req: RecommendRequest):
    return services.recommend_payload(req.profile, req.intent_symptoms, req.use_llm)


@app.post("/api/chat")
def api_chat(req: ChatRequest):
    stream = services.chat_stream(req.messages, req.profile, req.use_llm,
                                  scenario=req.scenario,
                                  last_search_result=req.last_search_result)
    return StreamingResponse(stream, media_type="application/x-ndjson")


@app.post("/api/debug/retry-demo")
def api_retry_demo(req: RetryDemoRequest):
    scenario = req.scenario if req.scenario in ("recover", "exhaust") else "recover"
    stream = services.retry_demo_stream(scenario)
    return StreamingResponse(stream, media_type="application/x-ndjson")


# Mounted last so it never shadows the API routes above.
app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


def main():
    import uvicorn

    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("WEB_PORT", 8000))
    host = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("WEB_HOST", "127.0.0.1")

    print("[web] warming up graph + recommender ...")
    services.warm_up()
    print(f"[web] LLM hooks: {'available' if services.llm_recommender() else 'unavailable (deterministic only)'}")
    print(f"[web] chat: {'available' if (services.chat_engine() and services.chat_engine().available) else 'unavailable (needs .env)'}")
    # This "serving on" line is what start.sh waits for before reporting success.
    print(f"[web] serving on {host}:{port}  ->  http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
