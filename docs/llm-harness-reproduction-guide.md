# Reproducing the LLM Harness with the DeepSeek API

## Implementation Guide

This guide defines a step-by-step assignment for reproducing the runtime LLM
harness used by the Nutrition Reasoning project, using the **DeepSeek API** as
the model provider.

The goal is to rebuild the boundary between the deterministic knowledge-graph
recommender and an external LLM. The implementation must provide model access,
structured selection, failure handling, recommender hooks, and optional chat
orchestration without allowing the model to replace the graph reasoning engine.

Treat the contracts and acceptance criteria in this document as the source of
truth. Reproduce the behavior; do not copy the current provider implementation
wholesale.

## 1. What an LLM Harness Is and Where It Exists Today

### What "LLM harness" means

An LLM API accepts messages and returns model output. By itself, that API does
not know how this application represents a patient, what a valid recipe
candidate is, when the model should be called, how its output should be parsed,
or what to do when the provider fails.

An **LLM harness** is the application-owned runtime and control layer around the
model. It turns a raw model API into a dependable component of a larger system.
In this project, the harness is responsible for:

- loading model configuration and credentials;
- translating application objects into model messages;
- invoking the DeepSeek API;
- requesting, parsing, and validating structured output;
- injecting model decisions into deterministic application logic;
- retrying transient provider failures;
- falling back safely when the model is unavailable or wrong;
- managing model-client lifetime and conversation state;
- optionally orchestrating a multi-step conversational workflow.

The harness is **not** the model itself. It is also not the clinical knowledge
graph, recipe-scoring algorithm, web UI, or shopping-tool implementation. Those
components either provide inputs to the harness or consume its outputs.

A useful mental model is:

```text
Model API        = engine
LLM harness      = controls, transmission, safety systems, and instrumentation
Application      = complete vehicle
```

### Which existing code is part of the harness

The current repository already contains a Bedrock-backed harness. This
assignment reproduces the same runtime responsibilities with DeepSeek while
keeping the deterministic recommender contract intact.

| Existing code | Classification | Harness responsibility |
|---|---|---|
| `reasoning/llm.py` | Core harness | Loads provider configuration, wraps the model client, constructs selection prompts, parses selected indices, and creates `llm_gate`/`llm_select` hooks |
| `web/chat.py` | Core harness | Implements the `read -> reason -> reply` orchestration, conversation/profile state, event sequencing, and error containment |
| `web/prompts.py` | Core harness | Defines the structured intake and grounded-response prompt contracts |
| `web/services.py` | Runtime harness boundary | Lazily creates model-enabled components, caches them, selects deterministic or LLM mode, and provides fallback behavior to the API layer |
| `reasoning/recommender.py` | Harness integration seam | Accepts `llm_gate` and `llm_select`, calls them at controlled points, limits their outputs, and falls back to deterministic ranking on failure |
| `web/server.py` | Transport boundary | Exposes `use_llm`, recommendation, and NDJSON chat routes; it should remain thin and contain no prompt or model logic |
| `kg_build/kg1_clinical/extract_kg.py` | Separate build-time LLM workflow | Uses the provider adapter for chunked PDF extraction, parsing, and validation; it is not part of this runtime reproduction assignment |
| `kg_build/kg2_recipes/enrich_recipes.py` | Separate build-time LLM workflow | Uses the provider adapter to enrich recipe records; it is not part of this runtime reproduction assignment |
| `reasoning/unified_graph.py` | Not harness | Owns graph data and patient overlays used by deterministic reasoning |
| Deterministic search/scoring in `reasoning/recommender.py` | Not harness | Generates and scores valid reasoning paths independently of the model |
| `web/static/` | Not harness | Browser UI and API client |
| `tools/` | Not harness | Recipe-action registry and shopping integration; the LLM does not autonomously call it |

Only the hook-related portions of `reasoning/recommender.py` belong to the
harness boundary. The hard filters, meta-path expansion, edge weights, recipe
grouping, and diversity scoring must remain deterministic and unchanged.

### How the current runtime harness works

The existing recommendation path is:

```text
POST /api/recommend
    -> web.services.recommend_payload()
    -> deterministic Recommender, or cached LLM-enabled Recommender
    -> hard filters + meta-path search + deterministic scoring
    -> optional llm_gate during frontier pruning
    -> optional llm_select after the deterministic candidate prefilter
    -> deterministic fallback if the hook is absent, empty, or raises
    -> JSON recommendations with complete reasoning paths
```

The existing chat path is:

```text
POST /api/chat
    -> web.services.chat_stream()
    -> ChatEngine.respond()
    -> model reads conversation into structured profile + intent
    -> Recommender produces recipes and reasoning paths when needed
    -> model writes a reply grounded in those engine-produced results
    -> NDJSON status/profile/recommendations/message/done events
```

The model therefore has two controlled roles:

1. judge an existing deterministic candidate set; and
2. read or explain information in the conversational interface.

It does not generate the authoritative recipe candidates or evidence paths.

### What will be reproduced

The reproduction changes the provider layer while preserving the application
contracts:

| Existing Bedrock-backed component | DeepSeek reproduction |
|---|---|
| `BedrockClaude` in `reasoning/llm.py` | `DeepSeekClient` in `reasoning/deepseek_llm.py` |
| `make_bedrock_hooks()` | `make_deepseek_hooks()` |
| `llm_gate` callback contract | Unchanged |
| `llm_select` callback contract | Unchanged |
| `ChatEngine` orchestration contract | Unchanged; inject `DeepSeekClient` |
| Lazy construction and fallback in `web/services.py` | Preserve behavior; switch the configured provider |

The target behavior after reproduction is:

```text
Patient profile
    |
    v
Deterministic Recommender
    |-- hard filters + meta-path search + deterministic scoring
    |-- optional DeepSeek llm_gate during frontier pruning
    `-- DeepSeek llm_select after deterministic candidate prefilter
              |
              v
        Final recommendations

Conversation
    |
    v
ChatEngine: read -> reason -> reply
    |             |          |
    |             |          `-- DeepSeekClient.complete()
    |             `-- Recommender
    `-- DeepSeekClient.complete_json()
```

For recommendation-only requests, `DeepSeekClient` is reached through
`make_deepseek_hooks()` and the existing `Recommender` hook seams. For chat, the
same client is injected into `ChatEngine`.

## 2. DeepSeek API Decisions for This Assignment

These decisions are based on the official DeepSeek API documentation checked on
**2026-07-17**.

| Decision | Assignment choice |
|---|---|
| API format | OpenAI-compatible Chat Completions |
| Base URL | `https://api.deepseek.com` |
| Authentication | `DEEPSEEK_API_KEY` |
| Python SDK | `openai` |
| Default model | `deepseek-v4-flash` |
| Optional higher-quality model | `deepseek-v4-pro` |
| Thinking mode | Explicitly disabled for this harness |
| Structured output | `response_format={"type": "json_object"}` |
| Streaming from the model | Not required for the first implementation |

Use `deepseek-v4-flash` as the default because the harness performs bounded
classification and candidate-selection tasks. Allow `deepseek-v4-pro` through
configuration for comparison experiments.

