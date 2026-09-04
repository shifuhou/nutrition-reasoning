"""Chat orchestration for the nutrition reasoning demo.

One turn of the conversation flows through three steps, borrowed from the larger
nutrition chatbot but trimmed to the essentials:

    1. read   -- an LLM call turns the running conversation into a structured
                 patient profile and an intent ("recommend" or "general")
    2. reason -- for a "recommend" intent, the deterministic meta-path engine
                 produces ranked recipes with their reasoning paths
    3. reply  -- a second LLM call writes a warm, grounded natural-language
                 answer (for "recommend", grounded in the reasoning chains)

``ChatEngine.respond()`` is a generator of small JSON-serializable events, so
the web server can stream them to the browser as NDJSON (one event per line)
and the UI can render progress, the updated profile, the recommendations (which
also light up the reasoning graph), and finally the assistant's message.

The engine needs the Bedrock Claude client for the two LLM calls; without it
(no credentials) chat is disabled and the deterministic tabs are used instead.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, Iterator

from reasoning.llm import (
    StructuredOutputError,
    complete_structured,
    validate_agent_action,
)

from . import prompts

logger = logging.getLogger(__name__)

# A conversation is a list of {"role": "user"|"assistant", "content": str}.
Message = dict
Event = dict

_EMPTY_PROFILE = {
    "basic_info": {"age": "", "sex": "", "weight": ""},
    "medical_info": {"diagnosis": "", "treatment_type": "", "current_symptoms": []},
    "dietary_info": {"likes": [], "dislikes": [], "allergies": []},
}


def _validate_read(parsed: dict) -> dict:
    """Schema check for the step-1 profile/intent contract (see
    prompts.PROFILE_INTENT_PROMPT). Raises ValueError with a message the model
    can act on when retried."""
    if not isinstance(parsed, dict):
        raise ValueError("expected a single JSON object")
    if parsed.get("intent") not in ("recommend", "general"):
        raise ValueError('"intent" must be exactly "recommend" or "general"')
    if "profile" in parsed and not isinstance(parsed["profile"], dict):
        raise ValueError('"profile" must be a JSON object')
    if "intent_symptoms" in parsed and not isinstance(parsed["intent_symptoms"], list):
        raise ValueError('"intent_symptoms" must be a JSON array')
    return parsed


def _merge_profile(base: dict, incoming: dict) -> dict:
    """Deep-merge the model's profile into the known one, never dropping a value
    the caregiver already provided."""
    out = json.loads(json.dumps(base or _EMPTY_PROFILE))  # deep copy
    for section, fields in (incoming or {}).items():
        if section not in out or not isinstance(fields, dict):
            continue
        for key, val in fields.items():
            if key not in out[section]:
                continue
            if isinstance(out[section][key], list):
                merged = list(out[section][key])
                for item in (val or []):
                    if item and item not in merged:
                        merged.append(item)
                out[section][key] = merged
            elif val:  # scalar: overwrite only with a non-empty value
                out[section][key] = val
    return out


def _conversation_text(messages: list[Message], limit: int = 12) -> str:
    """Render the last ``limit`` turns as a plain transcript for the prompts."""
    lines = []
    for m in messages[-limit:]:
        who = "Caregiver" if m.get("role") == "user" else "Assistant"
        lines.append(f"{who}: {m.get('content', '').strip()}")
    return "\n".join(lines)


def _format_recommendations(result_json: dict, limit: int = 5) -> str:
    """One line per recipe with its best reasoning chain and price, for the reply prompt."""
    lines = []
    for r in result_json.get("recommendations", [])[:limit]:
        chain = ""
        paths = r.get("top_paths") or []
        if paths:
            chain = " -> ".join(n["label"] for n in paths[0].get("nodes", []))
        price = f", ~${r['price_mxn']:.2f} MXN" if r.get("price_mxn") is not None else ""
        lines.append(f"- {r['recipe_name']} (score {r['score']}{price}): {chain}")
    return "\n".join(lines) or "(none)"


@dataclass
class Tool:
    """One entry in the agent loop's tool registry (see ``ChatEngine.tools``).

    ``fn(args, profile, use_llm_judge)`` is called with the model's own
    ``call_tool`` arguments plus the turn's ambient context (profile and the
    LLM-judge flag aren't something the model should have to pass itself —
    they're already known). ``describe`` is shown to the model in the
    agent-loop prompt so it knows this tool exists and how to call it.
    """
    fn: Callable
    describe: str


class ChatEngine:
    """Turns a conversation into a streamed reply + recommendations.

    Parameters
    ----------
    provider:
        An ``reasoning.llm.LLMProvider`` (``BedrockClaude``, ``DeepSeekClient``,
        ...), or ``None`` if unavailable. The engine is written only against
        the ``complete()`` contract, never against a specific provider's SDK.
    recommend_fn:
        Callable ``(profile, intent_symptoms, use_llm) -> RecommendResult``.
        Wrapped below as the agent loop's one registered tool — a name the
        model can ask for by name via ``AgentAction(kind="call_tool", ...)``,
        rather than something ``respond()`` calls unconditionally.
    """

    # Stopping policy for _agent_loop() (gap 3): bounds on iterations and tool
    # calls so a confused model can never turn one turn into an unbounded
    # loop -- reaching either falls back to a controlled answer instead.
    _MAX_AGENT_ITERATIONS = 4
    _MAX_TOOL_CALLS = 3
    _MAX_AGENT_SECONDS = 20  # wall-clock budget for the whole loop (deng-dev
                              # plan item 3: "a time or token budget")

    def __init__(self, provider, recommend_fn: Callable):
        self.provider = provider
        self.recommend_fn = recommend_fn
        self.tools: dict[str, Tool] = {
            "recommend": Tool(
                fn=lambda args, profile, use_llm_judge: recommend_fn(
                    profile, (args or {}).get("intent_symptoms") or [], use_llm_judge),
                describe=(
                    'recommend(intent_symptoms: list[str]) -> ranked recipes with reasoning paths. '
                    "Searches the clinical knowledge graph for food/recipe suggestions grounded in "
                    "the patient's profile and these symptoms."
                ),
            ),
        }

    @property
    def available(self) -> bool:
        return self.provider is not None

    # -- the three steps ----------------------------------------------------
    def _read(self, messages: list[Message], profile: dict,
             on_attempt: Callable[[int, str | None], None] | None = None) -> dict:
        """Step 1: structured profile + intent from the conversation.

        Uses complete_structured() so a malformed/invalid model reply gets
        retried (with the parse/validation error fed back to the model) up to
        a small attempt limit, instead of silently degrading to an empty
        profile update on the very first hiccup. ``on_attempt`` (optional) is
        forwarded straight through, so a caller can surface each retry live
        (see ``respond()``'s "debug" events).
        """
        known = json.dumps(profile or _EMPTY_PROFILE, ensure_ascii=False)
        conversation = _conversation_text(messages)

        def build_prompt(attempt: int, prior_error: str | None) -> str:
            base = prompts.PROFILE_INTENT_PROMPT.format(
                profile_json=known, conversation=conversation)
            if prior_error is None:
                return base
            return (
                f"{base}\n\nYour previous reply could not be used: {prior_error}\n"
                "Reply again with ONLY the JSON object matching the exact shape "
                "above — no markdown fences, no commentary."
            )

        try:
            data = complete_structured(
                self.provider, build_prompt, _validate_read,
                max_attempts=3, on_attempt=on_attempt, max_tokens=900,
            )
        except StructuredOutputError as e:
            logger.warning(f"profile/intent extraction gave up this turn: {e}")
            data = {}

        merged = _merge_profile(profile, data.get("profile") or {})
        intent = "recommend" if data.get("intent") == "recommend" else "general"
        symptoms = data.get("intent_symptoms") or []
        return {"profile": merged, "intent": intent, "intent_symptoms": symptoms}

    def _reply_general(self, messages: list[Message], patient_summary: str) -> str:
        prompt = prompts.GENERAL_REPLY_PROMPT.format(
            patient_summary=patient_summary or "unknown",
            conversation=_conversation_text(messages),
        )
        return self.provider.complete(prompt, temperature=0.4, max_tokens=600).strip()

    def _reply_recommend(self, user_message: str, patient_summary: str,
                         result_json: dict) -> str:
        prompt = prompts.RECOMMEND_REPLY_PROMPT.format(
            patient_summary=patient_summary or "unknown",
            user_message=user_message,
            recommendations=_format_recommendations(result_json),
        )
        return self.provider.complete(prompt, temperature=0.4, max_tokens=700).strip()

    def _describe_tools(self) -> str:
        return "\n".join(f"- {t.describe}" for t in self.tools.values()) or "(none)"

    @staticmethod
    def _render_transcript(transcript: list[dict]) -> str:
        if not transcript:
            return "(nothing yet)"
        lines = []
        for step in transcript:
            args = json.dumps(step["args"], ensure_ascii=False)
            lines.append(f'- called {step["tool"]}({args}) -> {step["summary"]}')
        return "\n".join(lines)

    def _agent_loop(self, messages: list[Message], profile: dict,
                    use_llm_judge: bool) -> Iterator[Event]:
        """Bounded tool-calling loop for a "recommend" turn (gap 3 of
        ``docs/llm-harness-extension-plan.md``): after each decision or tool
        result the model reviews the accumulated transcript and returns one
        ``AgentAction`` -- ``call_tool`` (validated against ``self.tools``) or
        ``final_answer``. A tool result is appended to the transcript and fed
        back for the next decision; ``final_answer`` exits the loop.

        Stopping policy, enforced here rather than trusted to the model (see
        ``docs/llm-harness-extension-plan.md`` item 3 on ``deng-dev``: "maximum
        iterations and tool calls, a time or token budget, detection of
        repeated identical calls or no progress, and bounded handling of
        invalid actions or tool failures"):
          - at most ``_MAX_AGENT_ITERATIONS`` decisions total;
          - at most ``_MAX_TOOL_CALLS`` tool calls (successful or not);
          - at most ``_MAX_AGENT_SECONDS`` wall-clock, checked before each
            decision -- the "time ... budget" half of that sentence; nothing
            here measures tokens, so this is the harness's chosen half of
            "time or token budget";
          - a repeated identical (tool, args) call ends the loop early -- no
            new information would come of retrying it;
          - so does a tool call whose result is a byte-for-byte repeat of an
            earlier one even with *different* args -- "no progress" is about
            the outcome, not just the input;
          - a tool that raises is recorded as a failed call, still counts
            against the budget, and never crashes the turn;
          - a decision that fails structured-output validation on every
            ``complete_structured`` attempt ends the loop early.
        Exhausting the budget without a ``final_answer`` falls back to a
        grounded reply from the last successful tool result, or a plain
        conversational reply if no tool ever succeeded.

        Yields the same event shapes ``respond()`` already emits
        (status/debug/recommendations) plus a final ``message`` event that
        ``respond()`` pulls the reply text out of -- everything else is
        forwarded to the client as-is.
        """
        user_message = messages[-1]["content"]
        patient_summary = self._patient_summary(profile)
        transcript: list[dict] = []
        tool_calls_made = 0
        seen_calls: set[tuple] = set()
        seen_result_summaries: set[str] = set()
        last_result_json: dict | None = None
        deadline = time.monotonic() + self._MAX_AGENT_SECONDS

        for iteration in range(1, self._MAX_AGENT_ITERATIONS + 1):
            if time.monotonic() >= deadline:
                logger.warning("agent loop hit its time budget; falling back")
                break
            yield {"type": "status", "text": f"Thinking (step {iteration})…"}

            def build_prompt(attempt: int, prior_error: str | None) -> str:
                base = prompts.AGENT_LOOP_PROMPT.format(
                    patient_summary=patient_summary or "unknown",
                    user_message=user_message,
                    tools=self._describe_tools(),
                    transcript=self._render_transcript(transcript),
                )
                if prior_error is None:
                    return base
                return (
                    f"{base}\n\nYour previous reply could not be used: {prior_error}\n"
                    "Reply again with ONLY one JSON object matching one of the two shapes above."
                )

            retry_events: list[Event] = []
            try:
                action = complete_structured(
                    self.provider, build_prompt,
                    lambda p: validate_agent_action(p, set(self.tools)),
                    max_attempts=3, max_tokens=600,
                    on_attempt=lambda attempt, error: retry_events.append(
                        {"type": "debug", "stage": "agent_loop", "iteration": iteration,
                         "attempt": attempt, "ok": error is None, "error": error}),
                )
            except StructuredOutputError as e:
                yield from retry_events
                logger.warning(f"agent loop gave up on a decision: {e}")
                break
            yield from retry_events

            if action.kind == "final_answer":
                yield {"type": "message", "text": action.text}
                return

            # call_tool
            if tool_calls_made >= self._MAX_TOOL_CALLS:
                logger.warning("agent loop hit its tool-call budget; falling back")
                break
            call_key = (action.tool, json.dumps(action.args, sort_keys=True))
            if call_key in seen_calls:
                logger.warning(f"agent loop repeated {action.tool}({action.args}); falling back")
                break
            seen_calls.add(call_key)

            yield {"type": "status", "text": "Searching recipes over the knowledge graph…"}
            tool = self.tools[action.tool]
            tool_calls_made += 1
            try:
                result = tool.fn(action.args, profile, use_llm_judge)
                result_json = result.to_jsonable()
                last_result_json = result_json
                yield {"type": "recommendations", "data": result_json}
                summary = _format_recommendations(result_json)
                transcript.append({"tool": action.tool, "args": action.args, "summary": summary})
                if summary in seen_result_summaries:
                    logger.warning("agent loop made no progress (repeat result); falling back")
                    break
                seen_result_summaries.add(summary)
            except Exception as e:
                logger.warning(f"tool '{action.tool}' failed: {e}")
                transcript.append({"tool": action.tool, "args": action.args,
                                    "summary": f"tool error: {e}"})

        # Budget exhausted, or a decision failed outright -- controlled
        # fallback, never an unbounded loop or a crash.
        yield {"type": "status", "text": "Writing the reasoning…"}
        if last_result_json is not None:
            text = self._reply_recommend(user_message, patient_summary, last_result_json)
        else:
            text = self._reply_general(messages, patient_summary)
        yield {"type": "message", "text": text}

    # -- public entry point -------------------------------------------------
    def respond(self, messages: list[Message], profile: dict,
                use_llm_judge: bool = False) -> Iterator[Event]:
        """Yield NDJSON-ready events for one assistant turn."""
        if not self.available:
            yield {"type": "error", "text": "Chat needs Bedrock credentials (.env)."}
            return
        if not messages or messages[-1].get("role") != "user":
            yield {"type": "error", "text": "No user message to respond to."}
            return

        user_message = messages[-1]["content"]
        try:
            yield {"type": "status", "text": "Reading the conversation…"}
            # Collect retry attempts from the structured-output step (gap 2)
            # and surface them as "debug" events, so a bad-then-recovered (or
            # exhausted) model reply is visible to the client, not just the
            # server log.
            retry_events: list[Event] = []
            read = self._read(messages, profile, on_attempt=lambda attempt, error: retry_events.append(
                {"type": "debug", "stage": "read", "attempt": attempt, "ok": error is None, "error": error}))
            for ev in retry_events:
                yield ev
            yield {"type": "profile", "profile": read["profile"]}

            if read["intent"] == "recommend":
                text = None
                for ev in self._agent_loop(messages, read["profile"], use_llm_judge):
                    if ev["type"] == "message":
                        text = ev["text"]
                    else:
                        yield ev
            else:
                yield {"type": "status", "text": "Thinking…"}
                summary = self._patient_summary(read["profile"])
                text = self._reply_general(messages, summary)

            yield {"type": "message", "text": text or "…"}
            yield {"type": "done"}
        except Exception as exc:  # never crash the stream
            yield {"type": "error", "text": f"{type(exc).__name__}: {exc}"}
            yield {"type": "done"}

    @staticmethod
    def _patient_summary(profile: dict) -> str:
        b = (profile or {}).get("basic_info", {})
        m = (profile or {}).get("medical_info", {})
        bits = [b.get("age"), b.get("sex"), m.get("diagnosis")]
        return " · ".join(x for x in bits if x)
