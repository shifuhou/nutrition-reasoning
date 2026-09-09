# Plan 01 — Harness demo UI: three panels + live agent-loop animation

Date: 2026-09-09 · Branch: `demo` · Status: **Completed 2026-09-09** (all 10 steps; see "Implementation notes" at the end)

Research: [docs/research/agent-loop-demo-ui-2026-09-09.md](../research/agent-loop-demo-ui-2026-09-09.md)

---

## Spec

### Goal / problem statement

The repo exists to teach and demo an LLM agent harness (agent loop, native tool-calling, tool registry, KG-backed tools). The current web UI is organised around the *reasoning engine* (recommendations, graph, meta-paths, KG explorer); the harness itself is invisible except for one debug line per turn and two retry-demo buttons.

We want a presentation-grade demo page that **shows the harness working, automatically, as a chat turn runs**: a diagram of the agent loop whose active stage is lit with a continuous marquee, tool-call cards appearing as the model constructs them, and an animation of the tool interacting with the knowledge graph. Audience: the presentation outline "general harness → specific nutrition recommendations" (agent loop → tool-calling design → recommendation tool).

### Scope

**In scope**

1. A **phase-event protocol** on the existing NDJSON chat stream, emitted at the *entry* of each agent-loop stage, without changing the loop's control flow.
2. A **scripted tool-calling provider** so the demo runs without Bedrock/DeepSeek credentials and replays deterministic scenarios (happy path, follow-up, price, and a stopping-policy trigger).
3. A **`/api/tools` endpoint** exposing the tool registry (neutral dict + both provider wire formats) for the "tool schema design" segment.
4. A **new demo page** (`/demo`) with three panels: left = patient profile, middle = chat with tool-call cards, right = agent-loop diagram (SVG, state-driven marquee) plus a compact reasoning graph that animates tool ↔ graph interaction.
5. Small bug fixes met along the way (tool-agnostic "Searching recipes…" status; `recommendations` event carrying no tool identity).
6. A first automated test asserting the event sequence for each scripted scenario.

**Out of scope (non-goals)**

- Restructuring `ChatEngine._agent_loop`, its budgets, stop policy, or `history` handling (user constraint: keep the loop structure; only bug fixes allowed).
- Token-level streaming from Bedrock/DeepSeek (both are whole-response calls today; see research §5.4).
- Redesigning the recommendation engine, price model, or KG build.
- Removing or restyling the existing `/` UI. It stays as is, plus one "Demo" link in its header that opens `/demo`.
- Mobile layout.

### Requirements / behavior

Backend

- R1. When `respond()` finishes `_read`, it emits `{"type":"phase","phase":"routing","intent":..,"intent_symptoms":[..]}` before branching.
- R2. At the top of every agent-loop iteration, before `complete_with_tools`, it emits `{"type":"phase","phase":"decision","iteration":n}`.
- R3. When the model returns a tool call, it emits `{"type":"phase","phase":"tool_call","iteration":n,"call_id":id,"tool":name,"args":{..}}` before any lookup/budget check.
- R4. Immediately before `tool.execute`, it emits `{"type":"phase","phase":"tool_exec","call_id":id,"tool":name}`.
- R5. After execute (success or failure) it emits `{"type":"phase","phase":"tool_result","call_id":id,"tool":name,"ok":bool,"summary":str|null,"error":str|null}`. Arg-validation failures and unknown tools also emit a `tool_result` with `ok:false` so no iteration is silent.
- R6. At every loop exit or continue decision it emits `{"type":"phase","phase":"loop_check","iteration":n,"continue":bool,"stop_reason":str|null}`; `stop_reason` uses the existing seven values plus `"final_answer"`.
- R7. Before composing the reply it emits `{"type":"phase","phase":"respond","mode":"recommend"|"general","grounded":bool}`.
- R8. The `recommendations` event gains `"tool"` and `"call_id"` keys; its `data` shape is unchanged.
- R9. The pre-execute `status` text is tool-specific (bug fix), e.g. "Searching recipes…" for `search_and_score`, "Looking up reasoning…", "Checking price…".
- R10. `ChatRequest` accepts an optional `scenario` string. When set, `chat_stream` runs a `ChatEngine` backed by a scripted provider for that scenario; the real provider is not needed. The scripted provider implements both `complete()` and `complete_with_tools()` and sleeps a configurable ~1–2 s per model call to mimic latency.
- R11. `GET /api/tools` returns `[{"neutral":{..},"anthropic":{..},"openai":{..}}]` for every registered tool, using the existing converters in `reasoning/llm.py`.
- R12. `schema_payload()` adds `demo_scenarios: [names]` so the page can offer them even when `chat_available` is false.
- R13. All existing events, their keys, and their order are preserved; the current `/` UI keeps working unchanged apart from a new header link to `/demo`.
- R13a. **Cross-turn tool memory (user decision 2026-09-09).** The last successful `search_and_score` result is kept per chat session so `get_reasoning_path`/`check_price` can answer a follow-up turn without re-searching. Mechanism: the client echoes it back — the `recommendations` event's `data` is stored by the frontend and sent as `ChatRequest.last_search_result` on the next turn; `_agent_loop` seeds `context["last_search_result"]` from it. No server-side session state, and the loop's control flow is unchanged (one extra key in the initial `context` dict). The `get_reasoning_path` tool description drops the "THIS turn" wording accordingly.

