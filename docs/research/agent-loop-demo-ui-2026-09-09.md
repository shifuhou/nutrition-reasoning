# Agent loop + demo UI: what exists today (2026-09-09)

Research notes for planning a three-panel demo front end (patient profile / chat with tool-call cards / animated agent-loop diagram + reasoning graph). The backend agent loop is **not** to be restructured; the plan is only to add phase-entry events. This document records, with `path:line` citations, exactly what the backend emits and how the current front end consumes it. It does not propose designs.

Branch: `demo`, identical to `main` (both resolve to commit `7dd7f17`).

---

## 1. Chat request/response contract

### 1.1 Routes (`web/server.py`)

The FastAPI app is created at `web/server.py:37` (`title="Nutrition Reasoning", docs_url="/api/docs"`). Routes:

| Method | Path | Handler | Backing service |
|---|---|---|---|
| GET | `/` | `index()` → `FileResponse(_STATIC / "index.html")` | `web/server.py:58-60` |
| GET | `/api/schema` | `api_schema()` | `services.schema_payload()` — `web/server.py:63-65` |
| GET | `/api/kg?include_recipes=` | `api_kg(include_recipes: bool = False)` | `services.kg_payload()` — `web/server.py:68-70` |
| POST | `/api/recommend` | `api_recommend(req: RecommendRequest)` | `services.recommend_payload()` — `web/server.py:73-75` |
| POST | `/api/chat` | `api_chat(req: ChatRequest)` → `StreamingResponse(stream, media_type="application/x-ndjson")` | `services.chat_stream()` — `web/server.py:78-81` |
| POST | `/api/debug/retry-demo` | `api_retry_demo(req: RetryDemoRequest)` → NDJSON `StreamingResponse` | `services.retry_demo_stream()` — `web/server.py:84-88` |
| mount | `/static` | `StaticFiles(directory=_STATIC)` — mounted last "so it never shadows the API routes" | `web/server.py:91-92` |

Request models (`web/server.py:41-54`):

```python
class RecommendRequest(BaseModel):   # web/server.py:41-44
    profile: dict = {}
    intent_symptoms: list[str] = []
    use_llm: bool = False

class ChatRequest(BaseModel):        # web/server.py:47-50
    messages: list[dict] = []
    profile: dict = {}
    use_llm: bool = False

class RetryDemoRequest(BaseModel):   # web/server.py:53-54
    scenario: str = "recover"  # "recover" | "exhaust"
```

`api_retry_demo` coerces any scenario other than `"recover"`/`"exhaust"` back to `"recover"` (`web/server.py:86`).

A message is `{"role": "user"|"assistant", "content": str}` (`web/chat.py:41-42`).

### 1.2 NDJSON streaming (`web/services.py`)

`chat_stream(messages, profile, use_llm) -> Iterator[str]` (`web/services.py:147-155`):

- If the engine is `None` or `not engine.available`, it yields two lines and returns: `{"type": "error", "text": "Chat needs Bedrock credentials (.env)."}` then `{"type": "done"}` (`web/services.py:150-153`).
- Otherwise every event from `engine.respond(messages or [], profile or {}, use_llm_judge=use_llm)` is serialized as `json.dumps(ev, ensure_ascii=False) + "\n"` (`web/services.py:154-155`). There is no transformation, filtering, or wrapping of events at this layer.

Errors inside a turn are emitted by `ChatEngine.respond` itself, not by `services.py`: the whole turn body is wrapped in `try/except Exception`, and an exception becomes `{"type": "error", "text": f"{type(exc).__name__}: {exc}"}` followed by `{"type": "done"}` (`web/chat.py:710-712`).

`warm_up()` (`web/services.py:228-231`) calls `deterministic().recommend({"basic_info": {}, "medical_info": {}, "dietary_info": {}}, intent_symptoms=[])` once, which builds the graph and the deterministic recommender at startup. It is invoked from `main()` at `web/server.py:102`.

`schema_payload()` (`web/services.py:82-96`) returns:

| Key | Value | Line |
|---|---|---|
| `node_type_counts` | `{type: count}` over `get_graph().nodes` | `web/services.py:85-88` |
| `edge_weights` | `EDGE_WEIGHT` from `reasoning/recommender.py:31` | `web/services.py:92` |
| `meta_paths` | `[[{"relation", "type"}, ...], ...]` from `META_PATHS` (`reasoning/recommender.py:105-124`) | `web/services.py:89,93` |
| `llm_available` | `llm_recommender() is not None` | `web/services.py:94` |
| `chat_available` | `bool(chat_engine() and chat_engine().available)` | `web/services.py:95` |

`chat_engine()` (`web/services.py:67-76`) lazily builds `ChatEngine(get_llm_provider(), _chat_recommend)` once and caches it; any construction exception is printed and leaves `_chat_engine = None`. `ChatEngine.available` is simply `self.provider is not None` (`web/chat.py:326-328`). `_chat_recommend(profile, intent_symptoms, use_llm)` picks the LLM-judge recommender when `use_llm` is true and it exists, else the deterministic one, then calls `rec.recommend(profile, intent_symptoms=...)` (`web/services.py:62-64`).

`recommend_payload()` (`web/services.py:138-144`) is the non-streaming `/api/recommend` path: it returns `RecommendResult.to_jsonable()` plus an extra `llm_active` boolean (`web/services.py:141-143`).

### 1.3 Retry-demo endpoint and `_ScriptedProvider` (`web/services.py:158-225`)

`retry_demo_stream(scenario)` is documented as a "credential-free demo of reasoning.llm.complete_structured()'s retry behavior ... Not part of the real chat path" (`web/services.py:159-163`).

How the scripted provider is built and driven:

```python
scripted_replies = (                                          # web/services.py:175-178
    ["not json, sorry"] * 3 if scenario == "exhaust"
    else ["not json, sorry", '{"intent": "recommend"}']
)

class _ScriptedProvider:                                      # web/services.py:180-186
    """A fake LLMProvider standing in for a real, occasionally-flaky model."""
    def __init__(self, replies: list[str]):
        self.replies = list(replies)

    def complete(self, prompt: str, **kwargs) -> str:
        return self.replies.pop(0) if self.replies else "still not json"
```

It implements **only** `complete()`; it does not implement `complete_with_tools()`, so it cannot drive `_agent_loop` (which calls `provider.complete_with_tools` at `web/chat.py:579-580`).

The endpoint then:
1. defines `_validate(parsed)` requiring `intent in ("recommend","general")` (`web/services.py:188-191`);
2. collects `on_attempt(attempt, error)` callbacks into a list as `{"type": "debug", "stage": "read", "attempt": attempt, "ok": error is None, "error": error}` (`web/services.py:193-197`);
3. yields `{"type": "status", "text": f"Simulating a '{scenario}' model reply…"}` (`web/services.py:202`);
4. calls `complete_structured(_ScriptedProvider(scripted_replies), build_prompt=lambda attempt, prior_error: "<scripted demo prompt>", validate=_validate, max_attempts=3, on_attempt=on_attempt)` (`web/services.py:205-211`);
5. on success sets `outcome = f"✅ Recovered: {result}"`, on `StructuredOutputError` sets a "⚠️ Gave up safely after 3 attempts" message (`web/services.py:212-215`);
6. replays the buffered `debug` events with `time.sleep(0.6)` before each (`web/services.py:221-223`), then yields `{"type": "message", "text": outcome}` and `{"type": "done"}` (`web/services.py:224-225`).

