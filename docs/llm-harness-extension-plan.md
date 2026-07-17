# Extending the Existing LLM Harness with DeepSeek

## Purpose

This document is a high-level learning and implementation plan for extending
the Nutrition Reasoning project's existing LLM harness. The goal is to add the
missing provider, reliability, and verification capabilities around the code
that already exists.

The project should **not** build a second harness in parallel. The current
Bedrock-backed implementation is the starting point, and DeepSeek should be
added behind the same application contracts.

## 1. What an LLM Harness Is

An LLM API only turns model input into model output. An LLM harness is the
application-owned layer that makes that model useful and dependable inside a
larger system.

A typical harness is responsible for:

- provider configuration and model access;
- prompt and context construction;
- output parsing and validation;
- orchestration of one or more model calls;
- integration with application logic through controlled interfaces;
- retries, timeouts, error handling, and safe fallback behavior;
- client lifecycle and state management;
- logging, metrics, tests, and evaluation.

Not every harness needs autonomous tools, long-term memory, or an agent loop.
In this project, the model has a deliberately narrow role: it reviews
generated recommendation candidates and supports the chat experience through
an application-controlled recommender tool interface. It does not replace the
knowledge graph or the recommendation algorithm.

## 2. The Harness That Already Exists

The current implementation uses fixed, single-turn orchestration rather than
an agent loop. The model extracts an intent, `ChatEngine` chooses either a
direct-reply branch or a recommender-tool branch, and the turn terminates after
a message or an error event. Neither branch returns to an earlier step.

### Current harness flow

```mermaid
flowchart TD
    QUESTION["User asks a question"]
    PROFILE["Known user profile<br/>+ chat history"]

    ASSEMBLE["Prompt assembly"]
    PARSE["Parse model output<br/>merge profile + normalize intent"]
    ROUTE{"Application routes on intent"}
    GENERAL_PROMPT["Build general-reply prompt<br/>profile summary + conversation"]
    RECOMMEND_PROMPT["Build grounded-reply prompt<br/>question + patient summary + results"]
    RETURN["Return the final answer"]

    subgraph LLM_API["LLM API"]
        INTAKE_LLM["Extract profile + intent<br/>with provider retry"]
        GENERAL_LLM["Draft a direct answer"]
        GROUNDED_LLM["Draft a grounded answer"]
    end

    subgraph TOOLSET["Toolset"]
        RECOMMEND_TOOL["recommend_fn<br/>profile + symptoms"]
        RECOMMENDER["Recommendation system + KG<br/>generate grounded suggestions"]
        RESULT["Recommendations<br/>+ reasoning paths"]
    end

    RESPONSE["User receives the answer<br/>and the turn ends"]

    QUESTION --> ASSEMBLE
    PROFILE --> ASSEMBLE
    ASSEMBLE --> INTAKE_LLM --> PARSE --> ROUTE
    ROUTE -->|"general (default)"| GENERAL_PROMPT --> GENERAL_LLM --> RETURN
    ROUTE -->|recommend| RECOMMEND_TOOL --> RECOMMENDER --> RESULT --> RECOMMEND_PROMPT --> GROUNDED_LLM --> RETURN
    RETURN --> RESPONSE
```

### Concept-to-code map

Each Mermaid flow node maps to exactly one row below. `LLM API` and `Toolset`
are grouping boundaries rather than flow nodes.