Frontend (`/demo`)

- R14. Three-column layout: profile (left, reusing the existing form fields/ids so `buildProfile`/`syncForm` work), chat (middle), harness view (right: loop diagram top, mini reasoning graph bottom).
- R15. The loop diagram has nodes: **Read/Route → Decision → Tool call → Tool exec ↔ Graph → Loop check → Respond**, with a back-edge Loop check → Decision. The node matching the current phase runs a continuous marquee (animated `stroke-dashoffset` on its outline) until the next phase event arrives; visited nodes are solid; unvisited are dim. No artificial minimum dwell time.
- R16. The `loop_check` event lights the "continue" or "stop" branch arrow; a stop shows the `stop_reason` label on the node.
- R17. Each `tool_call` creates a card in the chat column: tool name, pretty-printed args; `tool_result` fills in the summary or error and a ✓/✗ badge; the card stays in the transcript.
- R18. During `tool_exec` the Tool→Graph link animates (flowing dash). On `tool_result` for `search_and_score`, the mini graph renders `data.top_paths` and lights the path nodes/edges in order Patient → … → Recipe (staggered CSS/vis updates). For `get_reasoning_path`/`check_price` it highlights only the single recipe's path or its `has_price` branch.
- R19. The patient overlay (Patient node + `experiences_symptom`/`likes`/`dislikes`/`has_diagnosis` edges) is drawn first in the mini graph when a search result arrives, labelled "profile injected", so "adding nodes/edges" is visible.
- R20. A scenario picker (from `demo_scenarios`) plus "Live LLM" option (enabled only when `chat_available`). Selecting a scenario pre-fills the chat input with that scenario's canonical user message.
- R21. Unknown event types are ignored (forward-compatible), and the existing `debug` read-retry bubbles still render.

### Acceptance criteria

- AC1. `pytest tests/test_agent_loop_events.py` passes: for each scripted scenario the ordered list of `phase` values matches the expected sequence, e.g. happy path = `routing, decision, tool_call, tool_exec, tool_result, loop_check(continue), decision, loop_check(stop:final_answer), respond`.
- AC2. The same test asserts every pre-existing event type still appears in the same relative order as documented in research §2.4.
- AC3. With no `.env`, `GET /demo` loads, the scenario picker lists ≥4 scenarios, and running "happy" animates all seven diagram stages and ends with a bot message and recommendation cards.
- AC4. Running the "repeated call" scenario ends the loop with `stop_reason: repeated_call` shown on the Loop-check node and still produces a grounded reply.
- AC5. Running the "price" scenario shows a `check_price` card and highlights the recipe's `has_price` branch in the mini graph without a `search_and_score` call.
- AC6. With a real provider configured, "Live LLM" mode drives the same animation from real events (manual check).
- AC7. `GET /api/tools` returns three tools, each with `neutral`, `anthropic`, `openai` keys; `anthropic.input_schema` equals `neutral.input_schema`; `openai.function.parameters` equals it too.
- AC8. The legacy `/` page behaves exactly as before (manual smoke: chat, recommend, graph tabs) and shows a "Demo" link in the header that opens `/demo`.
- AC8a. Scripted scenario `followup2` (two turns: search in turn 1, `get_reasoning_path` alone in turn 2 with `last_search_result` echoed back) produces phases `routing, decision, tool_call, tool_exec, tool_result(ok), loop_check, decision, loop_check(stop:final_answer), respond` in turn 2 — no `search_and_score` call.
- AC9. No changes to `reasoning/` except none; `git diff main -- reasoning/` is empty (converters are reused, not modified). `_agent_loop` diff contains only added `yield` lines, the status-text fix, and the `recommendations` key additions.
- AC10. All new code comments, docs, and UI strings are in English (UI may keep Spanish patient-facing content where it already exists).