The events are fully computed before any pacing; the sleep is "purely so each attempt is visibly distinct in the UI" (`web/services.py:217-220`).

---

## 2. Every event type the backend emits today

### 2.1 Inventory of `yield` sites

| # | Event (exact keys) | Location | Emitted by |
|---|---|---|---|
| E1 | `{"type": "error", "text": "Chat needs Bedrock credentials (.env)."}` | `web/chat.py:676`; also `web/services.py:151` | `respond` (engine unavailable) / `chat_stream` (engine None) |
| E2 | `{"type": "error", "text": "No user message to respond to."}` | `web/chat.py:679` | `respond` |
| E3 | `{"type": "status", "text": "Reading the conversation…"}` | `web/chat.py:684` | `respond` |
| E4 | `{"type": "debug", "stage": "read", "attempt": int, "ok": bool, "error": str|None}` | `web/chat.py:690-693` (built in the `on_attempt` lambda, buffered in `retry_events`, then yielded) | `respond` via `_read` → `complete_structured` |
| E5 | `{"type": "profile", "profile": dict}` | `web/chat.py:694` | `respond` |
| E6 | `{"type": "status", "text": f"Thinking (step {iteration})…"}` | `web/chat.py:576` | `_agent_loop` (top of each iteration, after the deadline check) |
| E7 | `{"type": "status", "text": "Searching recipes over the knowledge graph…"}` | `web/chat.py:635` | `_agent_loop` (before `tool.execute`, for **any** tool name) |
| E8 | `{"type": "recommendations", "data": result_json}` | `web/chat.py:643` | `_agent_loop` (after a successful `tool.execute`, for **any** tool name) |
| E9 | `{"type": "debug", "stage": "agent_loop_summary", "iterations_used": int, "max_iterations": 4, "tool_calls_used": int, "max_tool_calls": 3, "stop_reason": str}` | built `web/chat.py:561-569`, yielded `web/chat.py:663` | `_agent_loop` (once, after the loop exits) |
| E10 | `{"type": "status", "text": "Writing the reasoning…"}` | `web/chat.py:664` | `_agent_loop` |
| E11 | `{"type": "message", "text": text}` (internal; consumed by `respond`) | `web/chat.py:669` | `_agent_loop` |
| E12 | `{"type": "status", "text": "Thinking…"}` | `web/chat.py:704` | `respond` (general branch) |
| E13 | `{"type": "message", "text": text or "…"}` | `web/chat.py:708` | `respond` |
| E14 | `{"type": "done"}` | `web/chat.py:709`; also `web/chat.py:712`, `web/services.py:152` | `respond` / `chat_stream` |
| E15 | `{"type": "error", "text": f"{type(exc).__name__}: {exc}"}` | `web/chat.py:711` | `respond` (catch-all) |

Retry-demo-only events (same shapes, different text): `status` at `web/services.py:202`, `debug`/`stage:"read"` at `web/services.py:196-197`, `message` at `web/services.py:224`, `done` at `web/services.py:225`.

`_reply_recommend` (`web/chat.py:479-486`) and `_reply_general` (`web/chat.py:472-477`) are plain functions returning `str`; they yield no events themselves.

### 2.2 `debug` events from `complete_structured`'s `on_attempt`

`complete_structured` calls `on_attempt(attempt, last_error)` after a failed validation (`reasoning/llm.py:539-540`) and `on_attempt(attempt, None)` after a successful one (`reasoning/llm.py:542-543`), "once per attempt after the outcome is known" (`reasoning/llm.py:516-520`). `_read` forwards its `on_attempt` argument straight into `complete_structured(self.provider, build_prompt, _validate_read, max_attempts=3, on_attempt=on_attempt, max_tokens=900)` (`web/chat.py:459-462`). `respond` supplies a lambda that appends `{"type": "debug", "stage": "read", "attempt": attempt, "ok": error is None, "error": error}` to `retry_events` (`web/chat.py:689-691`); these are yielded **after** `_read` returns (`web/chat.py:692-693`), i.e. they are not streamed live during the LLM call.

If all three attempts fail, `_read` catches `StructuredOutputError`, logs a warning, and continues with `data = {}` (`web/chat.py:463-465`); the intent then defaults to `"general"` (`web/chat.py:468`).

### 2.3 `agent_loop_summary` and `stop_reason` values

The summary closure (`web/chat.py:561-569`) reads the loop variable `iteration`, `tool_calls_made`, and the two class constants `_MAX_AGENT_ITERATIONS = 4`, `_MAX_TOOL_CALLS = 3` (`web/chat.py:190-191`). All possible `stop_reason` strings and where they are set:

| `stop_reason` | Set at | Condition |
|---|---|---|
| `"max_iterations"` | `web/chat.py:558` (initial value) | the `for` loop runs all 4 iterations without any `break` |
| `"time_budget"` | `web/chat.py:573` | `time.monotonic() >= deadline` at the top of an iteration (`web/chat.py:572`) |
| `"provider_error"` | `web/chat.py:583` | `complete_with_tools` raised (`web/chat.py:581`) |
| `"final_answer"` | `web/chat.py:594` | `turn.tool_call is None` (`web/chat.py:588`) |
| `"tool_call_budget"` | `web/chat.py:612` | `tool_calls_made >= 3` when the model asks for another tool (`web/chat.py:611`) |
| `"repeated_call"` | `web/chat.py:617` | `(name, json.dumps(input, sort_keys=True))` already in `seen_calls` (`web/chat.py:615-616`) |
| `"no_progress"` | `web/chat.py:652` | the formatted tool-result summary is already in `seen_result_summaries` (`web/chat.py:651`) |

### 2.4 Event order per turn type

**(a) `general` turn** (`respond`, `web/chat.py:684-709`):

1. `status` "Reading the conversation…" (`:684`)
2. zero or more `debug`/`stage:"read"` (`:692-693`) — normally exactly one with `ok: true`
3. `profile` (`:694`)
4. `status` "Thinking…" (`:704`)
5. `message` (`:708`)
6. `done` (`:709`)

**(b) `recommend` turn with one tool call** (`respond` → `_agent_loop`):

1. `status` "Reading the conversation…" (`:684`)
2. `debug` read attempt(s) (`:692-693`)
3. `profile` (`:694`)
4. `status` "Thinking (step 1)…" (`:576`)
5. *(model returns a tool call; `complete_with_tools` at `:579`)*
6. `status` "Searching recipes over the knowledge graph…" (`:635`)
7. `recommendations` with `data` = the tool's result dict (`:643`)
8. `status` "Thinking (step 2)…" (`:576`)
9. *(model returns plain text → `stop_reason = "final_answer"`, `break` at `:594-596`)*
10. `debug`/`stage:"agent_loop_summary"` with `iterations_used: 2, tool_calls_used: 1, stop_reason: "final_answer"` (`:663`)
11. `status` "Writing the reasoning…" (`:664`)
12. *(internal `message` yielded at `:669`, captured — not forwarded — by `respond` at `:699-700`)*
13. `message` (`:708`)
14. `done` (`:709`)

