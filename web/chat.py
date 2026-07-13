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
import re
from typing import Callable, Iterator

from . import prompts

# A conversation is a list of {"role": "user"|"assistant", "content": str}.
Message = dict
Event = dict

_EMPTY_PROFILE = {
    "basic_info": {"age": "", "sex": "", "weight": ""},
    "medical_info": {"diagnosis": "", "treatment_type": "", "current_symptoms": []},
    "dietary_info": {"likes": [], "dislikes": [], "allergies": []},
}


def _extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply, tolerating code fences
    and stray prose. Returns {} if nothing parses."""
    if not text:
        return {}
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    raw = fenced.group(1) if fenced else None
    if raw is None:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        raw = m.group(0) if m else text
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        return {}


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


class ChatEngine:
    """Turns a conversation into a streamed reply + recommendations.

    Parameters
    ----------
    claude:
        A ``reasoning.llm.BedrockClaude`` (or ``None`` if unavailable).
    recommend_fn:
        Callable ``(profile, intent_symptoms, use_llm) -> RecommendResult``.
    """

    def __init__(self, claude, recommend_fn: Callable):
        self.claude = claude
        self.recommend_fn = recommend_fn

    @property
    def available(self) -> bool:
        return self.claude is not None

    # -- the three steps ----------------------------------------------------
    def _read(self, messages: list[Message], profile: dict) -> dict:
        """Step 1: structured profile + intent from the conversation."""
        prompt = prompts.PROFILE_INTENT_PROMPT.format(
            profile_json=json.dumps(profile or _EMPTY_PROFILE, ensure_ascii=False),
            conversation=_conversation_text(messages),
        )
        data = _extract_json(self.claude.complete(prompt, max_tokens=900))
        merged = _merge_profile(profile, data.get("profile") or {})
        intent = "recommend" if data.get("intent") == "recommend" else "general"
        symptoms = data.get("intent_symptoms") or []
        return {"profile": merged, "intent": intent, "intent_symptoms": symptoms}

    def _reply_general(self, messages: list[Message], patient_summary: str) -> str:
        prompt = prompts.GENERAL_REPLY_PROMPT.format(
            patient_summary=patient_summary or "unknown",
            conversation=_conversation_text(messages),
        )
        return self.claude.complete(prompt, temperature=0.4, max_tokens=600).strip()

    def _reply_recommend(self, user_message: str, patient_summary: str,
                         result_json: dict) -> str:
        prompt = prompts.RECOMMEND_REPLY_PROMPT.format(
            patient_summary=patient_summary or "unknown",
            user_message=user_message,
            recommendations=_format_recommendations(result_json),
        )
        return self.claude.complete(prompt, temperature=0.4, max_tokens=700).strip()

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
            read = self._read(messages, profile)
            yield {"type": "profile", "profile": read["profile"]}

            if read["intent"] == "recommend":
                yield {"type": "status", "text": "Searching recipes over the knowledge graph…"}
                result = self.recommend_fn(read["profile"], read["intent_symptoms"], use_llm_judge)
                result_json = result.to_jsonable()
                yield {"type": "recommendations", "data": result_json}
                yield {"type": "status", "text": "Writing the reasoning…"}
                text = self._reply_recommend(user_message, result_json.get("patient_summary", ""),
                                             result_json)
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
