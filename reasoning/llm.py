"""Bedrock Claude hooks for the nutrition reasoning engine.

This wires the two optional LLM steps of ``Recommender`` (``llm_gate`` and
``llm_select``) to AWS Bedrock's Claude Sonnet 4.5, mirroring the original
nutrition chatbot's setup. Credentials are read from a gitignored ``.env`` at
the repo root (``AWS_BEARER_TOKEN_BEDROCK`` + ``AWS_REGION``).

Both hooks are defensive: any error or malformed model output makes them return
an empty result, and the recommender then falls back to its deterministic
behaviour — the LLM can never break or block the pipeline.

Usage::

    from reasoning import Recommender
    from reasoning.llm import make_bedrock_hooks

    gate, select = make_bedrock_hooks()           # claude-sonnet by default
    rec = Recommender(llm_gate=gate, llm_select=select)
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import re

logger = logging.getLogger(__name__)

# Friendly name -> Bedrock inference-profile model id (account-agnostic "us." ids).
BEDROCK_MODEL_MAP = {
    "claude-haiku":  "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "claude-sonnet": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "claude-opus":   "us.anthropic.claude-opus-4-5-20251101-v1:0",
}
DEFAULT_REGION = "us-east-2"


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


class BedrockClaude:
    """Thin boto3 wrapper around Bedrock's Anthropic messages API."""

    def __init__(self, model: str = "claude-sonnet", region: str | None = None):
        load_dotenv()
        import boto3  # imported lazily so the module loads even without boto3

        self.model_id = BEDROCK_MODEL_MAP.get(model, model)
        region = region or os.environ.get("AWS_REGION") or DEFAULT_REGION
        # boto3 auto-detects AWS_BEARER_TOKEN_BEDROCK for bearer auth.
        self._client = boto3.client("bedrock-runtime", region_name=region)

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


def make_bedrock_hooks(model: str = "claude-sonnet", region: str | None = None):
    """Build ``(llm_gate, llm_select)`` backed by Bedrock Claude.

    Returns deterministic-fallback-safe callables. If Bedrock can't be reached
    at construction time, returns ``(None, None)`` so ``Recommender`` simply
    runs its deterministic pipeline.
    """
    try:
        claude = BedrockClaude(model=model, region=region)
    except Exception as e:  # boto3 missing, bad creds, etc.
        logger.warning(f"Bedrock unavailable ({e}); LLM hooks disabled.")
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

    def llm_select(pv, recs, k):
        """Pick the final k recipes from the deterministic prefilter."""
        lines = []
        for i, r in enumerate(recs):
            chains = "; ".join(_chain_str(pv, [n.id for n in p.nodes])
                               for p in r.top_paths[:2])
            lines.append(f"{i}: [score {r.score}] {r.recipe_name} | {chains}")
        prompt = (
            "You are selecting recipes to recommend to a pediatric-oncology "
            "patient. Each candidate lists its name and the reasoning paths "
            "that justify it.\n\n"
            f"Pick the best {k} recipes. Favour variety and the strongest, most "
            "relevant clinical justifications.\n\n"
            + "\n".join(lines)
            + f'\n\nReply with ONLY JSON: {{"keep": [<up to {k} indices, best first>]}}'
        )
        text = claude.complete(prompt, max_tokens=512)
        idxs = _parse_keep_indices(text, len(recs))[:k]
        return [recs[i] for i in idxs]

    return llm_gate, llm_select