**(c) budget/stop fallback** — e.g. `tool_call_budget`:

1-3. as above.
4. iterations 1..3 each emit `status` "Thinking (step N)…", `status` "Searching…", `recommendations` (assuming each call is new and succeeds).
5. `status` "Thinking (step 4)…" (`:576`); model asks for a 4th tool → `tool_calls_made >= 3` → `stop_reason = "tool_call_budget"`, `break` (`:611-614`). No further event for that iteration.
6. `debug` summary with `iterations_used: 4, tool_calls_used: 3, stop_reason: "tool_call_budget"` (`:663`)
7. `status` "Writing the reasoning…" (`:664`)
8. `message` — from `_reply_recommend` if `last_result_json is not None`, else `_reply_general` (`:665-668`, forwarded at `:708`)
9. `done` (`:709`)

Variants: `time_budget` breaks **before** the "Thinking (step N)…" status of that iteration (`:572-575`); `provider_error` breaks **after** it (`:578-585`); `max_iterations` emits no break at all and the summary reports `iterations_used: 4`. In every case the fallback tail (`:663-669`) is identical.

Iterations that hit an unknown tool name (`:602-609`), an argument-validation failure (`:624-633`), or a tool exception (`:656-659`) emit **no event**; the loop appends an `error: ...` `tool_result` turn to `history` and continues, so the next visible event is the next "Thinking (step N)…" status.

### 2.5 `respond()` filters `_agent_loop`'s `message` event

```python
if read["intent"] == "recommend":                                   # web/chat.py:696
    text = None
    for ev in self._agent_loop(messages, read["profile"], use_llm_judge):
        if ev["type"] == "message":
            text = ev["text"]
        else:
            yield ev
```
(`web/chat.py:696-702`). Every other event type from `_agent_loop` is forwarded unchanged; the final `message` is re-emitted by `respond` at `web/chat.py:708` (with `text or "…"`), followed by `done`.

---

## 3. Agent loop internals (`web/chat.py:488-669`)

### 3.1 Control flow, step by step

1. **Setup** (`web/chat.py:536-559`):
   - `user_message = messages[-1]["content"]` (`:536`); `patient_summary = self._patient_summary(profile)` (`:537`; helper at `:714-719` joins age/sex/diagnosis with `" · "`).
   - `deadline = time.monotonic() + self._MAX_AGENT_SECONDS` (`:538`; constant `20` at `:192`).
   - `context = {"profile": profile, "use_llm_judge": use_llm_judge, "provider": self.provider, "deadline": deadline}` (`:547-548`). The comment states `"last_search_result"` "starts absent and is filled in below the first time search_and_score succeeds", and that this dict is "Local to this call, never stored on self -- ChatEngine is a shared singleton across concurrent chat turns" (`:539-546`).
   - `system_prompt = prompts.AGENT_LOOP_SYSTEM_PROMPT.format(patient_summary=...)` (`:549-550`; template at `web/prompts.py:104-146`).
   - `tool_dicts = [t.metadata.to_neutral_dict() for t in self.tools.values()]` (`:551`).
   - `history = [ToolTurn(role="user", text=user_message)]` (`:552`).
   - Counters: `tool_calls_made = 0`, `seen_calls: set[tuple]`, `seen_result_summaries: set[str]`, `last_result_json = None`, `stop_reason = "max_iterations"` (`:554-559`).
   - `summary_event(reason)` closure (`:561-569`).

2. **Iteration loop** `for iteration in range(1, self._MAX_AGENT_ITERATIONS + 1)` (`:571`):
   - a. Deadline check → `stop_reason = "time_budget"; break` (`:572-575`).
   - b. `yield {"type": "status", "text": f"Thinking (step {iteration})…"}` (`:576`).
   - c. `turn = self.provider.complete_with_tools(system_prompt, history, tool_dicts, max_tokens=400)` inside `try`; any exception → `stop_reason = "provider_error"; break` (`:578-585`).
   - d. `history.append(turn)` (`:586`).
   - e. `if turn.tool_call is None:` → `stop_reason = "final_answer"; break` — the model's text "is discarded on purpose" (`:588-596`).
   - f. `tc = turn.tool_call` (`:598`); log line (`:599-600`).
   - g. **Tool lookup**: `if tc.name not in self.tools:` → append `ToolTurn(role="tool_result", tool_call_id=tc.id, tool_result=f'error: unknown tool "{tc.name}"')` and `continue` — explicitly does **not** count against the budget (`:602-609`).
   - h. **Budget check**: `if tool_calls_made >= self._MAX_TOOL_CALLS:` → `stop_reason = "tool_call_budget"; break` (`:611-614`).
   - i. **Repeat check**: `call_key = (tc.name, json.dumps(tc.input, sort_keys=True))`; if in `seen_calls` → `stop_reason = "repeated_call"; break`; else `seen_calls.add(call_key)` (`:615-620`).
   - j. `tool = self.tools[tc.name]`; `tool_calls_made += 1` (`:622-623`).
   - k. **`validate_args`**: `arg_error = tool.validate_args(tc.input or {})`; if set → append `tool_result=f"error: {arg_error}"` and `continue` (the call still counted at step j) (`:624-633`).
   - l. `yield {"type": "status", "text": "Searching recipes over the knowledge graph…"}` (`:635`).
   - m. **Execute** inside `try`: `result_json = tool.execute(tc.input, context)`; `last_result_json = result_json` (`:637-638`).
   - n. `if tc.name == "search_and_score": context["last_search_result"] = result_json` (`:639-642`).
   - o. `yield {"type": "recommendations", "data": result_json}` (`:643`).
   - p. `summary = _format_recommendations(result_json)`; append `ToolTurn(role="tool_result", tool_call_id=tc.id, tool_result=summary)` (`:649-650`). The tool_result handed back to the model is this trimmed text summary, not `result_json` (`:644-648`).
   - q. **No-progress check**: `if summary in seen_result_summaries:` → `stop_reason = "no_progress"; break`; else `seen_result_summaries.add(summary)` (`:651-655`).
   - r. `except Exception as e:` → log, append `tool_result=f"error: {e}"`; loop continues (`:656-659`).

3. **Fallback tail** (`:661-669`): `yield summary_event(stop_reason)` (`:663`); `yield {"type": "status", "text": "Writing the reasoning…"}` (`:664`); `text = self._reply_recommend(user_message, patient_summary, last_result_json)` if `last_result_json is not None` else `self._reply_general(messages, patient_summary)` (`:665-668`); `yield {"type": "message", "text": text}` (`:669`).

Note: the tail runs unconditionally, so `"final_answer"` and every budget/error stop share the same reply-composition path.

### 3.2 Exact points where a phase-entry event could be yielded without changing control flow

All of these are positions between existing statements inside generator functions, so a `yield` inserted there changes only the emitted stream, not branching, counters, `history`, or `context`:

| Phase | Insertion point | Adjacent existing code |
|---|---|---|
| **routing** | in `respond`, after `_read` returns and before/after the `profile` event | between `web/chat.py:694` (`yield {"type": "profile", ...}`) and `:696` (`if read["intent"] == "recommend":`); `read["intent"]` and `read["intent_symptoms"]` are available (`:470`) |
| **decision** | in `_agent_loop`, before `complete_with_tools` | adjacent to `:576` (the existing "Thinking (step N)…" status), before the `try` at `:578` |
| **tool_call** | after `tc = turn.tool_call` | after `:598`, before the lookup at `:602`; `tc.id`, `tc.name`, `tc.input` are available |
| **tool_exec** | before `tool.execute` | adjacent to `:635` (existing "Searching…" status), before the `try` at `:636` |
| **tool_result** | after execute | between `:638` (`last_result_json = ...`) and `:643` (existing `recommendations` event), or immediately after `:643` |
| **loop_check** | at the loop top and at each `break`/`continue` | loop top `:571-572`; breaks at `:573-575`, `:583-585`, `:594-596`, `:612-614`, `:617-619`, `:652-654`; continues at `:607-609`, `:631-633`; tool-exception path `:657-659` |
| **respond** | before `_reply_*` | adjacent to `:664` (existing "Writing the reasoning…" status), before `:665`; for the general branch, adjacent to `:704` before `:705-706` |

`respond` forwards every non-`message` event from `_agent_loop` verbatim (`:699-702`), so new event types yielded inside `_agent_loop` reach the client without touching `respond`. `chat_stream` serializes every event as-is (`web/services.py:154-155`).

---

## 4. Tool registry

### 4.1 `Tool` / `ToolMetadata` (`web/tool.py`)

`ToolMetadata` dataclass (`web/tool.py:57-96`) fields: `name: str`, `description: str`, `input_schema: dict` (`{"type": "object", "properties": {...}, "required": [...]}`), `input_examples: list[dict] | None = None` (`web/tool.py:64-72`).

- `render()` (`web/tool.py:74-83`) → prompt text `- {name}{schema}\n  {description}` plus `Example args: ...`. Used by `render_tools()` (`web/tool.py:136-139`).
- `to_neutral_dict()` (`web/tool.py:85-96`) → `{"name", "description", "input_schema"}` plus `"input_examples"` when present; documented as "the shape `LLMProvider.complete_with_tools()` ... expects".

`Tool` dataclass (`web/tool.py:99-133`): `metadata: ToolMetadata`, `execute: Callable[[dict, dict], Any]` (`web/tool.py:103-104`); `name` property (`:106-108`); `validate_args(args) -> str | None` (`:110-133`) checks every key in `input_schema["required"]` is present (`:122-124`) and type-checks declared properties via `_JSON_TYPE_TO_PY` (`:47-54`, `:125-132`); "Unknown extra args are tolerated" (`:116-118`).

### 4.2 The three registered tools (`ChatEngine.__init__`, `web/chat.py:195-324`)

| Name | Required args | `execute` | Lines |
|---|---|---|---|
| `search_and_score` | `intent_symptoms: array[string]` (`required: ["intent_symptoms"]`, `:236`) | lambda → `recommend_fn(ctx["profile"], args.get("intent_symptoms") or [], ctx["use_llm_judge"]).to_jsonable()` (`:244-246`) | `:202-247` |
| `get_reasoning_path` | `recipe_id: string` (`required: ["recipe_id"]`, `:276`) | `self._exec_get_reasoning_path` (`:280`) | `:248-281` |
| `check_price` | `recipe: string` (`required: ["recipe"]`, `:315`) | `self._exec_check_price` (`:322`) | `:282-323` |

`input_examples` are set for all three (`:238-242`, `:278`, `:317-320`).

### 4.3 `_exec_get_reasoning_path` (`web/chat.py:330-356`)

Reads `ctx.get("last_search_result")`; raises `ValueError("no search_and_score result yet this turn ...")` when absent (`:336-339`); finds the recommendation whose `recipe_id` equals `args["recipe_id"]` or raises `ValueError` (`:340-345`); returns the same envelope as `RecommendResult.to_jsonable()` with `recommendations=[match]`, `blocked=[]`, `patient_summary` copied from the last result, and empty `context_nodes`/`context_edges`/`unmatched_intent_symptoms` (`:349-356`).

### 4.4 `_exec_check_price` (`web/chat.py:358-430`)

1. Requires a non-empty `args["recipe"]` (`:375-378`).
2. If `ctx["last_search_result"]` exists, matches by exact lowercase `recipe_id` or case-insensitive substring on `recipe_name`; returns the same single-recommendation envelope (`:380-397`).
3. Otherwise iterates `graph.recipe_ids` (`reasoning/unified_graph.py:218`) comparing against `label_es`/`label`, exact first then substring either way (`:399-408`); raises `ValueError` if nothing matches (`:409-410`).
4. Follows the recipe's `has_price` edge to its Price node (`:412-415`) and returns a recommendation with `score: 0`, `top_paths: []`, and `price_mxn`/`price_coverage`/`price_includes_estimates`/`price_store_chains` from that node (`:416-430`).

### 4.5 `last_search_result` is per-call, not per-session

`context` is created inside `_agent_loop` (`web/chat.py:547-548`) and `context["last_search_result"]` is set only at `web/chat.py:642`. The comment at `:543-546` states it is "Local to this call, never stored on self". `ChatEngine` itself has only `provider`, `recommend_fn`, and `tools` attributes (`:196-201`). Nothing in `respond` (`:672-712`) or `services.py` carries tool results across turns; the client re-sends `messages` and `profile` per request (`web/static/js/chat.js:111`).

---

## 5. LLM provider contract (`reasoning/llm.py`)

### 5.1 `LLMProvider` Protocol (`reasoning/llm.py:211-231`)

```python
class LLMProvider(Protocol):
    def complete(self, prompt: str, *, temperature: float = 0.0,
                 max_tokens: int = 1024) -> str: ...                       # :216-218

    def complete_with_tools(self, system: str, history: list[ToolTurn], tools: list[dict],
                             *, temperature: float = 0.0, max_tokens: int = 1024) -> ToolTurn: ...  # :220-231
```

`complete_with_tools` is documented as "One native tool-calling turn (Ring 2)" that returns a new `ToolTurn` and "never raises for a malformed model reply" (`:222-230`).

### 5.2 `ToolCall` / `ToolTurn` (`reasoning/llm.py:88-120`)

```python
@dataclass
class ToolCall:          # :88-95
    id: str
    name: str
    input: dict

@dataclass
class ToolTurn:          # :98-120
    role: str            # "user" | "assistant" | "tool_result"
    text: str | None = None
    tool_call: ToolCall | None = None
    tool_call_id: str | None = None
    tool_result: str | None = None
```

Role semantics are documented at `:107-114`.

### 5.3 Provider selection