Do **not** use the legacy names `deepseek-chat` or `deepseek-reasoner`. DeepSeek
states that they will be discontinued on **2026-07-24 at 15:59 UTC**. Use the
V4 model names directly. See the official [Quick Start](https://api-docs.deepseek.com/)
and [change log](https://api-docs.deepseek.com/updates/).

DeepSeek V4 thinking mode defaults to enabled. This assignment explicitly
disables it with:

```python
extra_body={"thinking": {"type": "disabled"}}
```

This keeps latency and output behavior predictable for short JSON decisions and
allows `temperature` to retain its normal meaning. The official thinking-mode
guide notes that temperature is ignored when thinking is enabled. See
[Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/).

## 3. Scope

### Required

1. A thin DeepSeek API adapter using the OpenAI Python SDK.
2. Safe JSON-output parsing for model-selected candidate indices.
3. The final-selection hook, `llm_select`.
4. The optional frontier hook, `llm_gate`, disabled by default.
5. Integration with `Recommender` using deterministic fallback behavior.
6. Lazy runtime wiring in the web service layer.
7. Unit tests that use fake responses and never call DeepSeek.

### Extension after the runtime harness passes

8. The conversational `read -> reason -> reply` orchestration.
9. NDJSON event streaming through the web API.

### Out of scope

- changing the clinical graph, recipe graph, edge weights, or meta-paths;
- rebuilding KG1 or KG2;
- sending PDFs or images to DeepSeek;
- implementing `complete_blocks()` for the KG1 PDF extractor;
- allowing the LLM to invent recipes or reasoning paths;
- building a general-purpose autonomous agent loop;
- integrating the shopping tools under `tools/` with the LLM;
- adding another model provider before the DeepSeek implementation passes.

DeepSeek's Anthropic-compatible endpoint currently does not support `image` or
`document` message blocks. Therefore, this assignment reproduces the **runtime**
recommendation and chat harness, not the Bedrock-backed offline PDF extraction
path. See the official [Anthropic API compatibility table](https://api-docs.deepseek.com/guides/anthropic_api/).

## 4. Target Files and Reference Map

Implement the DeepSeek provider separately from the current provider adapter so
the work can be reviewed and tested without hiding unrelated changes.

| Area | Target or reference path | Purpose |
|---|---|---|
| New provider adapter | `reasoning/deepseek_llm.py` | `DeepSeekClient`, parsing, and hook factory |
| Deterministic pipeline | `reasoning/recommender.py` | Provider-neutral hook contracts and fallbacks |
| Graph view | `reasoning/unified_graph.py` | `PatientView.node()` and patient summary access |
| Runtime wiring | `web/services.py` | Lazy DeepSeek recommender and chat construction |
| Chat orchestration | `web/chat.py` | `read -> reason -> reply` and event ordering |
| Chat prompts | `web/prompts.py` | Structured intake and grounded reply prompts |
| HTTP routes | `web/server.py` | `/api/recommend` and `/api/chat` contracts |
| Existing provider reference | `reasoning/llm.py` | Behavioral reference only; do not copy provider code |
| Dependency list | `requirements.txt` | Add the `openai` package |

Do not treat `tools/` as part of the LLM harness. It is currently a separate
registry for recipe actions such as shopping.

## 5. Environment Setup

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade openai
python3 -m pip install fastapi uvicorn
```

Add `openai` to `requirements.txt` as the DeepSeek client dependency. Do not
remove `boto3` unless the mentor explicitly requests removal of the existing
provider.

Create a local `.env` only if you have been given DeepSeek API access. Never
commit this file.

```dotenv
DEEPSEEK_API_KEY=...
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-v4-flash
```

Rules:

- Never print, log, snapshot, or commit the API key.
- Environment variables already set by the shell must override `.env` values.
- Unit tests must not make live DeepSeek calls.
- Run a live smoke test only after mentor approval because it incurs cost.
- Do not place patient names, medical record numbers, or other private data in
  the optional DeepSeek `user_id` field. Omit `user_id` for this assignment.

## 6. Step 0: Establish the Deterministic Baseline

Before adding any LLM code, prove that the recommender works without an API key.

```bash
python3 - <<'PY'
from reasoning import Recommender

profile = {
    "basic_info": {"age": 6, "sex": "female", "weight": 16},
    "medical_info": {
        "diagnosis": "Leucemia",
        "treatment_type": "Quimioterapia",
        "current_symptoms": ["nauseas", "mucositis"],
    },
    "dietary_info": {
        "likes": ["arroz"],
        "dislikes": [],
        "allergies": [],
    },
}

result = Recommender().recommend(profile, intent_symptoms=["nauseas", "mucositis"])
assert result.recommendations, "deterministic recommender returned no candidates"
assert all(r.top_paths for r in result.recommendations)
print(result.recommendations[0].recipe_id)
print(result.recommendations[0].recipe_name)
PY
```

### Checkpoint

- The command runs without `.env`, `openai`, or DeepSeek access.
- At least one recommendation is returned.
- Every returned recommendation includes one or more reasoning paths.
- Record the top recipe IDs in the PR notes as the baseline.

## 7. Step 1: Define the Harness Contracts

Implement the provider boundary before writing prompts.

### DeepSeek adapter

```python
class DeepSeekClient:
    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> str:
        ...

    def complete_json(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 1024,
    ) -> str:
        ...
```

`complete()` handles ordinary text responses. `complete_json()` uses the same
Chat Completions endpoint but enables DeepSeek JSON Output.

### Recommender hooks

```python
llm_gate(patient_view, partial_paths, keep_count) -> list[PartialPath]
llm_select(patient_view, candidate_recipes, max_results) -> list[Recommendation]
```

Contract invariants:

- Hook inputs come entirely from the deterministic recommender.
- Hook outputs must be subsets of the provided input objects.
- Output length must not exceed the requested limit.
- `llm_gate` is optional and off by default.
- `llm_select` runs only after complete reasoning paths have been generated.
- An exception, malformed response, or empty response triggers deterministic
  fallback.

The current fallback contract treats an empty selected list as failure. The LLM
may return fewer than `max_results`, but returning zero causes the deterministic
top results to be used.

### Checkpoint

Write the contracts as type hints and docstrings. A reviewer should understand
the harness boundaries without reading prompt text.

## 8. Step 2: Implement Configuration Loading

In `reasoning/deepseek_llm.py`:

1. Define:
   - `DEFAULT_BASE_URL = "https://api.deepseek.com"`;
   - `DEFAULT_MODEL = "deepseek-v4-flash"`.
2. Implement a minimal root-level `.env` loader.
3. Do not overwrite keys already present in `os.environ`.
4. Read `DEEPSEEK_API_KEY` and fail clearly when it is missing.
5. Allow `DEEPSEEK_BASE_URL` and `DEEPSEEK_MODEL` overrides.
6. Reject the legacy model names `deepseek-chat` and `deepseek-reasoner` with a
   message directing the developer to `deepseek-v4-flash` or
   `deepseek-v4-pro`.

### Tests

Use `unittest.mock.patch.dict` and a temporary `.env` file to verify:

- shell values override file values;
- the default base URL and model are correct;
- configuration overrides work;
- a missing API key produces a clear error;
- legacy model names are rejected;
- no API-key value appears in error messages.

### Checkpoint

All configuration tests run offline and produce no secret material.

## 9. Step 3: Implement the DeepSeek Client

Use the OpenAI-compatible SDK. Import it lazily inside `DeepSeekClient.__init__`
so importing the deterministic `reasoning` package still works when the SDK is
not installed:

```python
def __init__(self, ...):
    from openai import OpenAI

    self._client = OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=60.0,
        max_retries=0,
    )
```

The assignment uses application-controlled retries so retry behavior can be
tested explicitly.

For `complete()`:

1. Build `messages` with an optional system message and one user message.
2. Call `client.chat.completions.create()`.
3. Pass the configured model, messages, `max_tokens`, and `temperature`.
4. Explicitly disable thinking mode:

   ```python
   extra_body={"thinking": {"type": "disabled"}}
   ```

5. Do not enable SDK streaming in the first implementation.
6. Return `response.choices[0].message.content` or an empty string.
7. Do not return or log `reasoning_content`.

For `complete_json()`:

1. Use the same request construction.
2. Set `temperature=0.0`.
3. Add:

   ```python
   response_format={"type": "json_object"}
   ```

4. Ensure the prompt contains the word **JSON** and an example of the expected
   object.
5. Use a sufficient `max_tokens` value so the JSON is not truncated.

DeepSeek notes that JSON Output may occasionally return empty content. Treat an
empty response as a normal harness failure and allow the recommender to fall
back deterministically. See [JSON Output](https://api-docs.deepseek.com/guides/json_mode/).

### Retry policy

Retry at most three total attempts, with short capped exponential backoff and
jitter, for:

- connection errors and timeouts;
- HTTP 429;
- HTTP 500;
- HTTP 503.

Do not retry:

- HTTP 400: invalid request format;
- HTTP 401: invalid API key;
- HTTP 402: insufficient balance;
- HTTP 422: invalid parameters.

After retry exhaustion, raise the provider error. The hook or service boundary
will convert it into deterministic fallback. This matches the official
[DeepSeek error guidance](https://api-docs.deepseek.com/quick_start/error_codes/).

### Offline tests

Inject or attach a fake OpenAI-compatible client. Do not mock the entire
`DeepSeekClient`; test the adapter's request construction.

Verify:

- default model and base URL;
- optional system message ordering;
- caller-provided temperature and token limit;
- `thinking.type` is always `disabled`;
- `response_format` appears only in JSON calls;
- text and JSON content extraction;
- empty content;
- retry for 429, 500, 503, timeout, and connection failure;
- no retry for 400, 401, 402, and 422;
- retry exhaustion raises.

### Checkpoint

Adapter tests prove the exact request contract without contacting DeepSeek.

## 10. Step 4: Parse Model Selections Safely

Use `complete_json()` for selection requests. The expected model response is:

```json
{"keep": [0, 3, 1]}
```

The parser must still defend against imperfect responses. It must:

1. parse the JSON object;
2. read the `keep` list;
3. tolerate a bare JSON list as a fallback;
4. find a JSON object when the model adds surrounding prose;
5. extract integer-like values if JSON parsing fails;
6. remove duplicates while preserving order;
7. remove negative and out-of-range indices;
8. never evaluate model-generated code.

### Required parser cases

| Input | Candidate count | Expected output |
|---|---:|---|
| `{"keep": [2, 0]}` | 3 | `[2, 0]` |
| fenced JSON containing `{"keep": [1]}` | 3 | `[1]` |
| `keep 2, then 0` | 3 | `[2, 0]` |
| `{"keep": [1, 1, 9, -1]}` | 3 | `[1]` |
| `{"keep": []}` | 3 | `[]` |
| empty string | 3 | `[]` |

### Checkpoint

All parser tests are deterministic and require no graph or API client.

## 11. Step 5: Implement `llm_select`

`llm_select` is the primary LLM decision point.

For every deterministic candidate, the prompt must include:

- its candidate index;
- recipe name;
- deterministic score;
- every supplied top reasoning chain;
- node labels and node types in path order;
- the patient summary;
- the maximum number of results to keep.

The prompt must explicitly state that DeepSeek is judging existing reasoning,
not creating new reasoning. Require a JSON object in exactly this shape:

```json
{"keep": [2, 0]}
```

After parsing:

1. cap the selected indices to `max_results`;
2. map indices back to the original `Recommendation` objects;
3. preserve the model-selected order;
4. never construct a new recommendation from model text.

### Offline test with a fake DeepSeek response

Configure the fake client to return `{"keep": [2, 0]}`. Verify that:

- output objects are candidates 2 and 0 in that order;
- the prompt contains every candidate and its complete paths;
- candidate 1 is absent from the result;
- output length respects the limit;
- the request enables JSON Output and disables thinking.

### Checkpoint

`llm_select` can reorder or remove deterministic candidates, but cannot invent
new candidates or alter their reasoning paths.

## 12. Step 6: Integrate Final Selection into `Recommender`

Add or preserve optional `llm_gate` and `llm_select` constructor arguments in
`Recommender`. Keep the recommender provider-neutral.

The recommendation sequence must remain:

1. inject the patient into the graph;
2. compute hard blocks;
3. enumerate valid meta-paths;
4. group and score paths by recipe;
5. keep the deterministic top-N prefilter;
6. call `llm_select` on that prefilter;
7. return at most the configured final count.

The final-selection wrapper must catch hook exceptions. Use deterministic top
results when:

- no hook is configured;
- the hook raises;
- the hook returns an empty list.

### Required tests

1. **No hook:** result matches the deterministic baseline.
2. **Valid hook:** selected candidate order is respected.
3. **Exception:** result falls back to deterministic ordering.
4. **Empty list:** result falls back to deterministic ordering.
5. **Too many results:** result is capped to `top_k_recipes`.

### Checkpoint

Removing `DEEPSEEK_API_KEY` must never prevent
`Recommender().recommend()` from working.

## 13. Step 7: Implement the Optional `llm_gate`

`llm_gate` operates on incomplete beam-search paths. It is an experiment, not
the default behavior.

The gate prompt should include, for every partial path:

- candidate index;
- current deterministic path score;
- node labels and types reached so far;
- the number of paths to retain.

Use `complete_json()` and map returned indices back to the original partial-path
objects.

The factory behavior must be:

```python
gate, judge = make_deepseek_hooks()
assert gate is None
assert judge is not None

gate, judge = make_deepseek_hooks(use_gate=True)
assert gate is not None
assert judge is not None
```

When the gate is absent, raises, or returns an empty list, prune by deterministic
path score.

### Checkpoint

- The default execution makes no DeepSeek call during beam expansion.
- Enabling `use_gate=True` affects only frontier pruning.
- Hard blocks still run before a recipe can be accepted.

## 14. Step 8: Build the DeepSeek Hook Factory

Implement:

```python
make_deepseek_hooks(
    model: str | None = None,
    base_url: str | None = None,
    use_gate: bool = False,
)
```

It must:

1. construct one shared `DeepSeekClient` instance;
2. return `(None, None)` if client construction fails;
3. return the final judge by default;
4. return both gate and judge only when `use_gate=True`;
5. keep prompt construction and parsing inside the hook boundary.

This factory is the seam between DeepSeek-specific code and the
provider-neutral `Recommender` callback contract.

### Checkpoint

A fake `DeepSeekClient` can be substituted in tests, and construction failure
returns `(None, None)` without breaking deterministic recommendations.

## 15. Step 9: Wire the Runtime Service

In `web/services.py`, keep separate cached instances for:

- the always-available deterministic recommender;
- the optional DeepSeek-enabled recommender.

Construct the DeepSeek recommender lazily. Attempt initialization once, then
reuse the result. Do not create an API client on every request.

When `use_llm=False`, always use the deterministic recommender. When
`use_llm=True`, use the DeepSeek-enabled recommender if available; otherwise
fall back to the deterministic recommender.

The API response must include `llm_active` so the caller can distinguish:

- “the user requested DeepSeek judgment and it ran”; and
- “the user requested it, but deterministic fallback ran.”

### Checkpoint

Test all four combinations of `use_llm` and client availability. The response
must always contain recommendations when the deterministic baseline does.

## 16. Step 10: Add the Chat Extension

Complete this step only after Steps 0-9 pass.

Construct `ChatEngine` with a `DeepSeekClient` and one injected recommender
function. Keep its public generator contract:

```python
respond(messages, profile, use_llm_judge=False) -> Iterator[dict]
```

Each turn follows three stages.

### Stage A: Read

Use `complete_json()` to convert the conversation into:

- an updated structured patient profile;
- intent: `recommend` or `general`;
- symptoms relevant to the current recommendation request.

Require JSON and merge new information into the known profile without dropping
existing facts.

### Stage B: Reason

For `recommend` intent, call the deterministic recommender through the injected
function. Pass `use_llm_judge` through only to final candidate judgment.

The chat model must not generate the recommendation list itself.

### Stage C: Reply

For recommendation turns, give DeepSeek only the engine-selected recipes and
their reasoning paths. Ask it to explain those results without adding new
medical claims.

For general turns, answer from the conversation and patient summary without
calling the recommender.

Use ordinary `complete()` for the final user-facing reply.

### Conversation state

The DeepSeek Chat Completions API is stateless. The application must send the
relevant conversation history with each request. See the official
[Multi-round Conversation guide](https://api-docs.deepseek.com/guides/multi_round_chat/).

Because this assignment disables thinking mode and does not use model tool
calls, store only `role` and `content`. Do not persist or replay
`reasoning_content`.

### Event order

A recommendation turn must emit:

```text
status: reading
profile
status: searching recipes
recommendations
status: writing
message
done
```

A general turn must emit:

```text
status: reading
profile
status: thinking
message
done
```

On any exception, emit `error` followed by `done`; do not crash the stream.

Keep prompt templates in `web/prompts.py`, separate from orchestration code.

### Required tests

Use a queue-based fake DeepSeek client so each call returns a predetermined
response.

Test:

1. profile extraction and merge;
2. general intent without a recommender call;
3. recommendation intent with one recommender call;
4. grounded reply prompt containing the selected paths;
5. exact event ordering;
6. provider exception converted to `error`, then `done`;
7. no API key or client available.

## 17. Step 11: Expose the Web API

Keep HTTP routing thin.

- `POST /api/recommend` returns a JSON recommendation payload.
- `POST /api/chat` streams one JSON object per line.
- Use media type `application/x-ndjson` for chat.
- Business logic remains in `web/services.py` and `web/chat.py`.

The first implementation does not need DeepSeek token streaming. The web API
still emits NDJSON stage events as `ChatEngine` progresses.

Run the local server:

```bash
./start.sh
```

Check deterministic recommendations:

```bash
curl -sS -X POST http://127.0.0.1:39247/api/recommend \
  -H 'Content-Type: application/json' \
  -d '{
    "profile": {
      "basic_info": {"age": 6, "sex": "female", "weight": 16},
      "medical_info": {
        "diagnosis": "Leucemia",
        "treatment_type": "Quimioterapia",
        "current_symptoms": ["nauseas", "mucositis"]
      },
      "dietary_info": {"likes": ["arroz"], "dislikes": [], "allergies": []}
    },
    "intent_symptoms": ["nauseas", "mucositis"],
    "use_llm": false
  }'
```

With approved DeepSeek credentials, check streaming chat:

```bash
curl -N -X POST http://127.0.0.1:39247/api/chat \
  -H 'Content-Type: application/json' \
  -d '{
    "messages": [
      {
        "role": "user",
        "content": "My six-year-old has leukemia, nausea, and mucositis. What can she eat?"
      }
    ],
    "profile": {},
    "use_llm": true
  }'