### Constraints & assumptions

- Python 3.9 compatibility is required on this machine (`from __future__ import annotations` already used; keep it in new modules).
- No new pip dependencies for the app. `pytest` is added as a dev dependency (first test in the repo).
- Front end stays vanilla JS + the existing CDN libs (vis-network for the mini graph, marked for markdown). One new CSS file; no bundler.
- Animation is **state-driven**: the frontend keeps a single `currentPhase`; the marquee runs while in that state. Event arrival, not timers, changes state.
- The LLM call that constructs tool-call arguments *is* the Decision stage, so that node naturally stays lit for the whole model latency.
- Scripted scenarios use the real `Recommender`/graph for tool execution; only the model is fake, mirroring the existing retry demo's approach.
- `ChatEngine` is a shared singleton; the scripted engine is created per request (cheap: it only wraps the shared recommender) so scenarios never leak state.

### Open questions

- ~~OQ1~~ Decided: `/` stays the home page; its header gets a "Demo" link to `/demo`.
- ~~OQ2~~ Decided: cross-turn memory of the last search result is in scope (R13a), implemented by client echo rather than server sessions.
- ~~OQ3~~ Decided: keep both `repeat` and `budget` scenarios.
- OQ4. Pin the vis-network CDN version on the demo page (currently unpinned on `/`)?

---

## Research summary

Full notes: [docs/research/agent-loop-demo-ui-2026-09-09.md](../research/agent-loop-demo-ui-2026-09-09.md). Key findings that shape this plan:

- The chat path already streams NDJSON; `respond()` forwards every non-`message` event from `_agent_loop` verbatim (`web/chat.py:696-702`) and `chat_stream` serialises events unchanged (`web/services.py:154-155`). New event types need no transport work.
- Exact insertion points for phase-entry yields exist between statements in generator functions (research §3.2): routing after `web/chat.py:694`; decision beside `:576`; tool_call after `:598`; tool_exec beside `:635`; tool_result between `:638` and `:643`; loop_check at the six `break`s (`:573, :583, :594, :612, :617, :652`) and two `continue`s (`:607, :631`) plus the exception path `:657`; respond beside `:664` and `:704`.
- Only seven event types exist today (`status, debug, profile, recommendations, message, error, done`); `recommendations` fires for every tool with no tool identity (`web/chat.py:637-643`); iterations hitting unknown tool / bad args / tool exception emit nothing (`:602-609, :624-633, :656-659`).
- `_ScriptedProvider` (`web/services.py:180-186`) implements only `complete()`, so it cannot drive the loop; a tool-calling scripted provider is new work but follows the same pattern.
- Providers are whole-response (`invoke_model`, `urlopen`), so per-token streaming is not available (research §5.4).
- Payload shape for the graph is stable: `top_paths[].nodes[]` (`id,type,label,label_en,extras`) and `edges[]` (`source,target,relation,weight`); `context_nodes/edges` carry the patient overlay (`reasoning/recommender.py:261-289`, §6).
- `PatientView.__post_init__` performs the runtime "graph writes" (`_patient` node, `experiences_symptom`, `likes`, `dislikes`, …) (`reasoning/unified_graph.py:467-549`); they surface only via `context_edges` and the first edge of each path, which is enough for R19 without touching `reasoning/`.
- Front end: `NR` namespace in `config.js` (colours/shapes/emoji, `switchToTab`), `api.js` `ndjsonStream`, `chat.js` event switch ignores unknown types (`web/static/js/chat.js:81-108`), `graph.js` builds a vis-network from `top_paths` (`web/static/js/graph.js:13-80`). Bubble class is `.msg`, not `.bubble`.
- No tests exist in the repo; `reset_graph()` in `reasoning/unified_graph.py:590-593` is available for test isolation.

---

## Implementation steps