- `PROVIDER_FACTORIES = {"bedrock": BedrockClaude, "deepseek": DeepSeekClient}` (`reasoning/llm.py:441-444`).
- `get_llm_provider(name=None, **kwargs)` (`:447-470`): calls `load_dotenv()` (`:460`), reads `name or os.environ.get("LLM_PROVIDER") or "bedrock"` (`:461`), looks up the factory (`:462`), returns `None` with a logged warning for an unknown name (`:463-465`) or for any construction exception (`:466-470`).
- `load_dotenv()` (`:70-85`) reads `<repo>/.env` (`:73-74`) and sets only keys not already in `os.environ` (`:84-85`). `.env` is gitignored (`.gitignore:14`).
- Bedrock reads `AWS_BEARER_TOKEN_BEDROCK` + `AWS_REGION` (`:13`, `:242`, `:248`); DeepSeek reads `DEEPSEEK_API_KEY` (+ `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL`) (`:14-15`, `:354-359`) and raises `RuntimeError` when the key is missing (`:356-357`).

### 5.4 Bedrock transport: `invoke_model`, not streaming

`BedrockClaude.complete` uses `self._client.invoke_model(modelId=..., body=json.dumps(body))` and `json.loads(resp["body"].read())` (`reasoning/llm.py:259-260`). `complete_with_tools` uses the same `invoke_model` call (`:292-293`) with `"tool_choice": {"type": "auto", "disable_parallel_tool_use": True}` (`:290`); the response is converted by `_anthropic_response_to_tool_turn` (`:151-159`), which reads only the first `tool_use` block (`:153`). There is no `invoke_model_with_response_stream` anywhere in the file. `DeepSeekClient` likewise does a blocking `urllib.request.urlopen(...)` and `json.loads(resp.read())` (`:384-385`, `:431-432`) with `"parallel_tool_calls": False` (`:417`). The per-turn NDJSON stream is therefore built from whole-response LLM calls; no token-level streaming exists.

### 5.5 `complete_structured` (`reasoning/llm.py:495-545`)

Signature: `complete_structured(provider, build_prompt: Callable[[int, str | None], str], validate: Callable[[dict], dict], *, max_attempts=3, on_attempt=None, **complete_kwargs) -> dict`. Per attempt it builds the prompt with the prior error (`:529`), calls `provider.complete(prompt, **complete_kwargs)` (`:530`), parses via `extract_json_object` (`:531`, defined `:473-487`), and validates (`:532-534`). `on_attempt(attempt, last_error)` is called on validation failure (`:539-540`) and `on_attempt(attempt, None)` on success (`:542-543`). After `max_attempts` it raises `StructuredOutputError` (`:490-492`, `:545`).

---

## 6. Recommendation payload shape

### 6.1 `RecommendResult.to_jsonable()` (`reasoning/recommender.py:261-289`)

```
{
  "recommendations": [                       # :263-283
    {
      "recipe_id": str, "recipe_name": str, "recipe_index": int|None, "score": int,   # :265-268
      "price_mxn": float|None, "price_coverage": float|None,                           # :269-270
      "price_includes_estimates": bool, "price_store_chains": list[str],               # :271-272
      "top_paths": [ { "score": int, "nodes": [PathNode...], "edges": [PathEdge...] } ]  # :273-280
    }
  ],
  "blocked": [BlockReason...],                # :284
  "patient_summary": str,                     # :285
  "context_nodes": [PathNode...],             # :286
  "context_edges": [ContextEdge...],          # :287
  "unmatched_intent_symptoms": list[str]      # :288
}
```

Dataclasses serialized with `asdict`:

- `PathNode` (`reasoning/recommender.py:179-198`): `id`, `type`, `label`, `label_en: str | None`, `extras: dict | None`. `from_node` picks `label_es or label or id` as `label` (`:195`), sets `label_en` only when the English label differs (`:196`), and copies `_NODE_EXTRA_FIELDS` (`:150-176`, includes `description`, `summary`, `amount_mxn`, `store_chains`, `coverage`, `includes_estimates`, etc.) into `extras` (`:191`).
- `PathEdge` (`:201-206`): `source`, `target`, `relation`, `weight: int`.
- `Path` (`:209-213`): `score`, `nodes`, `edges`.
- `Recommendation` (`:216-226`): the recipe fields above; price fields default to `None`/`False`/`[]`.
- `BlockReason` (`:229-235`): `recipe_id`, `recipe_name`, `recipe_index`, `reason`, `blocker_node`.
- `ContextEdge` (`:238-242`): `source`, `target`, `relation` (no `weight`).

Price is spliced into each path as an extra `has_price` hop off a FoodCategory/Recipe node in `_materialize_path` (`:741-747`), so a path's `nodes` may contain a `Price` node and its `edges` a `has_price` edge in addition to the main chain. The front end filters these out of the inline chain (`web/static/js/recommend.js:59-73`).

`context_nodes`/`context_edges` come from `_extract_patient_context` (`:357-437`): the Patient node (`:389`), `has_diagnosis`/`on_treatment` edges (`:394-406`), up to 2 diagnoses' `treated_by` edges (`:409-415`), up to 2 `uses_drug` per treatment (`:419-426`), and 1 `causes_symptom` per drug (`:429-435`); nodes already on a scoring path are not duplicated (`:364-370`, `:376`).

`unmatched_intent_symptoms` is copied from `PatientView.unmatched_intent_symptoms` (`:354`).

### 6.2 Runtime graph writes: `PatientView.__post_init__` (`reasoning/unified_graph.py:467-549`)

`PatientView` is a "Read-only overlay on top of UnifiedGraph that adds a Patient node + edges derived from the user's profile. Does NOT mutate the base graph." (`:443-446`). Its overlay edges live in `extra_out`/`extra_in` (`:453-454`) added via `_add` (`:551-554`), and it is created per `recommend()` call by `inject_patient` (`:430-431`, `reasoning/recommender.py:328`).

What it adds, in order:

| Step | Node / edge | Lines |
|---|---|---|
| Patient node | `{"id": "_patient", "type": "Patient", "label": "Patient", "label_es": "Paciente", "summary", "age", "sex"}`; `PATIENT_ID = "_patient"` | `:438`, `:480-488` |
| `patient_summary` | `age · sex · diagnosis` joined by `" · "`, or `"Paciente"` | `:473-478` |
| `has_diagnosis` | Patient → each `CancerSubgroup`/`CancerGroup` matching `medical_info.diagnosis` via `resolve_clinical_label` | `:490-494` |
| `has_nutritional_risk` | Patient → `NutritionalRisk` from `classify_nutritional_risk(basic_info)` if the node exists | `:496-500` |
| `experiences_symptom` | Patient → each `Symptom` matched from `medical_info.current_symptoms + intent_symptoms` (deduped by normalized input and by target id) | `:502-519` |
| `unmatched_intent_symptoms` | intent symptoms whose normalized form matched nothing | `:520-523` |
| `on_treatment` | Patient → each `Treatment` matching `treatment_type` / `treatment_phase` | `:525-528` |
| `allergic_to` | Patient → FoodCategory via `resolve_food_name`; id also stored in `allergy_fc_ids` | `:530-535` |
| `likes` | Patient → FoodCategory; `likes_fc_ids` | `:537-542` |
| `dislikes` | Patient → FoodCategory; `dislikes_fc_ids` | `:544-549` |