| Diagram node | Current implementation |
|---|---|
| `QUESTION` — User asks a question | `ChatRequest.messages` in [web/server.py](../web/server.py); `ChatEngine.respond()` validates and reads the final user message in [web/chat.py](../web/chat.py) |
| `PROFILE` — Known user profile + chat history | `ChatRequest.profile` and `ChatRequest.messages` in [web/server.py](../web/server.py); `_conversation_text()` renders the last 12 turns in [web/chat.py](../web/chat.py) |
| `ASSEMBLE` — Prompt assembly | `ChatEngine._read()` combines `PROFILE_INTENT_PROMPT`, the profile JSON, and the conversation text in [web/chat.py](../web/chat.py) and [web/prompts.py](../web/prompts.py) |
| `INTAKE_LLM` — Extract profile + intent with provider retry | `ChatEngine._read()` in [web/chat.py](../web/chat.py) calls `BedrockClaude.complete()`; Botocore retry configuration lives in [reasoning/llm.py](../reasoning/llm.py) |
| `PARSE` — Parse model output, merge profile, and normalize intent | `_extract_json()`, `_merge_profile()`, and `ChatEngine._read()` in [web/chat.py](../web/chat.py) |
| `ROUTE` — Application routes on intent | The `recommend` conditional and default `general` branch in `ChatEngine.respond()` in [web/chat.py](../web/chat.py) |
| `GENERAL_PROMPT` — Build general-reply prompt | `ChatEngine._reply_general()` in [web/chat.py](../web/chat.py) formats `GENERAL_REPLY_PROMPT` from [web/prompts.py](../web/prompts.py) |
| `GENERAL_LLM` — Draft a direct answer | `ChatEngine._reply_general()` in [web/chat.py](../web/chat.py) calls `BedrockClaude.complete()` in [reasoning/llm.py](../reasoning/llm.py) |
| `RECOMMEND_TOOL` — `recommend_fn(profile, symptoms)` | The injected callback is called by `ChatEngine.respond()` in [web/chat.py](../web/chat.py) and provided by `_chat_recommend()` in [web/services.py](../web/services.py) |
| `RECOMMENDER` — Recommendation system + KG | `Recommender.recommend()` in [reasoning/recommender.py](../reasoning/recommender.py) uses `UnifiedGraph` from [reasoning/unified_graph.py](../reasoning/unified_graph.py) |
| `RESULT` — Recommendations + reasoning paths | `RecommendResult.to_jsonable()` in [reasoning/recommender.py](../reasoning/recommender.py) serializes ranked recipes and `top_paths`; `ChatEngine.respond()` in [web/chat.py](../web/chat.py) emits the recommendation event |
| `RECOMMEND_PROMPT` — Build grounded-reply prompt | `ChatEngine._reply_recommend()` in [web/chat.py](../web/chat.py) combines the user question, patient summary, and `_format_recommendations()` output with `RECOMMEND_REPLY_PROMPT` from [web/prompts.py](../web/prompts.py) |
| `GROUNDED_LLM` — Draft a grounded answer | `ChatEngine._reply_recommend()` in [web/chat.py](../web/chat.py) calls `BedrockClaude.complete()` in [reasoning/llm.py](../reasoning/llm.py) |
| `RETURN` — Return the final answer | `ChatEngine.respond()` in [web/chat.py](../web/chat.py) emits `message` followed by `done`, or `error` followed by `done` |
| `RESPONSE` — User receives the answer and the turn ends | `chat_stream()` in [web/services.py](../web/services.py) serializes events as NDJSON; `POST /api/chat` returns the `StreamingResponse` in [web/server.py](../web/server.py) |

## 3. What Is Missing

The current harness already provides the core application behavior. The main
gaps are provider portability, structured-output recovery, and iterative tool
orchestration.

### Required gaps

1. **Provider-neutral model access**

   Define one provider interface and one runtime selection point so the harness
   can adapt to different model providers without changing its prompts,
   parsing, routing, or tool logic. Keep Bedrock behind this interface and add
   DeepSeek as the first example of a new provider adapter.

2. **Retry after structured-output parsing failure**

   Add an application-level retry when a model response cannot be parsed or
   fails schema validation. The retry should include the parse error and the
   expected output contract, use a small maximum-attempt limit, and fall back
   safely after the limit is exhausted. This is separate from provider retries
   for transient request failures.

3. **Bounded agent loop and stopping policy**

   Extend the current fixed single-turn flow into an explicit agent loop. After
   each model response or tool result, the model should review the accumulated
   state and return one structured action: `call_tool` with validated arguments
   or `final_answer`. A tool result is appended to the state and sent back to
   the model for the next decision; `final_answer` exits the loop.

   The harness must also enforce a stopping policy: maximum iterations and tool
   calls, a time or token budget, detection of repeated identical calls or no
   progress, and bounded handling of invalid actions or tool failures. Reaching
   a limit should produce a controlled fallback answer or error rather than an
   unbounded loop.

### Follow-up improvements

- consistent timeout and retry configuration;
- structured logging of provider, model, latency, and fallback events;
- token and cost measurement where the provider exposes usage;
- clearer validation of structured chat intake;
- a small regression evaluation set for recommendation selection and chat;
- provider health checks and live smoke tests kept separate from unit tests.
