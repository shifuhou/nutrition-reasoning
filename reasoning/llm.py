"""Provider-neutral LLM harness for the nutrition reasoning engine.

This wires the optional LLM steps of ``Recommender`` and the chat engine to a
model provider selected at runtime — Bedrock Claude or DeepSeek today, with
room for more. Every provider implements the same small ``LLMProvider``
contract (``complete(prompt, *, temperature, max_tokens) -> str``), so prompts,
parsing, routing, and tool logic never depend on which provider is behind
them.

Runtime selection — one place, ``get_llm_provider()``:
    LLM_PROVIDER=bedrock|deepseek   (default "bedrock")

    Bedrock reads ``AWS_BEARER_TOKEN_BEDROCK`` + ``AWS_REGION``.
    DeepSeek reads ``DEEPSEEK_API_KEY`` (+ optional ``DEEPSEEK_BASE_URL``,
    ``DEEPSEEK_MODEL``). Both are read from a gitignored ``.env`` at the repo
    root, same as before.

Where the LLM acts — by design, **once, at the very end**:
The recommender first runs the deterministic meta-path beam search, which
materializes every Patient→Recipe reasoning path and its score. By the time we
reach the final recipe selection the *reasoning is already fixed and on display*
— so that is the natural place for a single LLM **judgment**: read each
candidate's complete reasoning chains and decide which recommendations are
genuinely well-justified.

The mid-search frontier gate (``llm_gate``) is therefore **off by default**:
pruning beam paths before their reasoning is complete is the wrong moment to ask
the LLM. The deterministic edge-weight prune handles that step. Pass
``use_gate=True`` if you really want the LLM in the loop there too.

Both hooks are defensive: any error or malformed model output makes them return
an empty result, and the recommender then falls back to its deterministic
behaviour — the LLM can never break or block the pipeline.

Usage::

    from reasoning import Recommender
    from reasoning.llm import make_llm_hooks

    gate, judge = make_llm_hooks()                # gate is None; judge runs at the end
    rec = Recommender(llm_gate=gate, llm_select=judge)
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol

logger = logging.getLogger(__name__)

# Friendly name -> Bedrock inference-profile model id (account-agnostic "us." ids).
BEDROCK_MODEL_MAP = {
    "claude-haiku":  "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "claude-sonnet": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "claude-opus":   "us.anthropic.claude-opus-4-5-20251101-v1:0",
}
DEFAULT_REGION = "us-east-2"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"


def load_dotenv(path: str | None = None) -> None:
    """Minimal .env loader (no third-party dependency). Only sets keys that are
    not already present in the environment."""
    if path is None:
        path = pathlib.Path(__file__).resolve().parent.parent / ".env"
    p = pathlib.Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


@dataclass
class ToolCall:
    """One tool invocation the model asked for, normalized out of whichever
    provider's native wire format produced it (Anthropic ``tool_use`` block,
    OpenAI-style ``tool_calls`` entry, ...)."""
    id: str
    name: str
    input: dict


@dataclass
class ToolTurn:
    """One turn in a native tool-calling exchange (Ring 2 of
    https://platform.claude.com/docs/en/agents-and-tools/tool-use/build-a-tool-using-agent),
    provider-neutral. A growing ``list[ToolTurn]`` IS the conversation history
    — no separate hand-rendered "transcript so far" text is needed, unlike a
    prompt-JSON approach; each provider's ``complete_with_tools`` rebuilds its
    own native message array from this list on every call.

    Meaning by ``role``:
      "user"        -- ``text`` is a user message.
      "assistant"   -- either ``tool_call`` is set (the model wants a tool
                       call) or just ``text`` (the model's own final-turn
                       text — callers may ignore this and compose the
                       user-facing reply separately; see ChatEngine._agent_loop).
      "tool_result" -- ``tool_call_id`` + ``tool_result`` is the executed
                       tool's result, addressed back to a prior ``tool_call``.
    """
    role: str
    text: str | None = None
    tool_call: ToolCall | None = None
    tool_call_id: str | None = None
    tool_result: str | None = None


# ---------------------------------------------------------------------------
# Native tool-calling wire-format conversion, shared by every provider that
# speaks Anthropic's tool_use/tool_result shape (Bedrock Claude today).
# ---------------------------------------------------------------------------
def _neutral_tool_to_anthropic(t: dict) -> dict:
    out = {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
    if t.get("input_examples"):
        out["input_examples"] = t["input_examples"]
    return out


def _tool_turn_to_anthropic_message(t: ToolTurn) -> dict:
    if t.role == "user":
        return {"role": "user", "content": t.text or ""}
    if t.role == "assistant":
        if t.tool_call is not None:
            content = [{"type": "tool_use", "id": t.tool_call.id,
                        "name": t.tool_call.name, "input": t.tool_call.input}]
            if t.text:
                content.insert(0, {"type": "text", "text": t.text})
            return {"role": "assistant", "content": content}
        return {"role": "assistant", "content": t.text or ""}
    if t.role == "tool_result":
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": t.tool_call_id, "content": t.tool_result or ""}]}
    raise ValueError(f"unknown ToolTurn role {t.role!r}")


def _anthropic_response_to_tool_turn(data: dict) -> ToolTurn:
    blocks = data.get("content") or []
    tool_block = next((b for b in blocks if b.get("type") == "tool_use"), None)
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text") or None
    if tool_block:
        return ToolTurn(role="assistant", text=text,
                         tool_call=ToolCall(id=tool_block["id"], name=tool_block["name"],
                                             input=tool_block.get("input") or {}))
    return ToolTurn(role="assistant", text=text or "")


# ---------------------------------------------------------------------------
# Native tool-calling wire-format conversion for OpenAI-style function
# calling (DeepSeek's OpenAI-compatible API today).
# ---------------------------------------------------------------------------
def _neutral_tool_to_openai(t: dict) -> dict:
    # OpenAI's function-calling schema has no equivalent of Anthropic's
    # input_examples field, so it's simply not carried over here — DeepSeek
    # only ever sees the description + parameters for a tool.
    return {"type": "function", "function": {
        "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}


def _tool_turn_to_openai_message(t: ToolTurn) -> dict:
    if t.role == "user":
        return {"role": "user", "content": t.text or ""}
    if t.role == "assistant":
        if t.tool_call is not None:
            return {"role": "assistant", "content": t.text,
                    "tool_calls": [{"id": t.tool_call.id, "type": "function",
                                     "function": {"name": t.tool_call.name,
                                                  "arguments": json.dumps(t.tool_call.input, ensure_ascii=False)}}]}
        return {"role": "assistant", "content": t.text or ""}
    if t.role == "tool_result":
        return {"role": "tool", "tool_call_id": t.tool_call_id, "content": t.tool_result or ""}
    raise ValueError(f"unknown ToolTurn role {t.role!r}")


def _openai_response_to_tool_turn(data: dict) -> ToolTurn:
    choices = data.get("choices") or []
    if not choices:
        return ToolTurn(role="assistant", text="")
    msg = choices[0].get("message") or {}
    tool_calls = msg.get("tool_calls") or []
    text = msg.get("content") or None
    if tool_calls:
        tc = tool_calls[0]  # Ring 2 scope: one tool call decided per turn,
                             # same as the rest of this harness's loop — a
                             # provider offering more (Ring 3, parallel calls)
                             # only ever has its first one acted on.
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        return ToolTurn(role="assistant", text=text,
                         tool_call=ToolCall(id=tc.get("id", ""), name=fn.get("name", ""), input=args))
    return ToolTurn(role="assistant", text=text or "")


class LLMProvider(Protocol):
    """The one contract every model provider must satisfy. Prompts, parsing,
    routing, and tool logic in this harness are written against this contract
    only — never against a specific provider's SDK."""

    def complete(self, prompt: str, *, temperature: float = 0.0,
                 max_tokens: int = 1024) -> str:
        ...

    def complete_with_tools(self, system: str, history: list[ToolTurn], tools: list[dict],
                             *, temperature: float = 0.0, max_tokens: int = 1024) -> ToolTurn:
        """One native tool-calling turn (Ring 2): given the system prompt and
        the conversation-so-far as a provider-neutral ``ToolTurn`` history,
        ask the model to either call one of ``tools`` (each a neutral
        ``{"name", "description", "input_schema", ...}`` dict — see
        ``web/tool.py``'s ``ToolMetadata.to_neutral_dict()``) or respond with
        its own plain text. Returns the new ``ToolTurn`` (never raises for a
        malformed model reply the way ``complete_structured`` has to guard
        against — that whole retry mechanism exists only because plain-text
        completions have no such guarantee; native tool-calling does)."""
        ...


class BedrockClaude:
    """Thin boto3 wrapper around Bedrock's Anthropic messages API."""

    def __init__(self, model: str = "claude-sonnet", region: str | None = None):
        load_dotenv()
        import boto3  # imported lazily so the module loads even without boto3

        self.model_id = BEDROCK_MODEL_MAP.get(model, model)
        region = region or os.environ.get("AWS_REGION") or DEFAULT_REGION
        # Default read_timeout is 60s; PDF extraction (large input + long output)
        # needs more, so bump it and add retries.
        from botocore.config import Config
        cfg = Config(read_timeout=300, connect_timeout=15,
                     retries={"max_attempts": 3, "mode": "standard"})
        # boto3 auto-detects AWS_BEARER_TOKEN_BEDROCK for bearer auth.
        self._client = boto3.client("bedrock-runtime", region_name=region, config=cfg)

    def complete(self, prompt: str, *, temperature: float = 0.0,
                 max_tokens: int = 1024) -> str:
        body = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        resp = self._client.invoke_model(modelId=self.model_id, body=json.dumps(body))
        data = json.loads(resp["body"].read())
        return data["content"][0]["text"] if data.get("content") else ""

    def complete_with_tools(self, system: str, history: list[ToolTurn], tools: list[dict],
                             *, temperature: float = 0.0, max_tokens: int = 1024) -> ToolTurn:
        """Native Anthropic tool-calling (Ring 2) over the same Bedrock
        invoke_model endpoint ``complete()`` uses — a real ``tools`` array in
        the request body, and a real ``tool_use`` content block back, instead
        of asking the model to hand-write JSON inside plain text.

        ``disable_parallel_tool_use`` is deliberate, not an oversight: this
        harness's ``ToolTurn``/``ToolCall`` shapes and the agent loop
        (``ChatEngine._agent_loop``) assume exactly one tool call per turn
        (Ring 2 scope, not Ring 3's parallel calls —
        see build-a-tool-using-agent's own Ring 1 guidance: "Use tool_choice
        ... disable_parallel_tool_use: true for predictable single-tool
        behavior"). Without this, a response with >1 tool_use block would
        have every block past the first silently dropped when parsed
        (``_anthropic_response_to_tool_turn`` only reads one), AND the
        reconstructed assistant message sent back on the next loop iteration
        would then misrepresent what the model actually said — a corrupted
        transcript, not just a missed tool call.
        """
        body = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system,
            "messages": [_tool_turn_to_anthropic_message(t) for t in history],
            "tools": [_neutral_tool_to_anthropic(t) for t in tools],
            "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
        }
        resp = self._client.invoke_model(modelId=self.model_id, body=json.dumps(body))
        data = json.loads(resp["body"].read())
        return _anthropic_response_to_tool_turn(data)

    def complete_blocks(self, system, content_blocks, *, temperature: float = 0.0,
                        max_tokens: int = 16000, output_config=None) -> str:
        """Native Anthropic messages call with a system prompt + multimodal content
        blocks (text / PDF ``document`` / image / cache_control). Returns the model's
        concatenated text output. Used by the KG extractor (``extract_kg.py``)."""
        body = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": content_blocks}],
        }
        if system is not None:
            body["system"] = system
        if output_config is not None:
            body["output_config"] = output_config
        resp = self._client.invoke_model(modelId=self.model_id, body=json.dumps(body))
        data = json.loads(resp["body"].read())
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        return text or (blocks[0].get("text", "") if blocks else "")


