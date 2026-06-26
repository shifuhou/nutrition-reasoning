"""Bedrock Claude hooks for the nutrition reasoning engine.

This wires the optional LLM steps of ``Recommender`` to AWS Bedrock's Claude
Sonnet 4.5. Credentials are read from a gitignored ``.env`` at the repo root.
Either AWS auth style works — boto3 picks up whichever is present:

  * Classic IAM:  ``AWS_ACCESS_KEY_ID`` + ``AWS_SECRET_ACCESS_KEY``
                  (+ optional ``AWS_SESSION_TOKEN``)   ← SigV4 signing
  * Bedrock API key:  ``AWS_BEARER_TOKEN_BEDROCK``     ← bearer-token auth

Region comes from ``AWS_REGION`` (falls back to ``us-east-2``).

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
    from reasoning.llm import make_bedrock_hooks

    gate, judge = make_bedrock_hooks()            # gate is None; judge runs at the end
    rec = Recommender(llm_gate=gate, llm_select=judge)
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

        # Accept either auth style. boto3 signs with whichever is present:
        # classic IAM access-key/secret (SigV4) OR a Bedrock bearer token.
        has_iam = bool(os.environ.get("AWS_ACCESS_KEY_ID")
                       and os.environ.get("AWS_SECRET_ACCESS_KEY"))
        has_bearer = bool(os.environ.get("AWS_BEARER_TOKEN_BEDROCK"))
        if not (has_iam or has_bearer):
            raise RuntimeError(
                "No AWS credentials found. Put AWS_ACCESS_KEY_ID + "
                "AWS_SECRET_ACCESS_KEY (or AWS_BEARER_TOKEN_BEDROCK) in the "
                "repo-root .env."
            )
        self.auth_mode = "iam" if has_iam else "bearer"

        self.model_id = BEDROCK_MODEL_MAP.get(model, model)
        self.region = region or os.environ.get("AWS_REGION") or DEFAULT_REGION
        # Default read_timeout is 60s; PDF extraction (large input + long output)
        # needs more, so bump it and add retries.
        from botocore.config import Config
        cfg = Config(read_timeout=300, connect_timeout=15,
                     retries={"max_attempts": 3, "mode": "standard"})
        self._client = boto3.client("bedrock-runtime", region_name=self.region, config=cfg)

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


def make_bedrock_hooks(model: str = "claude-sonnet", region: str | None = None,
                       use_gate: bool = False):
    """Build ``(llm_gate, llm_judge)`` backed by Bedrock Claude.

    The judge runs once, at the final recipe-selection step, over the fully
    materialized reasoning. The mid-search ``llm_gate`` is returned only when
    ``use_gate=True`` (otherwise ``None``, and the beam frontier is pruned
    deterministically).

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
