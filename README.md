# Nutrition Reasoning Engine

A self-contained **knowledge-graph + meta-path** reasoning engine that recommends
pediatric-oncology recipes for a patient and explains *why* each recipe is
recommended as an interpretable path through a clinical knowledge graph.

This was extracted from a larger nutrition chatbot so the reasoning core can be
developed and tested on its own.

## What it does

Given a patient profile (age, sex, weight, diagnosis, symptoms, food
likes/dislikes/allergies), it returns ranked recipes, each backed by one or more
**reasoning paths** of the form:

```
Patient → Symptom → (ClinicalRationale) → Constraint → FoodCategory → Recipe
```

## How a reasoning path is found

1. **Hard filter** — drop recipes containing an allergen or a forbidden food.
2. **Meta-path beam search** — only a fixed set of typed templates may connect a
   Patient to a Recipe (see `META_PATHS` in `reasoning/recommender.py`). The beam
   expands one edge per round; recipes are terminal.
3. **Frontier prune** — when the in-flight frontier exceeds `beam_k1` (default
   20), it is pruned to `beam_k2` (default 5), deterministically by edge-weight
   score. (An `llm_gate` can be wired here, but it is **off by default** — see
   below.)
4. **Recipe-level scoring** — group paths per recipe, sum top diverse paths, add a
   multi-anchor coverage bonus.
5. **LLM judgment (final step)** — keep a deterministic top-N (default 20), then
   let the LLM make a single **judgment** over the now-complete reasoning: it
   reads each candidate's full reasoning chains and keeps only the recipes whose
   rationale soundly justifies recommending them (it may keep fewer than N).

### Why the LLM judges only at the end

By the final step the meta-path search has already materialized and scored every
reasoning chain — *the rationale is fixed and on display*. That is the natural
moment for the LLM to act: not to invent reasoning, but to **judge** the
reasoning that is already there. Pruning the beam frontier mid-search (step 3),
by contrast, happens before a path's reasoning is complete, so that step is left
to the deterministic edge-weight score by default.

### LLM hooks

Both hooks fall back to deterministic behaviour on any error, so the LLM can
never break or block the pipeline:

```python
from reasoning import Recommender
from reasoning.llm import make_bedrock_hooks

gate, judge = make_bedrock_hooks()              # gate is None; judge runs at the end
rec = Recommender(llm_gate=gate, llm_select=judge)

# Opt back into the mid-search gate if you really want it:
gate, judge = make_bedrock_hooks(use_gate=True)
```

The raw callable contract (wire your own if you like):

```python
rec = Recommender(
    llm_gate=lambda pv, frontier, k2: ...,    # (optional) prune frontier to k2 mid-search
    llm_select=lambda pv, recs, k: ...,       # final judgment over complete reasoning
)
```

## Layout

```
reasoning/
  kg_nodes.py / kg_nodes_part2.py   node definitions (source of truth)
  build_kg.py                       assembles nodes + edges -> clinical_graph_data.py
  kg_schema.py                      graph validation
  clinical_graph_data.py            generated clinical KG (CLINICAL_GRAPH)
  unified_graph.py                  clinical KG + recipes + per-session Patient overlay
  recommender.py                    META_PATHS beam search + scoring + LLM hooks
new_foods.pkl                       recipe data
static/data/who/growth_data.json    WHO weight-for-age LMS tables (z-score → risk)
```

## Usage

```bash
pip install -r requirements.txt
python example.py
```

## Web UI

An interactive demo (stdlib `http.server` + a single HTML page) lets you enter a
patient profile, run the recommender, and visualize the reasoning paths over the
clinical KG. Four views: ranked **Recommendations**, an interactive **Reasoning
graph** (click a recipe to isolate its paths), the **Meta-path** templates +
edge-weight table, and a **KG explorer** of the clinical graph.

```bash
python -m web.server          # http://127.0.0.1:8000
python -m web.server 8080     # custom port
```

The LLM judgment toggle (Bedrock Claude, see below) is enabled automatically
when credentials are available; otherwise it runs the deterministic pipeline.

> Graph rendering loads cytoscape.js + vis-network from a CDN, so the browser
> needs internet the first time. The Python backend has no third-party dependency
> beyond `boto3`, which is only needed for the LLM judgment.

### LLM hooks (Bedrock Claude)

`reasoning/llm.py` wires the final-step **judgment** (`llm_select`) to AWS Bedrock
Claude Sonnet 4.5 — see [Why the LLM judges only at the end](#why-the-llm-judges-only-at-the-end).
It reads credentials from a gitignored `.env` at the repo root
(`AWS_BEARER_TOKEN_BEDROCK`, `AWS_REGION`) and needs `boto3` (`pip install boto3`).
The mid-search `llm_gate` is off by default (`make_bedrock_hooks(use_gate=True)`
to enable). Both hooks fall back to deterministic behaviour on any error.

Regenerate the clinical KG data after editing node definitions:

```bash
python -m reasoning.build_kg
```

## License

TODO
