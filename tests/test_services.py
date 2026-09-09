"""Web-layer seams: NDJSON chat stream with a scripted scenario, schema and
tool-registry payloads."""

from __future__ import annotations

import json

from web import services


def test_chat_stream_with_scenario_needs_no_credentials():
    lines = list(services.chat_stream(
        [{"role": "user", "content": "¿Qué puede comer?"}], {}, False, scenario="happy"))
    events = [json.loads(l) for l in lines]
    assert all(l.endswith("\n") for l in lines)
    assert events[-1] == {"type": "done"}
    assert [e["phase"] for e in events if e["type"] == "phase"][:2] == ["routing", "decision"]


def test_chat_stream_unknown_scenario_is_an_error():
    events = [json.loads(l) for l in services.chat_stream([{"role": "user", "content": "x"}], {}, False,
                                                          scenario="nope")]
    assert events[0]["type"] == "error" and "scenario" in events[0]["text"]
    assert events[-1] == {"type": "done"}


def test_schema_payload_lists_demo_scenarios():
    d = services.schema_payload()
    names = [s["name"] for s in d["demo_scenarios"]]
    assert {"general", "happy", "followup", "followup2", "price", "repeat", "budget", "bad_args"} <= set(names)
    assert all({"name", "title", "user_message"} <= set(s) for s in d["demo_scenarios"])


def test_tools_payload_exposes_all_three_wire_formats():
    tools = services.tools_payload()
    assert [t["neutral"]["name"] for t in tools] == ["search_and_score", "get_reasoning_path", "check_price"]
    for t in tools:
        assert t["anthropic"]["input_schema"] == t["neutral"]["input_schema"]
        assert t["openai"]["function"]["parameters"] == t["neutral"]["input_schema"]
        assert t["openai"]["type"] == "function"