`PatientView.node("_patient")` returns the synthetic node (`:563-566`); `outgoing()` concatenates base and overlay edges (`:557-558`).

---

## 7. Frontend structure

### 7.1 `web/static/index.html`

- CDN libraries, in order: cytoscape `3.30.2` (jsdelivr, `:10`), vis-network standalone UMD (unpkg, unpinned, `:11`), marked `12.0.0` (jsdelivr, `:12`).
- App modules, all `defer`, in order: `config.js`, `api.js`, `graph.js`, `kg.js`, `recommend.js`, `meta.js`, `chat.js`, `main.js` (`:15-22`; comment "order matters: config first, main last" at `:14`).
- `<header>` (`:25-32`): `<h1>`, `.sub`, `.llm-toggle` containing `#llmLabel` and checkbox `#llm`.
- `<aside>` (`:34-54`): inputs `#age`, `#weight`, `#sex` (select), `#diagnosis`, `#treatment`, `#symptoms` (textarea), `#likes`, `#dislikes`, `#allergies`; buttons `#run` (`.primary`) and `#ex2` (`.ghost`).
- `<section class="content">` (`:56-107`): `.tabs` with `.tab[data-pane]` = `chat` (active), `recs`, `graph`, `metap`, `kg` (`:57-63`); panes `#pane-chat` (`.pane.chat.active`, contains `#chatlog`, `#retrydemo` with `#retrydemo-recover`/`#retrydemo-exhaust`, `#chatbar` with `#chatinput` textarea and `#chatsend`) (`:65-77`); `#pane-recs` → `#recs` (`:79-81`); `#pane-graph` (`.pane.graph`) → `.toolbar` (`#fit`, `#showAll`), `#cy`, `#legend`, `.hint` (`:83-91`); `#pane-metap` → `#meta` (`:93-95`); `#pane-kg` (`.pane.graph`) → `.toolbar` (`#kgFit`, `#kgRecipes`, `#kgClinical`), `#cyKg`, `#legendKg`, `.hint` (`:97-106`).

### 7.2 `config.js` — the `window.NR` namespace (`web/static/js/config.js`)

- `TYPE_COLOR` (`:5-12`): Patient `#e74c3c`, Symptom `#e67e22`, ClinicalRationale `#9b59b6`, Constraint `#c79a06`, NutrientGoal `#1f9e54`, NutritionalRisk `#c0392b`, FoodCategory `#2f7fe0`, Recipe `#0fa98a`, CancerGroup `#8e44ad`, CancerSubgroup `#9b59b6`, Treatment `#138d75`, Drug `#d35400`, Supplement `#1e8449`, AssessmentParam `#6f7d8c`, FeedingRoute `#5f6f7e`, Price `#27ae60`.
- `SHAPE` (`:14-20`): Patient `star`; CancerGroup/CancerSubgroup `hexagon`; Symptom/Treatment/Drug/ClinicalRationale/NutritionalRisk `ellipse`; NutrientGoal/Constraint/Supplement/Price `diamond`; FoodCategory/Recipe `box`.
- `EMOJI` (`:21-27`): Patient 👤, CancerGroup/Subgroup 🦠, Symptom 🤢, Treatment/Drug/Supplement 💊, NutrientGoal 🎯, Constraint 📐, FoodCategory 🥗, Recipe 🍳, ClinicalRationale 🧠, NutritionalRisk ⚖️, AssessmentParam 📊, FeedingRoute 🍼, Price 💲.
- Helpers `$`, `splitList`, `colorOf` (default `#7f8c8d`), `shapeOf` (default `dot`), `emojiOf` (default 🔹), `whiteFont` (`:29-35`); `baseStyle()` cytoscape stylesheet (`:38-56`); `buildLegend(elId, typeSet, subtitle)` (`:59-65`).
- `switchToTab = (name) => document.querySelector(`.tab[data-pane="${name}"]`).click()` (`:67`).
- Exported object includes `lastResult: null` "shared by graph/recommend/chat" (`:69-74`).

### 7.3 `api.js` (`web/static/js/api.js`)

"The only module that talks to the backend" (`:1-2`). Exports `schema()` (`:4-6`), `kg(includeRecipes)` (`:8-10`), `recommend(payload)` (`:12-19`), `chatStream(payload, onEvent)` (`:45`), `retryDemoStream(scenario, onEvent)` (`:49-50`) (`:52`).

`ndjsonStream(url, payload, onEvent)` (`:23-43`): POSTs JSON, reads `resp.body.getReader()` with a `TextDecoder`, buffers text, splits on `"\n"`, trims each line, `JSON.parse`s non-empty lines and calls `onEvent(event)`; parse errors are swallowed ("ignore partial", `:40`).

### 7.4 `chat.js` (`web/static/js/chat.js`)

- State: `KEY = "nr_chat"` (`:6`); `messages`, `profile`, `busy`, `available` (`:7`).
- `md(s)` → `marked.parse(s, { gfm: true, breaks: true })` with `esc` fallback (`:12`); `esc` (`:11`).
- `save()` writes `{messages, profile}` to `localStorage["nr_chat"]` (`:14`); `load()` reads it back (`:15-18`).
- `bubble(cls, html)` appends `<div class="msg {cls}">` to `#chatlog` and scrolls (`:20-25`). Classes used: `user`, `bot`, `status`, `debug`, `debug fail`, `debug summary`, `error`.
- `recCards(data)` renders up to 5 `.reccard` elements with score badge, optional price badge, name, and `.rc-why` (path labels excluding first/last node); click → `NR.Graph.isolate(r); NR.switchToTab("graph")` (`:40-55`). `seeGraphBtn()` (`:56-60`).
- `send()` (`:64-114`): reads `profile = NR.Recommend.buildProfile().profile` from the form (`:74`), pushes the user message and saves (`:76`), creates a `status` bubble with `.dots` + `.stx` (`:78`), then handles events (`:81-108`):
  - `status` → replaces `.stx` text (`:82`)
  - `profile` → `profile = ev.profile; NR.Recommend.syncForm(profile); save()` (`:83`)
  - `recommendations` → `recs = ev.data; NR.Graph.render(ev.data)` (`:84`)
  - `debug` with `stage !== "agent_loop_summary"` → `debug`/`debug fail` bubble formatted from `ev.attempt`/`ev.ok`/`ev.error` (`:87-93`)
  - `debug` with `stage === "agent_loop_summary"` → `debug summary` bubble `🔁 x/4 step(s) · y/3 tool call(s) · stopped: <stop_reason>` (`:98-101`)
  - `message` → push assistant message, save, `bot` bubble via `md`, append `recCards` + `seeGraphBtn` if `recs` has recommendations (`:102-106`)
  - `error` → `error` bubble (`:107`)
  - any other `type` is ignored (no default branch).
  - Sends `{ messages, profile, use_llm: $("llm").checked }` via `NR.Api.chatStream` (`:111`); `finally` removes the status bubble (`:113`).
