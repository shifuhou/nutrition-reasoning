"""Event-stream contract of ChatEngine.respond() driven by the scripted
tool-calling provider (web/scripted.py). Tools run against the real graph."""

from __future__ import annotations

import pytest

from conftest import phases, run_turn
from web.chat import ChatEngine
from web.scripted import SCENARIOS, ScriptedToolProvider
from web.services import _chat_recommend


def make_engine(scenario: str) -> ChatEngine:
    return ChatEngine(ScriptedToolProvider(SCENARIOS[scenario], latency_s=0), _chat_recommend)


def test_happy_path_phase_sequence():
    sc = SCENARIOS["happy"]
    events = run_turn(make_engine("happy"), sc.user_message)
    assert phases(events) == [
        "routing",
        "decision",
        "tool_call:search_and_score",
        "tool_exec",
        "tool_result:ok",
        "loop_check:continue",
        "decision",
        "loop_check:stop:final_answer",
        "respond:recommend",
    ]


def test_followup_in_one_turn_uses_reasoning_path_without_second_search():
    sc = SCENARIOS["followup"]
    events = run_turn(make_engine("followup"), sc.user_message)
    assert phases(events) == [
        "routing",
        "decision", "tool_call:search_and_score", "tool_exec", "tool_result:ok", "loop_check:continue",
        "decision", "tool_call:get_reasoning_path", "tool_exec", "tool_result:ok", "loop_check:continue",
        "decision", "loop_check:stop:final_answer",
        "respond:recommend",
    ]
    recs = [e for e in events if e["type"] == "recommendations"]
    assert [r["tool"] for r in recs] == ["search_and_score", "get_reasoning_path"]
    assert recs[1]["data"]["recommendations"][0]["recipe_id"] == recs[0]["data"]["recommendations"][0]["recipe_id"]


def test_cross_turn_followup_reuses_echoed_search_result():
    # Turn 1: a normal search. Turn 2: the client echoes the search payload back.
    turn1 = run_turn(make_engine("happy"), SCENARIOS["happy"].user_message)
    search = next(e for e in turn1 if e["type"] == "recommendations" and e["tool"] == "search_and_score")

    sc = SCENARIOS["followup2"]
    turn2 = run_turn(make_engine("followup2"), sc.user_message, last_search_result=search["data"])
    assert phases(turn2) == [
        "routing",
        "decision", "tool_call:get_reasoning_path", "tool_exec", "tool_result:ok", "loop_check:continue",
        "decision", "loop_check:stop:final_answer",
        "respond:recommend",
    ]
    assert "tool_call:search_and_score" not in phases(turn2)


def test_cross_turn_followup_without_echo_fails_the_tool_call():
    sc = SCENARIOS["followup2"]
    events = run_turn(make_engine("followup2"), sc.user_message)
    ph = phases(events)
    assert ph[1:5] == ["decision", "tool_call:get_reasoning_path", "tool_exec", "tool_result:error"]
    err = next(e for e in events if e.get("phase") == "tool_result")
    assert "search_and_score" in err["error"]


def test_price_lookup_without_search():
    sc = SCENARIOS["price"]
    events = run_turn(make_engine("price"), sc.user_message)
    assert phases(events) == [
        "routing",
        "decision", "tool_call:check_price", "tool_exec", "tool_result:ok", "loop_check:continue",
        "decision", "loop_check:stop:final_answer",
        "respond:recommend",
    ]
    rec = next(e for e in events if e["type"] == "recommendations")["data"]["recommendations"][0]
    assert rec["price_mxn"] is not None


def test_repeated_identical_call_stops_the_loop():
    sc = SCENARIOS["repeat"]
    events = run_turn(make_engine("repeat"), sc.user_message)
    ph = phases(events)
    assert ph[-3:] == ["tool_call:search_and_score", "loop_check:stop:repeated_call", "respond:recommend"]
    summary = next(e for e in events if e.get("stage") == "agent_loop_summary")
    assert summary["stop_reason"] == "repeated_call" and summary["tool_calls_used"] == 1
    assert any(e["type"] == "message" for e in events)  # still answers, grounded in call 1


def test_tool_call_budget_stops_the_loop():
    sc = SCENARIOS["budget"]
    events = run_turn(make_engine("budget"), sc.user_message)
    ph = phases(events)
    assert ph.count("tool_exec") == 3
    assert ph[-3:] == ["tool_call:search_and_score", "loop_check:stop:tool_call_budget", "respond:recommend"]
    summary = next(e for e in events if e.get("stage") == "agent_loop_summary")
    assert (summary["iterations_used"], summary["tool_calls_used"]) == (4, 3)


def test_invalid_args_are_reported_then_recovered():
    sc = SCENARIOS["bad_args"]
    events = run_turn(make_engine("bad_args"), sc.user_message)
    ph = phases(events)
    assert ph[1:5] == ["decision", "tool_call:get_reasoning_path", "tool_result:error", "loop_check:continue"]
    assert "tool_exec" not in ph[:5]  # validation failed before execute
    err = next(e for e in events if e.get("phase") == "tool_result")
    assert "recipe_id" in err["error"]
    assert ph[-3:] == ["decision", "loop_check:stop:final_answer", "respond:recommend"]


def test_legacy_event_order_is_preserved():
    sc = SCENARIOS["happy"]
    events = run_turn(make_engine("happy"), sc.user_message)
    legacy = [e["type"] for e in events if e["type"] != "phase"]
    assert legacy == [
        "status",            # Reading the conversation…
        "debug",             # read attempt 1 ok
        "profile",
        "status",            # Thinking (step 1)…
        "status",            # Searching recipes…
        "recommendations",
        "status",            # Thinking (step 2)…
        "debug",             # agent_loop_summary
        "status",            # Writing the reasoning…
        "message",
        "done",
    ]
    statuses = [e["text"] for e in events if e["type"] == "status"]
    assert statuses[2].startswith("Searching recipes")


def test_status_text_is_tool_specific():
    sc = SCENARIOS["price"]
    events = run_turn(make_engine("price"), sc.user_message)
    statuses = [e["text"] for e in events if e["type"] == "status"]
    assert any(s.startswith("Checking the recipe price") for s in statuses)
    assert not any(s.startswith("Searching recipes") for s in statuses)


def test_general_turn_emits_routing_and_respond_only():
    sc = SCENARIOS["general"]
    events = run_turn(make_engine("general"), sc.user_message)
    assert phases(events) == ["routing", "respond:general"]
    assert not any(e["type"] == "recommendations" for e in events)
    assert events[-2:] == [{"type": "message", "text": sc.final_reply}, {"type": "done"}]
