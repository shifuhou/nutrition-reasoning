"""Shared fixtures for the harness tests.

The scripted scenarios execute tools against the REAL recommender/graph (only
the model is fake), so the unified graph is built once per session.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reasoning.unified_graph import get_graph, reset_graph  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _graph():
    reset_graph()
    get_graph()
    yield
    reset_graph()


PROFILE = {
    "basic_info": {"age": "6", "sex": "female", "weight": "16"},
    "medical_info": {"diagnosis": "Leucemia", "treatment_type": "Quimioterapia",
                     "current_symptoms": ["náuseas"]},
    "dietary_info": {"likes": ["arroz"], "dislikes": [], "allergies": []},
}


def run_turn(engine, user_message: str, profile: dict = PROFILE, **kwargs) -> list[dict]:
    """Drive one chat turn through ChatEngine.respond() and collect every event."""
    messages = [{"role": "user", "content": user_message}]
    return list(engine.respond(messages, profile, **kwargs))


def phases(events: list[dict]) -> list[str]:
    """Compact phase trace, e.g. ['routing', 'decision', 'tool_call:search_and_score',
    'tool_exec', 'tool_result:ok', 'loop_check:continue', ..., 'loop_check:stop:final_answer',
    'respond:recommend']."""
    out = []
    for ev in events:
        if ev.get("type") != "phase":
            continue
        p = ev["phase"]
        if p == "tool_call":
            out.append(f"tool_call:{ev['tool']}")
        elif p == "tool_result":
            out.append("tool_result:ok" if ev["ok"] else "tool_result:error")
        elif p == "loop_check":
            out.append("loop_check:continue" if ev["continue"] else f"loop_check:stop:{ev['stop_reason']}")
        elif p == "respond":
            out.append(f"respond:{ev['mode']}")
        else:
            out.append(p)
    return out