Ordered so each step is verifiable on its own. Spec references in brackets.

### Step 1 — Phase-event protocol in the backend [R1–R9, R13, AC2, AC9]

Files: `web/chat.py`

1. Add a tiny helper at module level, `_phase(name, **fields) -> Event`, returning `{"type": "phase", "phase": name, **fields}`.
2. In `respond()`, after the `profile` yield (`:694`), yield `_phase("routing", intent=read["intent"], intent_symptoms=read["intent_symptoms"])`.
3. In `_agent_loop`:
   - beside the "Thinking (step N)…" status (`:576`): `yield _phase("decision", iteration=iteration)`;
   - after `tc = turn.tool_call` (`:598`): `yield _phase("tool_call", iteration=iteration, call_id=tc.id, tool=tc.name, args=tc.input or {})`;
   - unknown-tool branch (`:602-609`): before `continue`, yield `tool_result` with `ok=False, error=...` then `loop_check(continue=True)`;
   - budget/repeat breaks (`:612`, `:617`): yield `loop_check(continue=False, stop_reason=...)` before `break`;
   - arg-validation branch (`:624-633`): yield `tool_result(ok=False, error=arg_error)` then `loop_check(continue=True)` before `continue`;
   - replace the fixed "Searching recipes…" status (`:635`) with a per-tool text from a small dict `_TOOL_STATUS = {"search_and_score": ..., "get_reasoning_path": ..., "check_price": ...}` and yield `_phase("tool_exec", call_id=tc.id, tool=tc.name)`;
   - after `last_result_json = result_json` (`:638`): add `"tool": tc.name, "call_id": tc.id` to the `recommendations` event, then yield `tool_result(ok=True, summary=summary)` (compute `summary` first; it is already computed at `:649`, move that one line up — no behaviour change since it is pure);
   - no-progress break (`:652`): `loop_check(continue=False, stop_reason="no_progress")`;
   - after the success path's `seen_result_summaries.add` (`:655`): `loop_check(continue=True)`;
   - exception path (`:656-659`): `tool_result(ok=False, error=str(e))` then `loop_check(continue=True)`;
   - `final_answer` break (`:594`): `loop_check(continue=False, stop_reason="final_answer")`;
   - `time_budget` (`:573`) and `provider_error` (`:583`) breaks: `loop_check(continue=False, stop_reason=...)`;
   - `max_iterations` (loop falls through): after the `for`, if `stop_reason == "max_iterations"` yield `loop_check(iteration=self._MAX_AGENT_ITERATIONS, continue=False, stop_reason="max_iterations")`;
   - beside "Writing the reasoning…" (`:664`): `yield _phase("respond", mode="recommend", grounded=last_result_json is not None)`.
4. In `respond()`'s general branch beside "Thinking…" (`:704`): `yield _phase("respond", mode="general", grounded=False)`.
5. Update the `_agent_loop` docstring's "Yields" paragraph to list the new events; keep everything else.
6. [R13a] Add an optional `last_search_result: dict | None = None` parameter to `respond()` and `_agent_loop()`; when given, seed `context["last_search_result"]` with it at the point the context dict is built (`:547-548`). Update the `get_reasoning_path` tool description (`:253-256`) and the worked example in `prompts.AGENT_LOOP_SYSTEM_PROMPT` to say "from this or an earlier turn".

Verification: run a live turn if credentials exist, else rely on Step 2's test.

### Step 2 — Scripted tool-calling provider + scenarios [R10, R12, AC1, AC3–AC5]

Files: `web/scripted.py` (new), `web/services.py`, `web/server.py`

1. Create `web/scripted.py` with `ScriptedToolProvider(scenario: Scenario, latency_s: float = 1.5)` implementing the `LLMProvider` protocol:
   - `complete(prompt, **kw)`: pops the next canned text reply — used by `_read` (returns the scenario's profile+intent JSON) and by `_reply_recommend`/`_reply_general` (returns the canned final answer, or a generic grounded template built from the prompt's recipe list);
   - `complete_with_tools(system, history, tools, **kw)`: pops the next `ToolTurn` from the scenario's script (either `ToolTurn(role="assistant", tool_call=ToolCall(id, name, input))` or a plain-text `ToolTurn`); sleeps `latency_s` first so the Decision node visibly stays lit;
   - never raises for exhausted scripts: returns a plain-text turn (which the loop treats as `final_answer`).
