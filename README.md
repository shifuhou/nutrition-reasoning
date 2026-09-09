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

## How the knowledge graphs are built

The reasoning engine runs over **two knowledge graphs that are merged into one
unified graph** at load time:

```
  KG1  clinical nutrition ontology      KG2  recipes (from new_foods.pkl)
  (cancer → treatment → drug →               (Recipe nodes + ingredients)
   symptom → goal/constraint → food)                 │
            │                                         │  share FoodCategory nodes
            └──────────────► unified_graph.py ◄───────┘
                       (+ per-session Patient overlay)
                                  │
                             recommender.py
```

The two build pipelines live in **`kg_build/`** (one folder per line:
`kg1_clinical/` and `kg2_recipes/`); the **`reasoning/`** package is the runtime
engine that consumes their outputs (`clinical_graph_data.py` + `new_foods.pkl`).

`kg_build/kg1_clinical/kg_schema.py` defines the ontology: 13 node types
(`CancerGroup`, `CancerSubgroup`, `Treatment`, `Drug`, `Symptom`, `NutrientGoal`,
`Constraint`, `FoodCategory`, `Supplement`, `NutritionalRisk`, `AssessmentParam`,
`FeedingRoute`, `ClinicalRationale` + runtime `Patient`/`Recipe`) and ~20
relationship types, each with its valid source/target. The KG1 builder validates
against it.

### KG1 — clinical nutrition graph (`kg_build/kg1_clinical/`)

Sources: the **ICCC-3** childhood-cancer classification (Steliarova-Foucher et al.,
*Cancer* 2005) and the **PAHO/WHO Nutritional Care Guide for Pediatric Cancer**
(2022).

KG1 is built by **schema-guided extraction** — a **hybrid** that keeps the clean
taxonomy deterministic and *extracts the clinical knowledge from the paper with an
LLM*:

- **Frozen** (hand-curated, from `kg_nodes.py`): the ICCC-3 cancer taxonomy
  (`CancerGroup`/`CancerSubgroup` + `has_subgroup`), the `Treatment` anchor nodes,
  and the cancer→treatment (`treated_by`) bridge. A clean external taxonomy where
  extraction would only add noise.
- **Extracted** (LLM, grounded in the PAHO guide PDF): every nutrition
  relationship — `Drug → Symptom` side effects, `Symptom → NutrientGoal /
  Constraint / forbidden & helpful foods`, `NutrientGoal → food`, supplements,
  `NutritionalRisk → feeding-route`, etc.

  How it works: the guide PDF is split into page-chunks and each chunk is sent to
  Bedrock Claude as a native **PDF document block**, with a **schema-derived system
  prompt** (the allowed node types, the relationship types with their valid
  source/target, and the existing canonical node ids as a controlled vocabulary to
  reuse) cached across chunks. The model returns schema-constrained
  `{nodes, edges}` JSON (structured output). Per-chunk results are then merged
  (deduped against the canonical vocabulary, accent-insensitively, so foods stay in
  Spanish and bridge to recipes), validated with `validate_graph()`, and
  **repaired** — dangling edges and edges whose endpoint types violate the ontology
  are dropped and reported. Every extracted node/edge carries `source_pages`
  provenance.

```bash
python -m kg_build.kg1_clinical.extract_kg               # -> reasoning/clinical_graph_data_extracted.py
python -m kg_build.kg1_clinical.extract_kg --pages 1-12  # cheap single-chunk smoke test (no write)
python -m kg_build.kg1_clinical.extract_kg --model claude-opus
# To adopt the extracted graph as the live one:
python -m kg_build.kg1_clinical.extract_kg --out reasoning/clinical_graph_data.py
```

By default the extractor writes to `clinical_graph_data_extracted.py` and never
clobbers the in-use `clinical_graph_data.py`. It needs Bedrock creds in the
repo-root `.env` (same as the LLM hooks) and `PyPDF2`.

### KG2 — recipe graph (`kg_build/kg2_recipes/` → `reasoning/unified_graph.py`)