```

Stop the server when finished:

```bash
./stop.sh
```

### Checkpoint

The deterministic endpoint works without credentials. The chat endpoint either
streams valid events with credentials or returns a clear unavailable/error event
without taking down the server.

## 18. Test Plan

Use the standard library `unittest` unless the mentor approves another test
dependency.

Recommended files:

```text
tests/
  test_deepseek_config.py
  test_deepseek_adapter.py
  test_llm_selection_parser.py
  test_recommender_llm_hooks.py
  test_chat_harness.py
```

Run:

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q reasoning web
bash -n start.sh stop.sh
```

### Acceptance matrix

| Scenario | Expected behavior |
|---|---|
| No `DEEPSEEK_API_KEY` | Deterministic recommender still works |
| DeepSeek client construction fails | Hook factory returns `(None, None)` |
| Valid `llm_select` JSON | Returned candidates follow selected indices and order |
| Empty JSON content | Deterministic final selection is used |
| Malformed selection response | Deterministic final selection is used |
| Provider call raises | Deterministic final selection is used |
| HTTP 429, 500, or 503 | Adapter retries, then succeeds or raises |
| HTTP 400, 401, 402, or 422 | Adapter does not retry |
| Selection contains duplicates | Duplicates are removed |
| Selection contains invalid indices | Invalid indices are ignored |
| `use_gate=False` | No LLM frontier gate is installed |
| `use_gate=True` | Gate is installed; failure falls back to score pruning |
| `use_llm=False` at the API | Deterministic recommender is used |
| Chat recommendation intent | Emits profile, engine recommendations, grounded reply, and done |
| Chat general intent | Does not call the recommender |