2. Define `SCENARIOS: dict[str, Scenario]` with `user_message`, `read_json`, `tool_turns`, `final_reply`:
   - `happy`: search_and_score(["náuseas"]) → text;
   - `followup`: search_and_score(["náuseas"]) → get_reasoning_path(recipe_id of the first result — resolve dynamically by inspecting the last `tool_result` turn in `history`, since ids come from the real recommender) → text;
   - `price`: check_price("puré de manzana") → text (no search);
   - `repeat`: search_and_score(["náuseas"]) twice with identical args → loop stops with `repeated_call`;
   - `budget`: four distinct search_and_score calls → `tool_call_budget`;
   - `bad_args`: get_reasoning_path with no `recipe_id` → validation error → then search → text (shows the error path);
   - `followup2`: a two-turn script — turn 1 = `happy`; turn 2 (client echoes `last_search_result`) = get_reasoning_path(first recipe id) → text, with no search.
3. `services.py`: `chat_stream(messages, profile, use_llm, scenario=None)`; when `scenario` is set, build `ChatEngine(ScriptedToolProvider(SCENARIOS[scenario]), _chat_recommend)` per request and bypass the `chat_available` short-circuit. Add `demo_scenarios: list(SCENARIOS)` to `schema_payload()`.
4. `server.py`: `ChatRequest.scenario: str | None = None` and `ChatRequest.last_search_result: dict | None = None`; pass both through `chat_stream` to `engine.respond(...)`.
5. Reuse the existing `_ScriptedProvider` idea but do **not** remove it; the retry demo stays as is.

### Step 3 — `/api/tools` endpoint [R11, AC7]

Files: `web/services.py`, `web/server.py`

1. `services.tools_payload()` → for each `chat_engine().tools` (or a scripted engine when unavailable) return `{"neutral": md.to_neutral_dict(), "anthropic": _neutral_tool_to_anthropic(d), "openai": _neutral_tool_to_openai(d)}` importing the two private converters from `reasoning/llm.py` (they are module-level functions; importing them adds no change to `reasoning/`).
2. `server.py`: `GET /api/tools`.

### Step 4 — Tests [AC1, AC2, AC7]

Files: `tests/test_agent_loop_events.py` (new), `tests/conftest.py` (new), `requirements.txt` (add `pytest` under a "dev" comment)

1. `conftest.py`: call `reasoning.unified_graph.reset_graph()` per session; build one `ChatEngine` per scenario with `latency_s=0`.
2. For each scenario: collect `list(engine.respond(messages, profile))`, extract `[e["phase"] (+continue/stop_reason)]` and compare to the expected sequence; assert the legacy event order (`status` read → `profile` → … → `message` → `done`).
3. Test `tools_payload()` shape (AC7).

### Step 5 — Demo page skeleton + three-panel layout [R14, R20, R21, AC8]

Files: `web/static/demo.html` (new), `web/static/css/demo.css` (new), `web/static/js/demo/main.js` (new), `web/server.py` (`GET /demo`), `web/static/index.html` (header link)

0. `index.html`: add `<a class="navlink" href="/demo">🎬 Demo</a>` in the header next to the LLM toggle (and a matching "← Home" link on `demo.html`). No other change to the legacy page.

1. `demo.html` loads the same CDN libs plus `config.js`, `api.js`, `recommend.js` (for `buildProfile`/`syncForm`; it tolerates missing `#run` by guarding `main.js`-only wiring — `recommend.js` itself only touches ids inside its functions), then the new `js/demo/*.js`.
2. Layout: CSS grid `300px | 1fr | 520px`; left panel copies the aside form markup (same ids); middle = `#chatlog` + `#chatbar` + scenario picker; right = `#loop` (SVG) over `#minigraph`.
3. `api.js`: `chatStream(payload, onEvent)` already posts the whole payload; add `scenario` to the payload from the picker. No change to `ndjsonStream`.
4. `main.js` (demo): load schema → populate scenario picker (`demo_scenarios`), enable "Live LLM" only when `chat_available`; wire send; dispatch every event to `Loop.on(ev)`, `Cards.on(ev)`, `MiniGraph.on(ev)`, `ChatPanel.on(ev)`.
5. [R13a] `chatpanel.js` keeps `lastSearchResult` (set from the `recommendations` event when `ev.tool === "search_and_score"`, persisted in localStorage with the transcript) and includes it in the next `chatStream` payload as `last_search_result`; cleared when the transcript is cleared. The legacy `chat.js` gets the same three lines so `/` benefits too.