- `runRetryDemo(scenario)` (`:120-139`) — same bubble handling for `status`/`debug`/`message`/`error` via `NR.Api.retryDemoStream`.
- `setAvailable(a)` disables `#chatinput`/`#chatsend` and sets placeholder "Chat needs Bedrock credentials in .env" when false (`:146-152`).
- `init()` (`:154-165`): `load(); renderHistory()`, wires `#chatsend`, Enter-to-send, and the two retry-demo buttons. Exports `{ init, setAvailable }` (`:167`).

### 7.5 `graph.js` — reasoning graph, vis-network (`web/static/js/graph.js`)

- Library: `new vis.Network($("cy"), { nodes: new vis.DataSet(...), edges: new vis.DataSet(edges) }, options)` (`:63-64`).
- `render(data)` sets `NR.lastResult = data` and calls `renderReasoning(null)` (`:8-11`).
- `renderReasoning(focusRecipeId)` (`:13-80`): `addNode(n)` builds a vis node from a `PathNode` (`id`, `type`, `label = emojiOf(type) + " " + n.label`, `shape = shapeOf(type)`, color/font/border/shadow) (`:18-29`); `addEdge(s, t, rel)` dedupes on `s|t|rel` and builds `{from, to, label: rel, ...}` (`:30-39`). In the all-paths view it first adds `d.context_nodes`/`d.context_edges` (`:42-45`), then for each recommendation (optionally filtered to `focusRecipeId`) every `top_paths[].nodes` and `top_paths[].edges` (`:46-52`). Layout: hierarchical LR, `levelSeparation 250`, `nodeSpacing 130`, physics off (`:54-61`). Destroys the previous network before creating a new one (`:62`). Refit on `requestAnimationFrame` and window resize (`:66-70`). Click on a recipe node re-renders isolated to that recipe (`:72-77`). Legend built from node types (`:78-79`).
- `isolate(rec)`, `showAll()`, `fit()`, `onShow()` (`:82-85`); exports `{ render, isolate, showAll, fit, onShow }` (`:87`).

### 7.6 `recommend.js` (`web/static/js/recommend.js`)

- `buildProfile()` (`:7-19`) → `{ profile: {basic_info, medical_info, dietary_info}, intent_symptoms: splitList(#symptoms), use_llm }` from the aside inputs.
- `syncForm(p)` (`:22-32`) writes non-empty profile fields back into the inputs.
- `run(switchTab = true)` (`:38-49`): disables `#run`, calls `NR.Api.recommend(buildProfile())`, `renderRecs(data)`, `NR.Graph.render(data)`, optionally `switchToTab("recs")`.
- `chainHtml(nodes, edges)` (`:59-73`) renders `.chip` spans joined by `.arrow`, attaching `has_price` targets as `.branch` badges instead of chain steps.
- `renderRecs(d)` (`:75-106`) renders `.summary` (uses `d.llm_active`), `.rec` cards with `.badge`, `.badge.price`, `.name`, `.chains`, one `.path` per `top_paths` entry, and a `.blocked` section; card click → `NR.Graph.isolate(...)` + `switchToTab("graph")` (`:100-105`).
- `loadExample()` (`:108-113`) fills the "Tumor de Wilms / diarrea, falta de apetito / plátano" example.
- Exports `{ run, buildProfile, syncForm, loadExample }` (`:115`).

### 7.7 `kg.js`, `meta.js`, `main.js`

- `kg.js` (`web/static/js/kg.js`): cytoscape force-directed (`cose`) explorer (`:40-42`); fetches `NR.Api.kg(true)` once on first show (`:9-14`, `:64`); toggles recipe/clinical layers client-side (`:16-46`, `:53-62`); exports `{ onShow, fit, toggleRecipes, toggleClinical }` (`:66`).
- `meta.js` (`web/static/js/meta.js`): `render(d)` renders the meta-path templates as chips, the edge-weight table, and node inventory from the schema payload into `#meta` (`:6-36`).
- `main.js` (`web/static/js/main.js`): tab click handler toggles `.active` on `.tab`/`.pane` and calls `NR.Graph.onShow()` / `NR.KG.onShow()` for graph panes (`:7-14`); wires `#run`, `#ex2`, `#showAll`, `#fit`, `#kgFit`, `#kgRecipes`, `#kgClinical` (`:17-27`); `loadSchema()` disables the LLM toggle when `!d.llm_available`, calls `NR.Chat.setAvailable(!!d.chat_available)` and `NR.Meta.render(d)` (`:29-34`); boot = `NR.Chat.init(); loadSchema(); NR.Recommend.run(false)` (`:37-39`).

### 7.8 Key CSS (`web/static/css/styles.css`)

- Variables on `:root` (`:1-5`): `--bg #eef1f6`, `--panel #ffffff`, `--panel2 #f4f6fa`, `--line #dfe4ec`, `--text #1f2733`, `--muted #6b7686`, `--accent #2f7fe0`, `--accent2 #0fa98a`, `--shadow`.
- Layout: `main{display:flex;height:calc(100vh - 49px)}` (`:21`); `aside{width:300px;min-width:300px;...}` (`:23-24`); `section.content{flex:1;display:flex;flex-direction:column}` (`:41`); `.tabs`/`.tab`/`.tab.active` (`:42-44`); `.pane{display:none}` / `.pane.active{display:block}` (`:45-46`); `#cy,#cyKg{position:absolute;inset:0}` (`:47`).
- Recommendations: `.rec`, `.rec.sel` (`:52-55`), `.badge` / `.badge.price` (`:57-58`), `.path`, `.chip`, `.arrow`, `.branch`, `.pscore` (`:61-66`), `.blocked` (`:67-69`).
- Graph chrome: `.legend` (`:78-81`), `.toolbar` (`:82-86`), `.hint` (`:87-88`).
- Chat: `.pane.chat{flex-direction:column}` (`:94-95`), `#chatlog` (`:96`), `.msg` and variants `.msg.user`, `.msg.bot`, `.msg.info`, `.msg.status`, `.msg.error` (`:97-105`), `.dots` animation (`:110-113`), `.reccards`/`.reccard`/`.rc-why` (`:114-118`), `.seegraph` (`:119-121`), `.msg.debug` (dark monospace) and `.msg.debug.fail` (`:122-125`), `#retrydemo` (`:126-130`), `#chatbar`/`#chatinput`/`#chatsend` (`:131-135`).

There is no `.bubble` class; the chat bubble element class is `.msg` (`web/static/js/chat.js:22`, `styles.css:97`).

---

## 8. Run / tooling