def _https_ssl_context() -> ssl.SSLContext:
    """Default SSL context for outbound HTTPS calls (DeepSeek today).

    Resolution order:
      1. ``SSL_CERT_FILE`` (standard OpenSSL env var) — set this to a CA
         bundle that includes your org's root CA if you're behind a
         TLS-inspecting corporate proxy (e.g. exported from macOS Keychain
         Access and concatenated onto certifi's bundle). Read via
         ``load_dotenv()`` too, so it can live in ``.env``.
      2. certifi's bundle, if installed — some Python builds (notably
         Homebrew's on macOS) don't trust a usable system CA bundle by
         default, so plain ``ssl.create_default_context()`` can fail every
         HTTPS request with CERTIFICATE_VERIFY_FAILED even for public sites.
      3. Plain ``ssl.create_default_context()`` — certifi isn't a hard
         dependency, so this still works without it on builds where the
         system store resolves fine.
    """
    cafile = os.environ.get("SSL_CERT_FILE")
    if cafile:
        return ssl.create_default_context(cafile=cafile)
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


class DeepSeekClient:
    """Stdlib-only client for DeepSeek's OpenAI-compatible chat completions
    API. No new pip dependency — the project's reasoning/ layer is stdlib-only
    by design, so this uses ``urllib`` instead of pulling in ``requests`` or
    the ``openai`` SDK for a single POST endpoint."""

    def __init__(self, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None):
        load_dotenv()
        self.model = model or os.environ.get("DEEPSEEK_MODEL") or DEFAULT_DEEPSEEK_MODEL
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY not set (env or .env)")
        self.base_url = (base_url or os.environ.get("DEEPSEEK_BASE_URL")
                          or DEFAULT_DEEPSEEK_BASE_URL).rstrip("/")

    def complete(self, prompt: str, *, temperature: float = 0.0,
                 max_tokens: int = 1024, max_attempts: int = 3) -> str:
        body = json.dumps({
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        # Provider-level retry for transient request failures (timeouts, 5xx) —
        # mirrors BedrockClaude's botocore retry config. Separate from the
        # application-level structured-output retry in complete_structured().
        last_error: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                with urllib.request.urlopen(req, timeout=60, context=_https_ssl_context()) as resp:
                    data = json.loads(resp.read())
                choices = data.get("choices") or []
                return choices[0]["message"]["content"] if choices else ""
            except (urllib.error.URLError, TimeoutError) as e:
                last_error = e
                logger.warning(f"DeepSeek request failed (attempt {attempt}/{max_attempts}): {e}")
        raise RuntimeError(f"DeepSeek request failed after {max_attempts} attempts") from last_error

    def complete_with_tools(self, system: str, history: list[ToolTurn], tools: list[dict],
                             *, temperature: float = 0.0, max_tokens: int = 1024,
                             max_attempts: int = 3) -> ToolTurn:
        """Native OpenAI-style function calling (Ring 2) — DeepSeek's chat
        completions API supports the same ``tools``/``tool_calls`` mechanism
        as OpenAI's; this is real structured tool selection, not JSON typed
        into plain text (see the module-level ``_neutral_tool_to_openai`` /
        ``_openai_response_to_tool_turn`` converters).

        ``parallel_tool_calls: false`` is the OpenAI-API-shape equivalent of
        Bedrock's ``disable_parallel_tool_use`` above -- same reason: this
        harness's loops assume exactly one tool call per turn, and without
        this a multi-call response would have every call past the first
        silently dropped, corrupting the reconstructed history on the next
        loop iteration. See ``BedrockClaude.complete_with_tools``'s docstring
        for the full explanation."""
        messages = [{"role": "system", "content": system}] + [
            _tool_turn_to_openai_message(t) for t in history]
        body = json.dumps({
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
            "tools": [_neutral_tool_to_openai(t) for t in tools],
            "parallel_tool_calls": False,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        last_error: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                with urllib.request.urlopen(req, timeout=60, context=_https_ssl_context()) as resp:
                    data = json.loads(resp.read())
                return _openai_response_to_tool_turn(data)
            except (urllib.error.URLError, TimeoutError) as e:
                last_error = e
                logger.warning(f"DeepSeek tool-call request failed (attempt {attempt}/{max_attempts}): {e}")
        raise RuntimeError(f"DeepSeek tool-call request failed after {max_attempts} attempts") from last_error


# Runtime provider selection — the one place a provider name maps to a client.
PROVIDER_FACTORIES: dict[str, Callable[..., LLMProvider]] = {
    "bedrock": BedrockClaude,
    "deepseek": DeepSeekClient,
}


def get_llm_provider(name: str | None = None, **kwargs) -> LLMProvider | None:
    """Build the configured LLMProvider, or None if it can't be constructed.

    ``name`` (or the ``LLM_PROVIDER`` env var, default "bedrock") selects which
    adapter to build; ``kwargs`` are passed through to that adapter's
    constructor. This is the single place new providers get wired in — the
    rest of the harness (prompts, parsing, routing, tool logic) only ever
    talks to the returned object through the LLMProvider contract.

    Defensive like the rest of this module: missing credentials, a missing
    SDK, or any other construction error is logged and yields None so callers
    can fall back to deterministic behaviour instead of crashing.
    """
    load_dotenv()
    provider_name = (name or os.environ.get("LLM_PROVIDER") or "bedrock").lower()
    factory = PROVIDER_FACTORIES.get(provider_name)
    if factory is None:
        logger.warning(f"Unknown LLM_PROVIDER '{provider_name}'; known: {list(PROVIDER_FACTORIES)}")
        return None
    try:
        return factory(**kwargs)
    except Exception as e:  # missing creds, missing SDK, bad config, etc.
        logger.warning(f"LLM provider '{provider_name}' unavailable ({e}); disabled.")
        return None


def extract_json_object(text: str) -> dict:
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


class StructuredOutputError(RuntimeError):
    """Raised by complete_structured() when a model's response still fails
    schema validation after every retry attempt."""


def complete_structured(provider: LLMProvider, build_prompt: Callable[[int, str | None], str],
                        validate: Callable[[dict], dict], *, max_attempts: int = 3,
                        on_attempt: Callable[[int, str | None], None] | None = None,
                        **complete_kwargs) -> dict:
    """Call ``provider.complete()`` and parse+validate its JSON output,
    retrying (with the prior parse/validation error fed back into the next
    prompt) until it validates or ``max_attempts`` is exhausted.

    This is an application-level retry for structured-output *contract*
    failures (bad JSON, wrong shape) — distinct from a provider's own retry
    for transient request failures (timeouts, 5xx), which happens underneath
    ``provider.complete()`` and isn't affected by this loop.

    Args:
        build_prompt(attempt, prior_error) -> str
            ``prior_error`` is None on the first attempt, then the message
            raised by ``validate`` on the previous attempt.
        validate(parsed) -> dict
            Raise ``ValueError`` with a human-readable reason if ``parsed``
            doesn't match the expected contract; otherwise return it (or a
            normalized version of it).
        on_attempt(attempt, error)
            Optional observability hook, called once per attempt after the
            outcome is known: ``error`` is None on success, else the message
            that attempt failed with. Lets a caller (e.g. the chat streaming
            endpoint) surface retries live instead of only in the log.

    Raises:
        StructuredOutputError if no attempt validates. Callers should treat
        this the same as any other LLM-unavailable case: fall back safely,
        never let it crash the pipeline.
    """
    last_error: str | None = None
    for attempt in range(1, max_attempts + 1):
        prompt = build_prompt(attempt, last_error)
        text = provider.complete(prompt, **complete_kwargs)
        parsed = extract_json_object(text)
        try:
            result = validate(parsed)
        except ValueError as e:
            last_error = str(e)
            logger.warning(
                f"structured output failed validation (attempt {attempt}/{max_attempts}): {last_error}\n"
                f"    raw model reply: {text[:500]!r}")
            if on_attempt:
                on_attempt(attempt, last_error)
            continue
        if on_attempt:
            on_attempt(attempt, None)
        return result
    raise StructuredOutputError(f"gave up after {max_attempts} attempts: {last_error}")


def _parse_keep_indices(text: str, n: int) -> list[int]:
    """Pull a {"keep": [...]} index list out of a model reply, tolerating code
    fences and stray prose. Returns valid, de-duplicated, in-range indices."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    raw = m.group(0) if m else text
    try:
        obj = json.loads(raw)
        idxs = obj.get("keep", obj) if isinstance(obj, dict) else obj
    except (json.JSONDecodeError, AttributeError):
        idxs = [int(x) for x in re.findall(r"-?\d+", text)]
    out, seen = [], set()
    for x in idxs:
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if 0 <= i < n and i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _chain_str(pv, node_ids: list[str]) -> str:
    parts = []
    for nid in node_ids:
        node = pv.node(nid) or {}
        label = node.get("label_es") or node.get("label") or nid
        parts.append(f"{label}({node.get('type', '?')})")
    return " -> ".join(parts)


def make_llm_hooks(provider: str | None = None, use_gate: bool = False, **provider_kwargs):
    """Build ``(llm_gate, llm_judge)`` backed by the configured LLM provider
    (see ``get_llm_provider`` — Bedrock by default, or ``LLM_PROVIDER=deepseek``).

    The judge runs once, at the final recipe-selection step, over the fully
    materialized reasoning. The mid-search ``llm_gate`` is returned only when
    ``use_gate=True`` (otherwise ``None``, and the beam frontier is pruned
    deterministically).

    Returns deterministic-fallback-safe callables. If the provider can't be
    reached at construction time, returns ``(None, None)`` so ``Recommender``
    simply runs its deterministic pipeline.
    """
    claude = get_llm_provider(provider, **provider_kwargs)
    if claude is None:
        return None, None

    def llm_gate(pv, frontier, k2):
        """Prune an over-large beam frontier to the k2 most clinically
        promising partial paths."""
        lines = [f"{i}: [score {p.score}] {_chain_str(pv, p.nodes)}"
                 for i, p in enumerate(frontier)]
        prompt = (
            "You are pruning a beam search over a pediatric-oncology clinical "
            "knowledge graph. Each line is a partial reasoning path from the "
            "patient toward a recipe.\n\n"
            f"Keep the {k2} most clinically promising paths to keep expanding. "
            "Prefer paths whose reasoning is most relevant to the patient's "
            "symptoms and nutritional needs.\n\n"
            + "\n".join(lines)
            + f'\n\nReply with ONLY JSON: {{"keep": [<up to {k2} indices>]}}'
        )
        text = claude.complete(prompt, max_tokens=512)
        idxs = _parse_keep_indices(text, len(frontier))[:k2]
        return [frontier[i] for i in idxs]

    def llm_judge(pv, recs, k):
        """Final-step judgment over the fully-formed reasoning.

        Each candidate recipe arrives with its complete, already-scored
        reasoning chains — the rationale is fixed and on display. The LLM acts
        as a clinical reviewer: it reads every chain and keeps only the recipes
        whose reasoning genuinely justifies recommending them to this patient,
        ordered best-first. It may return fewer than ``k`` (rejecting weakly
        justified candidates is a valid judgment)."""
        lines = []
        for i, r in enumerate(recs):
            chains = "\n     - " + "\n     - ".join(
                _chain_str(pv, [n.id for n in p.nodes]) for p in r.top_paths)
            lines.append(f"[{i}] {r.recipe_name}  (score {r.score})"
                         f"\n     reasoning:{chains}")
        prompt = (
            "You are the clinical reviewer at the final step of a "
            "pediatric-oncology recipe recommender. The meta-path reasoning is "
            "already complete: each candidate below comes with the exact "
            "reasoning chains that justify it (Patient → … → Recipe). Your job "
            "is NOT to invent reasoning — it is to JUDGE the reasoning shown.\n\n"
            f"Patient: {pv.patient_summary}\n\n"
            f"Keep up to {k} recipes whose displayed reasoning soundly and "
            "relevantly justifies recommending them to THIS patient. Prefer "
            "strong, on-point clinical justifications and a spread of distinct "
            "concerns; drop any whose reasoning is weak, redundant, or "
            "irrelevant — returning fewer is fine.\n\n"
            "Candidates:\n" + "\n".join(lines)
            + f'\n\nReply with ONLY JSON: {{"keep": [<indices, best first>]}}'
        )
        text = claude.complete(prompt, max_tokens=700)
        idxs = _parse_keep_indices(text, len(recs))[:k]
        return [recs[i] for i in idxs]

    return (llm_gate if use_gate else None), llm_judge
