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
from typing import Callable, Iterator

from reasoning import get_graph
from reasoning.llm import (
    StructuredOutputError,
    ToolTurn,
    complete_structured,
)

from . import prompts
from .tool import Tool, ToolMetadata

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


def _phase(name: str, **fields) -> Event:
    """One phase-ENTRY event for the demo UI (see docs/plans/01-harness-demo-ui).

    Emitted at the moment the agent loop enters a stage -- routing, decision,
    tool_call, tool_exec, tool_result, loop_check, respond -- so a client can
    keep a single "current phase" and animate it until the next one arrives.
    Purely observational: nothing in the loop branches on these.
    """
    return {"type": "phase", "phase": name, **fields}


def _loop_check(iteration: int, cont: bool, stop_reason: str | None) -> Event:
    """The loop_check phase event: did the loop decide to go round again
    (``cont``) or stop, and why. ``continue`` is a Python keyword, hence the
    helper rather than a plain ``_phase(...)`` call at every exit."""
    return _phase("loop_check", iteration=iteration, **{"continue": cont},
                  stop_reason=stop_reason)


# Status-bubble text shown while a tool runs, per tool (the old single
# "Searching recipes…" line was shown for check_price too).
_TOOL_STATUS = {
    "search_and_score": "Searching recipes over the knowledge graph…",
    "get_reasoning_path": "Looking up the reasoning path…",
    "check_price": "Checking the recipe price…",
}