- `start.sh` runs `nohup python -m web.server "$WEB_PORT" "$WEB_HOST"` in the background (`start.sh:41-42`) with defaults `WEB_PORT=39247`, `WEB_HOST=127.0.0.1` (`start.sh:10-11`), logs to `logs/web.log`, writes a PID file, and waits up to ~30 s for the `"serving on"` log line (`start.sh:47-53`). `stop.sh` kills the PID from the PID file (`stop.sh:15-23`) and falls back to freeing the port (`stop.sh:26-30`). Both use `ss -ltnp` for port detection (`start.sh:33`, `stop.sh:26`).
- `python -m web.server [port] [host]` runs in the foreground; port defaults to `WEB_PORT` env or `8000`, host to `WEB_HOST` or `127.0.0.1` (`web/server.py:98-99`); it calls `services.warm_up()` (`:102`), prints LLM/chat availability (`:103-104`), prints the `serving on` line `start.sh` waits for (`:105-106`), and runs `uvicorn.run(app, host=host, port=port, log_level="warning")` (`:107`). README documents the same two commands (`README.md:217-218`).
- Dependencies: `fastapi` and `uvicorn` are listed for the web layer (`requirements.txt:12-16`), `boto3` for Bedrock (`requirements.txt:10`); the reasoning core is stdlib-only (`requirements.txt:1-3`). README note: "The backend needs `fastapi` + `uvicorn` (web layer) and `boto3` (the LLM steps)" (`README.md:240-242`).
- Tests: a search for `test_*.py`, `*_test.py`, `tests/`, `conftest.py`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, and for the strings `pytest`/`unittest` in `.py`/`.md`/`.txt`/`.sh` files found nothing outside `.git`. There are no automated tests in the repo. (`reasoning/unified_graph.py:590-593` has a `reset_graph()` helper documented as "Useful for tests", but no tests use it.)
- `web/chat.py:491` and `:503` reference `docs/llm-harness-extension-plan.md`; no `docs/` directory existed before this document was written.

---

## 9. Gaps relevant to the demo (facts, with citations)

1. **No per-phase events.** The only events emitted during a turn are `status`, `debug`, `profile`, `recommendations`, `message`, `error`, `done` (section 2.1). Phase transitions (routing decision, model decision, tool selection, tool execution, tool result, loop-check outcome, reply composition) are not represented by distinct event types; the closest signals are free-text `status` strings at `web/chat.py:576`, `:635`, `:664`, `:684`, `:704`.
2. **`status` events are free text.** Every `status` event has only `{"type", "text"}` (`web/chat.py:576, 635, 664, 684, 704`; `web/services.py:202`). The front end replaces a single `.stx` span with the text (`web/static/js/chat.js:82`) and removes the bubble when the stream ends (`:113`).
3. **`recommendations` is emitted per tool call, for any tool.** `yield {"type": "recommendations", "data": result_json}` runs after every successful `tool.execute` regardless of `tc.name` (`web/chat.py:637-643`), so `get_reasoning_path` and `check_price` results (single-recipe envelopes, `web/chat.py:349-356`, `:392-397`, `:416-430`) arrive under the same event type as full searches. The front end overwrites `recs` and re-renders the graph on each one (`web/static/js/chat.js:84`). The event carries no tool name, tool-call id, or args.
4. **The "Searching recipes…" status is tool-agnostic.** It is yielded before `tool.execute` for every tool (`web/chat.py:635`), including `check_price`.
5. **No scripted provider for the agent loop.** `_ScriptedProvider` implements only `complete()` (`web/services.py:180-186`) and is used only by `retry_demo_stream` (`:205-211`); `_agent_loop` requires `complete_with_tools` (`web/chat.py:579`). `PROVIDER_FACTORIES` contains only `bedrock` and `deepseek` (`reasoning/llm.py:441-444`). `schema_payload().chat_available` is false without a real provider (`web/services.py:95`, `web/chat.py:326-328`), and `chat_stream` then short-circuits to an error (`web/services.py:150-153`).
6. **The `agent_loop_summary` debug event is the only loop telemetry.** It is emitted once after the loop (`web/chat.py:663`) with `iterations_used`, `max_iterations`, `tool_calls_used`, `max_tool_calls`, `stop_reason` (`:566-569`). Per-iteration decisions are logged server-side via `logger.warning` (`:595`, `:599-600`, `:618`, `:630`, `:653`, `:657`) but not streamed. Iterations ending in an unknown tool, an argument-validation error, or a tool exception emit no event (`:602-609`, `:624-633`, `:656-659`).
7. **`last_search_result` is not persisted across turns.** It lives in the per-call `context` dict (`web/chat.py:547-548`, `:642`) and is documented as "Local to this call, never stored on self" (`:543-546`); each HTTP request builds a fresh `_agent_loop` context. The `get_reasoning_path` tool description accordingly restricts itself to "THIS turn" (`web/chat.py:253-256`).
8. **`debug` read events are buffered, not live.** `respond` collects `on_attempt` callbacks into `retry_events` and yields them only after `_read` returns (`web/chat.py:689-693`).
9. **The front end ignores unknown event types.** The `on` handler in `send()` has branches only for `status`, `profile`, `recommendations`, `debug`, `message`, `error` (`web/static/js/chat.js:81-108`); any other `type` falls through silently. Also, any `debug` event whose `stage` is not `"agent_loop_summary"` is rendered as a read-retry attempt using `ev.attempt`/`ev.ok`/`ev.error` (`:87-93`).
10. **No LLM token streaming.** Both providers use blocking whole-response calls (`reasoning/llm.py:259-260`, `:292-293`, `:384-385`, `:431-432`); the `message` event carries the complete reply text (`web/chat.py:669`, `:708`).
11. **Runtime graph writes are not surfaced as events.** `PatientView.__post_init__` adds the Patient node and `has_diagnosis` / `has_nutritional_risk` / `experiences_symptom` / `on_treatment` / `allergic_to` / `likes` / `dislikes` edges per `recommend()` call (`reasoning/unified_graph.py:467-549`); only their downstream effects appear in `to_jsonable()` (`context_edges` for `has_diagnosis`/`on_treatment` at `reasoning/recommender.py:394-402`; `experiences_symptom`/`has_nutritional_risk`/`likes` only as the first edge of scoring paths per `META_PATHS` at `:105-124`; `allergic_to`/`dislikes` only via `blocked[].reason` at `:453`, `:468`).
12. **Third-party CDN hosts.** `index.html` loads vis-network from `unpkg.com` without a version pin (`web/static/index.html:11`), and cytoscape/marked from `cdn.jsdelivr.net` (`:10`, `:12`).

---

## Sources

Files read in full or in the cited ranges:

- `/Users/panda/repo/Agents/nutrition-reasoning/web/server.py`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/services.py`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/chat.py`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/tool.py`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/prompts.py` (lines 100-164)
- `/Users/panda/repo/Agents/nutrition-reasoning/reasoning/llm.py`
- `/Users/panda/repo/Agents/nutrition-reasoning/reasoning/recommender.py` (lines 100-440, 640-774; constants at 31, 76, 86)
- `/Users/panda/repo/Agents/nutrition-reasoning/reasoning/unified_graph.py` (lines 190-250, 370-594)
- `/Users/panda/repo/Agents/nutrition-reasoning/reasoning/__init__.py`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/index.html`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/config.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/api.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/chat.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/graph.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/recommend.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/kg.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/meta.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/js/main.js`
- `/Users/panda/repo/Agents/nutrition-reasoning/web/static/css/styles.css`
- `/Users/panda/repo/Agents/nutrition-reasoning/start.sh`
- `/Users/panda/repo/Agents/nutrition-reasoning/stop.sh`
- `/Users/panda/repo/Agents/nutrition-reasoning/requirements.txt`
- `/Users/panda/repo/Agents/nutrition-reasoning/.gitignore`
- `/Users/panda/repo/Agents/nutrition-reasoning/README.md` (lines 205-250)