**Source: the Mexican food-composition database `TABLAS_ALIMENTOS.pdf`** (~600
pages). `build_dataset.py` (a faithful port of `build_dataset.ipynb`) extracts its
food rows with pdfplumber (pages 30–629, three crops per page) into `foods.pkl` —
**1672 entries** with the full nutrient columns (and dumps the raw pre-recon
pdfplumber tables to `tables.pkl`). Those rows carry nutrient data but no culinary
metadata, so `enrich_recipes.py` then asks Bedrock Claude (as a "Mexican
home-cooking expert") to infer each food's Spanish `main_ingredients` /
`cooking_methods` / `seasonings`; the first **100** enriched rows are saved as
`new_foods.pkl` — the runtime KG2 source (identical to `data.pkl`'s `new_recipes`).

`UnifiedGraph.build()` consumes `new_foods.pkl`:

1. loads KG1 (`CLINICAL_GRAPH`),
2. creates one `Recipe` node per recipe, and
3. for each `main_ingredient`, resolves it to an existing `FoodCategory` (exact
   then accent-insensitive fuzzy match) **or auto-creates** an `auto_*`
   `FoodCategory` node, then links `Recipe —contains→ FoodCategory`.

The recipe layer therefore welds onto KG1 through **shared `FoodCategory` nodes** —
that bridge is what lets a Patient→Symptom→…→FoodCategory clinical path reach a
concrete recipe. At query time `inject_patient()` overlays a per-session `Patient`
node (diagnosis, symptoms, treatment, likes/dislikes/allergies, plus a WHO
weight-for-age z-score → `NutritionalRisk`) without mutating the base graph.

## Layout

Two build pipelines in `kg_build/` produce the data; the `reasoning/` engine
consumes it.

```
kg_build/                            ── the two graph-build pipelines ──
  kg1_clinical/                      LINE 1 · clinical KG from the papers
    kg_schema.py                       ontology: node/relationship types + validation
    kg_nodes.py / kg_nodes_part2.py    frozen ICCC-3 taxonomy + treatment anchors
    extract_kg.py                      PAHO guide PDF --(LLM)--> reasoning/clinical_graph_data.py
    build_kg.py                        legacy rule-based draft (superseded by extract_kg.py)
  kg2_recipes/                       LINE 2 · recipes from the food-composition tables
    build_dataset.py                   TABLAS_ALIMENTOS.pdf --(pdfplumber)--> foods.pkl (+ tables.pkl)
    enrich_recipes.py                  foods.pkl --(LLM)--> new_foods.pkl (+ data.pkl)

reasoning/                           ── the runtime engine ──
  clinical_graph_data.py             KG1 data (CLINICAL_GRAPH), produced by LINE 1
  unified_graph.py                   merges KG1 + recipes (KG2) + per-session Patient overlay
  recommender.py                     META_PATHS beam search + scoring + LLM hooks
  llm.py                             Bedrock Claude recommender hooks + extraction client

data & sources (repo root)
  ICCC-3 ….pdf, Nutritional Care Guide ….pdf   LINE 1 inputs (papers)
  TABLAS_ALIMENTOS.pdf                          LINE 2 input (food-composition database)
  tables.pkl / foods.pkl                        LINE 2 intermediates
  new_foods.pkl / data.pkl                      LINE 2 output (what unified_graph.py loads)
  static/data/who/growth_data.json              WHO weight-for-age LMS tables (z-score → risk)
```

## Usage

```bash
pip install -r requirements.txt
python example.py
```

## Web UI

An interactive demo (a **FastAPI** JSON/NDJSON API + a static single-page front
end) with five views:

- **Chat** — a natural-language assistant (see below).
- **Recommendations** — enter a patient profile and run the recommender.
- **Reasoning graph** — the paths behind the current result (vis-network, LR
  layout); click a recipe to isolate its paths.
- **Meta-paths** — the Patient→Recipe templates + edge-weight table.
- **KG explorer** — the clinical graph (toggle recipe / clinical layers).

```bash
./start.sh                    # background, http://127.0.0.1:39247
python -m web.server 8080     # or run in the foreground on a custom port
```

The web layer keeps a clean **front/back split** (the reasoning core in
`reasoning/` stays stdlib-only):

```
web/
  server.py        FastAPI app — routing only
  services.py      backend logic (recommenders, chat engine, API payloads)
  chat.py          chat orchestration (read -> reason -> reply)
  prompts.py       chat prompt templates
  static/
    index.html     structure only
    css/styles.css
    js/            config · api · graph · kg · recommend · meta · chat · main
```

The LLM judgment toggle (Bedrock Claude, see below) is enabled automatically
when credentials are available; otherwise it runs the deterministic pipeline.

> The front end loads cytoscape.js + vis-network + marked from a CDN, so the
> browser needs internet the first time. The backend needs `fastapi` + `uvicorn`
> (web layer) and `boto3` (the LLM steps); the reasoning engine itself needs
> nothing.

### Harness demo (`/demo`)

A presentation view of the **agent harness itself** (the "🎬 Demo" link in the
header). Three columns: the patient profile, the chat with one card per tool
call, and the harness view — an agent-loop diagram whose current stage runs a
marquee while the loop is in it, a compact reasoning graph that lights up what
the tool pulled out of the knowledge graph, and the registered tools shown in
the harness's neutral shape plus the Anthropic and OpenAI wire formats.

It runs **without model credentials**: pick a scripted scenario
(`web/scripted.py`) and the model's decisions are replayed while every tool
executes for real over the real graph. With `.env` present, "Live LLM" drives
the same animation from the real provider.

| Scenario | What it shows |
|---|---|
| `general` | a non-food question: routed straight to a reply, no agent loop |
| `happy` | one `search_and_score`, then the model answers |
| `followup` | search, then `get_reasoning_path` for one result in the same turn |
| `followup2` | a follow-up turn that reuses the previous turn's search (client echoes it back as `last_search_result`) |
| `price` | `check_price` with no prior search |
| `repeat` | stopping policy: an identical call is refused (`repeated_call`) |
| `budget` | stopping policy: the tool-call budget runs out (`tool_call_budget`) |
| `bad_args` | a schema-invalid call is reported back to the model, which recovers |

The animation is driven by **phase events** on the existing NDJSON chat
stream, emitted at the entry of each stage (nothing in the loop branches on
them):

| `phase` | extra keys |
|---|---|
| `routing` | `intent`, `intent_symptoms` |
| `decision` | `iteration` |
| `tool_call` | `iteration`, `call_id`, `tool`, `args` |
| `tool_exec` | `call_id`, `tool` |
| `tool_result` | `call_id`, `tool`, `ok`, `summary`, `error` |
| `loop_check` | `iteration`, `continue`, `stop_reason` (`final_answer`, `repeated_call`, `no_progress`, `tool_call_budget`, `max_iterations`, `time_budget`, `provider_error`) |
| `respond` | `mode` (`recommend`/`general`), `grounded` |

The `recommendations` event now also carries `tool` and `call_id`.
`POST /api/chat` accepts two optional fields: `scenario` (a scripted replay)
and `last_search_result` (the previous turn's search payload, for cross-turn
follow-ups). `GET /api/tools` returns the tool registry in all three formats.

```bash
pip install pytest && python -m pytest tests   # event-sequence tests, no credentials
```

### Chat

The **Chat** tab is a small conversational front-end over the same engine. One
turn runs three steps (`web/chat.py`):

1. **read** — an LLM call turns the running conversation into a structured
   patient profile and an intent (`recommend` or `general`);
2. **reason** — for a `recommend` intent, the deterministic meta-path engine
   produces ranked recipes with their reasoning paths;
3. **reply** — a second LLM call writes a warm, grounded answer.

The server streams these as **NDJSON** events (`status` / `profile` /
`recommendations` / `message`) from `POST /api/chat`, so the UI shows progress
live, mirrors the extracted profile into the manual form, renders recipe cards,
and lights up the **Reasoning graph** tab with the same recommendations. Chat
needs Bedrock credentials; without them the tab is disabled and the deterministic
tabs still work. Conversation + profile persist in the browser's localStorage.

### LLM hooks (Bedrock Claude)

`reasoning/llm.py` wires the final-step **judgment** (`llm_select`) to AWS Bedrock
Claude Sonnet 4.5 — see [Why the LLM judges only at the end](#why-the-llm-judges-only-at-the-end).
It reads credentials from a gitignored `.env` at the repo root
(`AWS_BEARER_TOKEN_BEDROCK`, `AWS_REGION`) and needs `boto3` (`pip install boto3`).
The mid-search `llm_gate` is off by default (`make_bedrock_hooks(use_gate=True)`
to enable). Both hooks fall back to deterministic behaviour on any error.

## Rebuilding the graph data

The repo ships pre-built data (`clinical_graph_data.py`, `new_foods.pkl`), so the
recommender runs without rebuilding anything. To regenerate from source, run the
two pipelines from the repo root (both need Bedrock creds in `.env`):

```bash
# LINE 1 — KG1 (clinical) from the PAHO guide PDF
python -m kg_build.kg1_clinical.extract_kg                                          # -> clinical_graph_data_extracted.py
python -m kg_build.kg1_clinical.extract_kg --out reasoning/clinical_graph_data.py   # adopt as the live KG

# LINE 2 — KG2 (recipes) from the food-composition tables
python -m kg_build.kg2_recipes.build_dataset      # TABLAS_ALIMENTOS.pdf --(pdfplumber)--> foods.pkl
python -m kg_build.kg2_recipes.enrich_recipes     # foods.pkl --(LLM)--> new_foods.pkl
```

## License

TODO