### Step 6 — Loop diagram with state-driven marquee [R15, R16]

Files: `web/static/js/demo/loop.js`, `web/static/css/demo.css`

1. Inline SVG with seven nodes (`route, decision, tool_call, tool_exec, graph, loop_check, respond`) and arrows, including the back-edge `loop_check → decision` and the side link `tool_exec ↔ graph`.
2. `setPhase(name, meta)`: remove `.active` from all, add `.visited` to the previous, add `.active` to the new node; `.active` outline uses `stroke-dasharray` + infinite `stroke-dashoffset` keyframes (the marquee). `.visited` solid, default dim.
3. Mapping: `routing→route`, `decision→decision`, `tool_call→tool_call`, `tool_exec→tool_exec` (+ `.flow` class on the graph link), `tool_result→tool_exec` (remove `.flow`, flash nothing — just update the result badge), `loop_check→loop_check` (light `continue` or `stop` arrow, set label to `stop_reason`), `respond→respond`, `done`/`error` → clear `.active`.
4. Reset on each new user message.

### Step 7 — Tool-call cards in the chat column [R17]

Files: `web/static/js/demo/cards.js`, `web/static/js/demo/chatpanel.js`

1. `chatpanel.js`: port `bubble`, `md`, `esc`, history save/load (`localStorage` key `nr_demo_chat` to avoid clashing with `/`), `recCards`, and the `debug` read-retry rendering from `chat.js`; treat `status` as the existing dots bubble.
2. `cards.js`: on `tool_call` append `.toolcard` (name, `<pre>` args, spinner); on `tool_result` fill summary/error and badge; keep cards in `#chatlog` in order with messages.

### Step 8 — Mini reasoning graph + tool ↔ graph animation [R18, R19]

Files: `web/static/js/demo/minigraph.js`

1. Build on `graph.js`'s node/edge construction (copy the `addNode`/`addEdge` helpers rather than importing the module, since `graph.js` binds to `#cy`). Smaller `levelSeparation`/`nodeSpacing`; physics off.
2. On `recommendations` (any tool): render the payload. Then stagger: first add `context_nodes/edges` + the Patient node's first-hop edges tagged "profile injected" (R19), then for each `top_paths[0]` of the top 3 recipes light nodes in order with ~150 ms steps using `DataSet.update` on colour/border.
3. On `tool_exec`: add `.flow` to the loop diagram's graph link (owned by `loop.js`; expose `Loop.setGraphFlow(bool)`).
4. For `check_price` results: highlight only the recipe node and its `has_price` edge/Price node.

### Step 9 — Docs [AC10]

Files: `README.md`, `docs/plans/01-…` (mark status)

1. README: new "Harness demo (`/demo`)" section: what the panels show, the phase-event protocol table, scenarios, `scenario` request field, `/api/tools`.
2. Keep all text English.

### Step 10 — Manual acceptance pass [AC3–AC6, AC8]

1. Start with `python -m web.server` (no `.env`) → run every scenario on `/demo`, check AC3–AC5.
2. Smoke-test `/` (AC8).
3. If credentials are available, run one live turn in "Live LLM" mode (AC6).

---

## Files to create / modify

| Action | Path | Purpose |
|---|---|---|
| modify | `web/chat.py` | phase-entry yields, per-tool status text, `tool`/`call_id` on `recommendations` |
| new | `web/scripted.py` | `ScriptedToolProvider` + `SCENARIOS` |
| modify | `web/services.py` | `chat_stream(scenario=)`, `demo_scenarios`, `tools_payload()` |
| modify | `web/server.py` | `ChatRequest.scenario`, `GET /api/tools`, `GET /demo` |
| new | `web/static/demo.html` | three-panel page |
| new | `web/static/css/demo.css` | grid layout, marquee keyframes, cards |
| new | `web/static/js/demo/main.js` | boot, scenario picker, event fan-out |
| new | `web/static/js/demo/loop.js` | SVG loop diagram, `setPhase`, graph-link flow |
| new | `web/static/js/demo/cards.js` | tool-call cards |
| new | `web/static/js/demo/chatpanel.js` | bubbles, history, rec cards |
| new | `web/static/js/demo/minigraph.js` | vis-network mini graph + staggered highlight |
| modify | `web/static/index.html` | "Demo" link in the header |
| modify | `web/static/js/chat.js` | echo `last_search_result` on the next turn (three lines) |
| modify | `web/prompts.py` | `get_reasoning_path` worked example wording ("this or an earlier turn") |
| modify | `web/static/js/api.js` | none required (payload passthrough); only if a helper is convenient |
| new | `tests/conftest.py`, `tests/test_agent_loop_events.py` | event-sequence + tools payload tests |
| modify | `requirements.txt` | `pytest` (dev) |
| modify | `README.md` | demo section |