## 19. Live DeepSeek Smoke Test

Run this only after all fake-client tests pass and a mentor approves the cost.

First verify the provider directly without printing the API key:

```bash
curl -sS https://api.deepseek.com/chat/completions \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer ${DEEPSEEK_API_KEY}" \
  -d '{
    "model": "deepseek-v4-flash",
    "messages": [
      {"role": "user", "content": "Reply with exactly: harness-ok"}
    ],
    "thinking": {"type": "disabled"},
    "max_tokens": 16,
    "stream": false
  }'
```

Then verify the application:

1. one short `DeepSeekClient.complete()` call succeeds;
2. one recommendation request with `use_llm=True` reports
   `llm_active=true`;
3. the selected recipes remain a subset of the deterministic prefilter;
4. logs contain no API key or full sensitive patient data;
5. the account has sufficient balance and the test stays within the approved
   token budget.

Do not use a live call as a substitute for unit tests. Live tests are slower,
cost money, and can fail because of authentication, balance, rate limiting, or
provider availability.

DeepSeek documents HTTP 429 for concurrency/rate limits and publishes current
limits per model. See [Rate Limit and Isolation](https://api-docs.deepseek.com/quick_start/rate_limit/).

## 20. Deliverables

Submit:

1. `reasoning/deepseek_llm.py` containing the adapter, parser, and hook factory;
2. provider-neutral `Recommender` hook integration with deterministic fallback;
3. lazy DeepSeek wiring in `web/services.py`;
4. `openai` in `requirements.txt`;
5. offline unit tests for configuration, requests, retries, parsing, hooks, and
   failure cases;
6. the chat extension and tests, if assigned;
7. a short PR summary containing:
   - architecture implemented;
   - test commands and results;
   - whether a live DeepSeek smoke test was run;
   - model and base URL used;
   - known limitations.

Do not submit:

- `.env` or credentials;
- API response dumps containing patient information;
- generated logs or PID files;
- rebuilt graph data unrelated to the assignment;
- changes to recommendation weights or clinical rules;
- broad formatting changes outside the harness.

## 21. Suggested Commit Sequence

1. `Add DeepSeek adapter and offline request tests`
2. `Add safe JSON selection parsing and DeepSeek hook factory`
3. `Integrate LLM hooks with deterministic recommender fallback`
4. `Wire lazy DeepSeek recommender in web services`
5. `Add DeepSeek chat harness and NDJSON tests` — extension only
6. `Document verification results and provider limitations`

Keep commits small enough that each one can be reviewed and reverted
independently.

## 22. Final Review Checklist

Before requesting review, confirm:

- [ ] The deterministic recommender works with no `.env` and no `openai` package.
- [ ] Unit tests make no network calls.
- [ ] The default model is `deepseek-v4-flash`.
- [ ] The legacy `deepseek-chat` and `deepseek-reasoner` names are not used.
- [ ] Every request explicitly disables thinking mode.
- [ ] JSON requests use `response_format={"type": "json_object"}` and mention
      JSON in the prompt.
- [ ] Transient provider failures are retried with a strict attempt limit.
- [ ] Authentication, balance, and invalid-request errors are not retried.
- [ ] The LLM can only select from deterministic candidates.
- [ ] Complete reasoning paths are included in the final-judge prompt.
- [ ] `llm_gate` is off by default.
- [ ] Hook errors and empty results fall back deterministically.
- [ ] The service does not construct a DeepSeek client for every request.
- [ ] Chat uses the recommender instead of asking DeepSeek to invent recipes.
- [ ] Chat events are emitted in the documented order.
- [ ] No API keys or sensitive patient content are logged.
- [ ] `python3 -m unittest discover -s tests -v` passes.
- [ ] `python3 -m compileall -q reasoning web` passes.
- [ ] `bash -n start.sh stop.sh` passes.
- [ ] The PR contains no unrelated data or formatting changes.

## Definition of Done

The reproduction is complete when the project behaves correctly across these
three modes:

1. **Deterministic mode:** no model, SDK, or credentials are required.
2. **DeepSeek judgment mode:** DeepSeek judges only deterministic candidates
   with complete reasoning paths, and all provider failures fall back safely.
3. **Chat mode:** DeepSeek extracts intent and writes the response, while the
   deterministic recommender remains the source of recipe decisions and
   evidence.

## Official DeepSeek References

- [Your First API Call](https://api-docs.deepseek.com/)
- [Models and Pricing](https://api-docs.deepseek.com/quick_start/pricing/)
- [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/)
- [JSON Output](https://api-docs.deepseek.com/guides/json_mode/)
- [Multi-round Conversation](https://api-docs.deepseek.com/guides/multi_round_chat/)
- [Error Codes](https://api-docs.deepseek.com/quick_start/error_codes/)
- [Rate Limit and Isolation](https://api-docs.deepseek.com/quick_start/rate_limit/)
- [Anthropic API Compatibility](https://api-docs.deepseek.com/guides/anthropic_api/)
- [Change Log](https://api-docs.deepseek.com/updates/)