def _format_recommendations(result_json: dict, limit: int = 5) -> str:
    """One line per recipe with its best reasoning chain and price, for the
    reply prompt AND (doing double duty) as the tool_result text handed back
    to the model after search_and_score -- see ChatEngine._agent_loop().

    Includes each recipe's recipe_id for that second reason: get_reasoning_path
    requires it as an argument, so it has to be visible in what the model
    reads back from search_and_score, or the id simply doesn't exist anywhere
    the model can discover it. This was a real gap (caught by checking against
    Anthropic's "design tool responses to return only high-signal information
    Claude needs for its next step" define-tools guidance) -- neither live
    test happened to exercise get_reasoning_path, so it went unnoticed until
    checked directly.

    Also names any requested intent_symptoms that matched nothing in the KG
    (see RecommendResult.unmatched_intent_symptoms) -- without this, a
    batched search that partially failed looks identical, from the model's
    side, to one that fully succeeded: it only ever saw "some recipes came
    back", never which of its own search terms silently found nothing. That
    was the actual reason realistic multi-symptom questions rarely triggered
    a second, differently-worded search on their own.
    """
    lines = []
    for r in result_json.get("recommendations", [])[:limit]:
        chain = ""
        paths = r.get("top_paths") or []
        if paths:
            chain = " -> ".join(n["label"] for n in paths[0].get("nodes", []))
        price = f", ~${r['price_mxn']:.2f} MXN" if r.get("price_mxn") is not None else ""
        lines.append(f"- {r['recipe_name']} (recipe_id: {r['recipe_id']}, score {r['score']}{price}): {chain}")
    body = "\n".join(lines) or "(none)"
    unmatched = result_json.get("unmatched_intent_symptoms") or []
    if unmatched:
        body += f"\n(no KG match found for: {', '.join(unmatched)} -- try different wording for these if they matter)"
    return body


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
        Wrapped below into the agent loop's registered tools (see
        ``web/tool.py``) — names the model can ask for via native tool-calling
        (``reasoning.llm.ToolTurn`` / ``complete_with_tools``, Ring 2), rather
        than something ``respond()`` calls unconditionally.

    Tool registry: ``self.tools`` (what ``_agent_loop`` calls
    ``provider.complete_with_tools()`` with) registers THREE tools flat, side
    by side — no ``recommend_agent`` wrapper, no nested inner loop. An
    earlier revision nested the first two behind a single ``recommend_agent``
    tool (Deng Pan's originally confirmed shape, "recommend should call the
    other tools"); that wrapper was removed because it bought indirection
    without a real boundary to justify it -- one coordinator LLM call to pick
    ``recommend_agent``, then a second LLM call one level in to pick the
    actual tool, for a choice the top-level model can make directly. All
    three tools live in ``self.tools`` like any other tool (see
    ``web/tool.py`` for the ``Tool``/``ToolMetadata`` contract), and
    ``_agent_loop`` is their only loop:

      search_and_score
          The full deterministic search. Grounded in the profile (including
          dietary_info.likes/dislikes/allergies) plus the intent_symptoms arg
          — a caregiver preference like/dislike is never a tool of its own,
          it's already a field the model reads off ``profile`` (per Deng
          Pan's feedback: "any data structure can be a parameter for AI
          agent tools").
      get_reasoning_path
          Looks up ONE recipe's reasoning detail from the last
          search_and_score result already produced *this turn* — it never
          re-queries the graph. Exists for "why did you recommend X"
          follow-ups without burning another search. Reads
          ``context["last_search_result"]``, which ``_agent_loop`` sets
          after every successful search_and_score call (see below).
      check_price
          Looks up ONE recipe's estimated grocery cost (MXN). Unlike
          get_reasoning_path, price is a graph-wide fact, not patient-specific
          reasoning, so it is NOT limited to this turn's search results — it
          checks them first (reusing the already-computed match for free),
          then falls back to the whole recipe catalog by name. See
          ``_exec_check_price``.
    """

    # Stopping policy for _agent_loop() (gap 3): bounds on iterations and
    # tool calls so a confused model can never turn one turn into an
    # unbounded loop -- reaching either falls back to a controlled answer
    # instead.
    _MAX_AGENT_ITERATIONS = 4
    _MAX_TOOL_CALLS = 3
    _MAX_AGENT_SECONDS = 20  # wall-clock budget for the WHOLE turn (deng-dev
                              # plan item 3: "a time or token budget")

    def __init__(self, provider, recommend_fn: Callable):
        self.provider = provider
        self.recommend_fn = recommend_fn
        # Both tools registered flat, directly on self.tools -- _agent_loop
        # is their only loop, see the class docstring for why this replaced
        # the earlier recommend_agent-wrapping-two-subtools shape.
        self.tools: dict[str, Tool] = {
            "search_and_score": Tool(
                metadata=ToolMetadata(
                    name="search_and_score",
                    description=(
                        "Search the clinical knowledge graph for food/recipe suggestions. "
                        "Grounded automatically in the patient's whole profile — age, "
                        "diagnosis, current symptoms, and dietary_info.likes/dislikes/"
                        "allergies — you never pass profile fields as arguments, they are "
                        "already read from context; a dislike is a hard block on any "
                        "recipe containing it, a like is a scoring bonus. Combine that "
                        "with the intent_symptoms you name here. Call this whenever you "
                        "don't yet have search results this turn, or the results so far "
                        "don't cover the caregiver's actual question (e.g. a symptom they "
                        "asked about is missing or listed as unmatched). Never call it "
                        "twice with the same intent_symptoms — if a call didn't help, "
                        "either try genuinely different wording or stop searching and "
                        "answer with what you have. Returns ranked recipes, each with its "
                        "top reasoning paths (Patient -> ... -> Recipe) and score, plus "
                        "any of your own intent_symptoms that matched nothing in the graph."
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "intent_symptoms": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": (
                                    "Symptom(s)/concern(s) to search for right now, in the "
                                    "caregiver's own words or clinical terms (e.g. "
                                    "'náuseas', 'sore mouth'). An empty list is fine — it "
                                    "searches on the profile alone."
                                ),
                            },
                        },
                        "required": ["intent_symptoms"],
                    },
                    input_examples=[
                        {"intent_symptoms": ["náuseas"]},
                        {"intent_symptoms": ["boca seca", "poco apetito"]},
                        {"intent_symptoms": []},
                    ],
                ),
                execute=lambda args, ctx: recommend_fn(
                    ctx["profile"], (args or {}).get("intent_symptoms") or [],
                    ctx["use_llm_judge"]).to_jsonable(),
            ),
            "get_reasoning_path": Tool(
                metadata=ToolMetadata(
                    name="get_reasoning_path",
                    description=(
                        "Look up the reasoning detail already computed for ONE recipe "
                        "that a prior search_and_score call found — this turn or the "
                        "previous one — it does not search the graph again, so call it "
                        "only for a recipe that search_and_score actually returned. Use "
                        "this when the caregiver asks to understand or justify a specific "
                        "already-suggested recipe (e.g. 'why is that good for nausea?'), "
                        "not for finding new recipes — search_and_score is for that. If "
                        "no search result exists yet, or the recipe is not in it, it "
                        "returns an error instead of results. Returns that one recipe's "
                        "name, score, and reasoning paths."
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "recipe_id": {
                                "type": "string",
                                "description": (
                                    "The recipe_id of a recipe already returned by "
                                    "search_and_score (see recommendations[].recipe_id), "
                                    "or, on a follow-up turn, the recipe name the "
                                    "caregiver used (e.g. 'atole')."
                                ),
                            },
                        },
                        "required": ["recipe_id"],
                    },
                    input_examples=[{"recipe_id": "recipe_0"}, {"recipe_id": "atole"}],
                ),
                execute=self._exec_get_reasoning_path,
            ),
            "check_price": Tool(
                metadata=ToolMetadata(
                    name="check_price",
                    description=(
                        "Look up ONE recipe's estimated grocery cost in Mexican pesos "
                        "(MXN), built from real per-store ingredient prices. Price is a "
                        "fact about the recipe itself, not about this patient, so — "
                        "unlike get_reasoning_path — you do NOT need a prior "
                        "search_and_score this turn to use it: pass a recipe name or "
                        "recipe_id and it resolves against this turn's search results "
                        "first (if any), then the whole recipe catalog. Use this when the "
                        "caregiver asks about cost/price/budget for a specific recipe — "
                        "already-suggested or not. Not for finding recipes in the first "
                        "place — search_and_score is for that. If the result shows no "
                        "price, no price data exists for that recipe; say so honestly "
                        "rather than guessing a number. Returns that one recipe's name, "
                        "price (MXN), coverage (share of its ingredients that were "
                        "actually priced), whether any prices are LLM estimates rather "
                        "than real market data, and which store chains they came from."
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "recipe": {
                                "type": "string",
                                "description": (
                                    "The recipe's name, in the caregiver's own words or "
                                    "your paraphrase (e.g. 'apple puree', 'puré de "
                                    "manzana'), or its exact recipe_id if search_and_score "
                                    "already returned it this turn."
                                ),
                            },
                        },
                        "required": ["recipe"],
                    },
                    input_examples=[
                        {"recipe": "recipe_0"},
                        {"recipe": "puré de manzana"},
                    ],
                ),
                execute=self._exec_check_price,
            ),
        }

    @property
    def available(self) -> bool:
        return self.provider is not None

    @staticmethod
    def _find_in_last_search(last: dict, query: str) -> dict | None:
        """One recommendation out of a search_and_score payload, by exact
        recipe_id first, then by case-insensitive substring of the recipe
        name (what the model knows on a follow-up turn). Shared by
        get_reasoning_path and check_price."""
        recs = (last or {}).get("recommendations", [])
        match = next((r for r in recs if r.get("recipe_id") == query), None)
        q_norm = query.lower()
        if match is None and q_norm:
            match = next((r for r in recs if q_norm in (r.get("recipe_name") or "").lower()), None)
        return match

    def _exec_get_reasoning_path(self, args: dict, ctx: dict) -> dict:
        """``get_reasoning_path`` tool implementation: re-shape one recipe out
        of the last ``search_and_score`` result (this turn's, or the previous
        turn's when the client echoed it back) — no new graph query.
        ``recipe_id`` may be the exact id or a case-insensitive fragment of
        the recipe name, since on a follow-up turn the model only knows the
        name the caregiver used. Raises ValueError (recorded as a normal
        failed tool call by ``_agent_loop``, same as any other tool
        exception) if there's no prior search, or nothing in it matches."""
        last = ctx.get("last_search_result")
        if last is None:
            raise ValueError("no search_and_score result available -- call "
                              "search_and_score before get_reasoning_path")
        query = str((args or {}).get("recipe_id") or "").strip()
        match = self._find_in_last_search(last, query)
        if match is None:
            raise ValueError(f"recipe {query!r} was not in the last "
                              "search_and_score result")
        # Same envelope shape as search_and_score's output (RecommendResult.to_jsonable())
        # so downstream code (recommendations event, _format_recommendations,
        # transcript summary) never has to special-case which tool produced it.
        return {
            "recommendations": [match],
            "blocked": [],
            "patient_summary": last.get("patient_summary", ""),
            "context_nodes": [],
            "context_edges": [],
            "unmatched_intent_symptoms": [],
        }

    def _exec_check_price(self, args: dict, ctx: dict) -> dict:
        """``check_price`` tool implementation: one recipe's estimated
        grocery cost (has_price edge -> Price node, see
        ``reasoning.unified_graph``/``reasoning.recommender``).

        Resolution order, cheapest and richest first:
          1. this turn's last search_and_score result (if any), by
             recipe_id or a case-insensitive substring match on recipe_name
             -- reuses that recipe's already-computed score and reasoning
             paths for free, same as get_reasoning_path;
          2. failing that, every Recipe node in the whole graph, by the same
             name match -- price is a graph-wide fact, not patient-specific
             reasoning, so (unlike get_reasoning_path) this does NOT require
             a prior search this turn to work.
        Raises ValueError (recorded as a normal failed tool call) if nothing
        matches either way.
        """
        query = ((args or {}).get("recipe") or "").strip()
        if not query:
            raise ValueError('"check_price" is missing a recipe name or recipe_id')
        q_norm = query.lower()

        last = ctx.get("last_search_result")
        if last:
            match = self._find_in_last_search(last, query)
            if match is not None:
                # Same envelope shape as search_and_score/get_reasoning_path
                # (RecommendResult.to_jsonable()) so downstream code never
                # has to special-case which tool produced it.
                return {
                    "recommendations": [match],
                    "blocked": [],
                    "patient_summary": last.get("patient_summary", ""),
                    "context_nodes": [], "context_edges": [], "unmatched_intent_symptoms": [],
                }

        graph = get_graph()
        match_id, match_node = None, None
        for rid in graph.recipe_ids:
            node = graph.node(rid) or {}
            label = (node.get("label_es") or node.get("label") or "").lower()
            if q_norm == rid.lower() or q_norm == label:
                match_id, match_node = rid, node
                break
            if match_id is None and label and (q_norm in label or label in q_norm):
                match_id, match_node = rid, node
        if match_id is None:
            raise ValueError(f"no recipe matching {query!r} found")

        price_node = next(
            (graph.node(e.target) for e in graph.outgoing(match_id) if e.relation == "has_price"),
            None,
        ) or {}
        return {
            "recommendations": [{
                "recipe_id": match_id,
                "recipe_name": match_node.get("label_es") or match_node.get("label") or match_id,
                "score": 0,
                "top_paths": [],
                "price_mxn": price_node.get("amount_mxn"),
                "price_coverage": price_node.get("coverage"),
                "price_includes_estimates": price_node.get("includes_estimates", False),
                "price_store_chains": price_node.get("store_chains") or [],
            }],
            "blocked": [],
            "patient_summary": "",
            "context_nodes": [], "context_edges": [], "unmatched_intent_symptoms": [],
        }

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

    def _agent_loop(self, messages: list[Message], profile: dict,
                    use_llm_judge: bool,
                    last_search_result: dict | None = None) -> Iterator[Event]:
        """Bounded tool-calling loop for a "recommend" turn (gap 3 of
        ``docs/llm-harness-extension-plan.md``), over NATIVE tool-calling
        (Ring 2 — see ``reasoning.llm.ToolTurn``/``complete_with_tools``):
        each iteration calls the provider with the growing ``history`` of
        ``ToolTurn``s and the registered tools' schemas; the model either
        asks for a tool (``turn.tool_call``) or responds with plain text
        (treated as the "I'm done" signal, same role ``final_answer`` used to
        play). A tool's result is appended to ``history`` as a
        ``role="tool_result"`` turn and fed back on the next call -- the
        growing native history IS the transcript now, so there's no more
        hand-rendered "what happened so far" text to build.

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
          - a tool that raises, or whose args fail ``Tool.validate_args()``,
            is recorded as a failed call (a ``tool_result`` starting with
            "error: "), still counts against the budget, and never crashes
            the turn;
          - a provider-level failure (network error, malformed response) on
            ``complete_with_tools`` itself ends the loop early -- there is no
            more retry-on-malformed-JSON here, because native tool-calling
            doesn't produce that failure mode; what's left to guard against
            is only real transport/provider errors.
        Exhausting the budget without the model responding in plain text
        falls back to a grounded reply from the last successful tool result,
        or a plain conversational reply if no tool ever succeeded.

        Yields the same event shapes ``respond()`` already emits
        (status/debug/recommendations) plus a final ``message`` event that
        ``respond()`` pulls the reply text out of -- everything else is
        forwarded to the client as-is.
        """
        user_message = messages[-1]["content"]
        patient_summary = self._patient_summary(profile)
        deadline = time.monotonic() + self._MAX_AGENT_SECONDS
        # Ambient context threaded into each tool's execute(args, context) --
        # things the model shouldn't have to pass itself (profile, the
        # LLM-judge flag, the provider, this turn's deadline). "last_search_result"
        # starts absent and is filled in below the first time search_and_score
        # succeeds, so get_reasoning_path can read it back out. Local to this
        # call, never stored on self -- ChatEngine is a shared singleton across
        # concurrent chat turns (see web/services.py), so per-turn state has
        # to live here, not on the instance.
        context: dict = {"profile": profile, "use_llm_judge": use_llm_judge,
                          "provider": self.provider, "deadline": deadline}
        if last_search_result:
            # Cross-turn memory: the client echoes back the last
            # search_and_score result it received, so a follow-up turn
            # ("why that recipe?", "how much is it?") can use
            # get_reasoning_path / check_price without searching again.
            context["last_search_result"] = last_search_result
        system_prompt = prompts.AGENT_LOOP_SYSTEM_PROMPT.format(
            patient_summary=patient_summary or "unknown")
        tool_dicts = [t.metadata.to_neutral_dict() for t in self.tools.values()]
        history: list[ToolTurn] = [ToolTurn(role="user", text=user_message)]

        tool_calls_made = 0
        seen_calls: set[tuple] = set()
        seen_result_summaries: set[str] = set()
        last_result_json: dict | None = None
        stop_reason = "max_iterations"  # overwritten below unless the loop
                                         # simply runs out of iterations

        def summary_event(reason: str) -> Event:
            # A tracker for how many rounds the loop actually took this turn
            # and why it stopped -- this just totals up what happened into
            # one line instead of leaving it scattered across transient
            # status-bubble text.
            return {"type": "debug", "stage": "agent_loop_summary",
                    "iterations_used": iteration, "max_iterations": self._MAX_AGENT_ITERATIONS,
                    "tool_calls_used": tool_calls_made, "max_tool_calls": self._MAX_TOOL_CALLS,
                    "stop_reason": reason}

        for iteration in range(1, self._MAX_AGENT_ITERATIONS + 1):
            if time.monotonic() >= deadline:
                stop_reason = "time_budget"
                logger.warning("agent loop hit its time budget; falling back")
                yield _loop_check(iteration, False, stop_reason)
                break
            yield {"type": "status", "text": f"Thinking (step {iteration})…"}
            yield _phase("decision", iteration=iteration)

            try:
                turn = self.provider.complete_with_tools(
                    system_prompt, history, tool_dicts, max_tokens=400)
            except Exception as e:  # transport/provider failure, not a
                                     # malformed-output one -- see docstring
                stop_reason = "provider_error"
                logger.warning(f"agent loop: complete_with_tools failed: {e}")
                yield _loop_check(iteration, False, stop_reason)
                break
            history.append(turn)

            if turn.tool_call is None:
                # Plain text with no tool call -- the model is done. Its text
                # is discarded on purpose: the caregiver-facing reply is
                # composed separately below, grounded in whatever the tools
                # actually returned (same design as the old final_answer
                # exit signal, just reached natively now).
                stop_reason = "final_answer"
                logger.warning(f"agent loop decision (iteration {iteration}): no tool call, done")
                yield _loop_check(iteration, False, stop_reason)
                break

            tc = turn.tool_call
            logger.warning(f"agent loop decision (iteration {iteration}): "
                            f"tool={tc.name!r} args={tc.input!r}")
            yield _phase("tool_call", iteration=iteration, call_id=tc.id,
                         tool=tc.name, args=tc.input or {})

            if tc.name not in self.tools:
                # Shouldn't happen -- the provider's own tools param
                # constrains the model to registered names -- but stay
                # defensive rather than crash the turn. Doesn't count against
                # the tool-call budget: it was never a real call attempt.
                history.append(ToolTurn(role="tool_result", tool_call_id=tc.id,
                                         tool_result=f'error: unknown tool "{tc.name}"'))
                yield _phase("tool_result", call_id=tc.id, tool=tc.name, ok=False,
                             summary=None, error=f'unknown tool "{tc.name}"')
                yield _loop_check(iteration, True, None)
                continue

            if tool_calls_made >= self._MAX_TOOL_CALLS:
                stop_reason = "tool_call_budget"
                logger.warning("agent loop hit its tool-call budget; falling back")
                yield _loop_check(iteration, False, stop_reason)
                break
            call_key = (tc.name, json.dumps(tc.input, sort_keys=True))
            if call_key in seen_calls:
                stop_reason = "repeated_call"
                logger.warning(f"agent loop repeated {tc.name}({tc.input}); falling back")
                yield _loop_check(iteration, False, stop_reason)
                break
            seen_calls.add(call_key)

            tool = self.tools[tc.name]
            tool_calls_made += 1
            arg_error = tool.validate_args(tc.input or {})
            if arg_error:
                # A malformed-but-schema-checkable call (e.g. missing a
                # required arg) never reaches execute() -- recorded as a
                # failed call, same budget accounting as any other tool
                # error, so the model sees the mistake on its next decision.
                logger.warning(f"tool '{tc.name}' args failed validation: {arg_error}")
                history.append(ToolTurn(role="tool_result", tool_call_id=tc.id,
                                         tool_result=f"error: {arg_error}"))
                yield _phase("tool_result", call_id=tc.id, tool=tc.name, ok=False,
                             summary=None, error=arg_error)
                yield _loop_check(iteration, True, None)
                continue

            yield {"type": "status", "text": _TOOL_STATUS.get(tc.name, f"Running {tc.name}…")}
            yield _phase("tool_exec", call_id=tc.id, tool=tc.name)
            try:
                result_json = tool.execute(tc.input, context)
                last_result_json = result_json
                if tc.name == "search_and_score":
                    # get_reasoning_path reads this back out of context -- see
                    # its execute(), _exec_get_reasoning_path.
                    context["last_search_result"] = result_json
                yield {"type": "recommendations", "data": result_json,
                       "tool": tc.name, "call_id": tc.id}
                # The tool_result sent back to the model is a trimmed summary
                # (not the raw result_json, which also carries frontend-only
                # node "extras" metadata) -- "design tool responses to return
                # only high-signal information" per Anthropic's define-tools
                # best practices.
                summary = _format_recommendations(result_json)
                history.append(ToolTurn(role="tool_result", tool_call_id=tc.id, tool_result=summary))
                yield _phase("tool_result", call_id=tc.id, tool=tc.name, ok=True,
                             summary=summary, error=None)
                if summary in seen_result_summaries:
                    stop_reason = "no_progress"
                    logger.warning("agent loop made no progress (repeat result); falling back")
                    yield _loop_check(iteration, False, stop_reason)
                    break
                seen_result_summaries.add(summary)
                yield _loop_check(iteration, True, None)
            except Exception as e:
                logger.warning(f"tool '{tc.name}' failed: {e}")
                history.append(ToolTurn(role="tool_result", tool_call_id=tc.id,
                                         tool_result=f"error: {e}"))
                yield _phase("tool_result", call_id=tc.id, tool=tc.name, ok=False,
                             summary=None, error=str(e))
                yield _loop_check(iteration, True, None)

        # Budget exhausted, or a provider call failed outright -- controlled
        # fallback, never an unbounded loop or a crash.
        if stop_reason == "max_iterations":
            # The only exit that is not a `break`: the for-loop simply ran out.
            yield _loop_check(self._MAX_AGENT_ITERATIONS, False, stop_reason)
        yield summary_event(stop_reason)
        yield {"type": "status", "text": "Writing the reasoning…"}
        yield _phase("respond", mode="recommend", grounded=last_result_json is not None)
        if last_result_json is not None:
            text = self._reply_recommend(user_message, patient_summary, last_result_json)
        else:
            text = self._reply_general(messages, patient_summary)
        yield {"type": "message", "text": text}

    # -- public entry point -------------------------------------------------
    def respond(self, messages: list[Message], profile: dict,
                use_llm_judge: bool = False,
                last_search_result: dict | None = None) -> Iterator[Event]:
        """Yield NDJSON-ready events for one assistant turn.

        ``last_search_result`` is the ``recommendations`` payload the client
        received from the previous turn's search_and_score call (if any),
        echoed back so follow-up tools can reuse it -- see ``_agent_loop``.
        """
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
            yield _phase("routing", intent=read["intent"],
                         intent_symptoms=read["intent_symptoms"])

            if read["intent"] == "recommend":
                text = None
                for ev in self._agent_loop(messages, read["profile"], use_llm_judge,
                                           last_search_result=last_search_result):
                    if ev["type"] == "message":
                        text = ev["text"]
                    else:
                        yield ev
            else:
                yield {"type": "status", "text": "Thinking…"}
                yield _phase("respond", mode="general", grounded=False)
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