Untouched: everything under `reasoning/`, `kg_build/`, the legacy `/` page and its JS.

---

## Risks and assumptions

- **Loop-structure constraint.** Every backend change in `_agent_loop` is an added `yield`, a status string, two extra dict keys on `recommendations`, or one seeded key in the initial `context` dict (R13a). Moving the `summary = _format_recommendations(...)` line above the `recommendations` yield is the only reordering; it is a pure function so behaviour is identical. AC9 makes this checkable with `git diff`.
- **Scripted `followup` scenario depends on real recipe ids.** Resolved by reading the previous `tool_result` text in `history` (it contains `recipe_id: …`) rather than hard-coding ids; if parsing fails the scenario degrades to a validation error, which is itself a demonstrable path.
- **Marquee readability with fast phases.** `tool_exec`/`tool_result` last milliseconds when the tool is deterministic; that is acceptable because the next `decision` phase lights immediately and the graph highlight persists. No timers are added (user decision).
- **Live mode variability.** Real models may choose different tools or stop early; the animation is driven purely by events so it stays correct, but the presenter should rehearse with scripted scenarios.
- **Two pages share `recommend.js`.** It references element ids lazily, so loading it on `/demo` without `#run` is safe as long as `main.js` (legacy) is not loaded there.
- **CDN dependence.** Same as today; OQ4 covers pinning.
- **Client-echoed `last_search_result`.** The payload is a few KB per turn and is treated as untrusted input: `_exec_get_reasoning_path`/`_exec_check_price` already only read `recommendations[]` fields defensively with `.get`, so a malformed echo degrades to a tool error, not a crash.
- **Python 3.9.** New modules must keep `from __future__ import annotations`; avoid `match` statements and `X | Y` at runtime.

---

## Implementation notes (2026-09-09)

Steps: [x] 1 phase events · [x] 2 scripted provider + scenarios · [x] 3 `/api/tools` · [x] 4 tests (15, all green under hash seeds 0–7) · [x] 5 `/demo` page + header link · [x] 6 loop diagram · [x] 7 tool cards · [x] 8 mini graph · [x] 9 README · [x] 10 manual pass (scenarios happy, repeat, followup2 cross-turn, price, bad_args, budget verified in the browser; AC6 live mode not run — no credentials on this machine).

Deliberate deviations from the spec, found during implementation or review:

- **R12** — `demo_scenarios` is `[{name, title, user_message}]`, not `[names]`, because R20 needs the title and canonical message.
- **R13a / AC8a** — `get_reasoning_path` also matches a case-insensitive fragment of the recipe *name* (shared helper `_find_in_last_search`, also used by `check_price`). Required, not optional: the loop's history only contains the current user message, so on a follow-up turn the model knows the name the caregiver used, never the id. The `followup2` scenario passes `recipe_id: "atole"`.
- **R14** — right column is 560px (spec said 520) and has a third panel, "Registered tools", rendering `/api/tools` in all three formats; that is the consumer R11 was written for.
- **R17** — a card whose call the stopping policy refused (budget / repeated call) is closed with the stop reason instead of staying pending.
- **`budget` scenario** — uses `náuseas → diarrea → estreñimiento → (vómito refused)`. `mucositis` was dropped: with `náuseas` already in the profile its top-5 can tie with the first search and trip `no_progress` first. The tie depends on the Python hash seed — `reasoning/`'s beam search is not fully deterministic across processes (pre-existing, out of scope, left untouched per AC9).
- **Scripted `use_llm`** — forced off for scripted runs; the LLM judge is a real-model hook.
- **`.claude/launch.json`** was created for the in-app preview and points at a temporary venv; not for commit.
