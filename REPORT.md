# Nutrition Reasoning Engine — Project Report

## 1. In one sentence

An **explainable recommender** for pediatric-oncology nutrition: given a child
cancer patient's profile, it suggests suitable recipes and, for each one, shows a
**step-by-step reasoning path** through a clinical knowledge graph that justifies
*why* the recipe fits this particular patient.

## 2. The problem we're solving

Children undergoing cancer treatment have nutritional needs that are unusually
complex and constantly shifting:

- The **diagnosis** (leukemia, a brain tumor, a bone sarcoma, …) and its
  **treatment** (chemotherapy, radiotherapy, surgery, stem-cell transplant) drive
  specific **side effects** — nausea, mucositis, neutropenia, weight loss — and
  each side effect changes what the child should and shouldn't eat.
- Practical realities matter too: food allergies, the child's likes/dislikes, and
  food-safety constraints (e.g. neutropenic patients must avoid raw/unpasteurized
  foods).

Generic meal recommenders are **black boxes** — they output a dish with no
defensible reason. In a clinical setting that's a non-starter: a dietitian or
parent needs to understand and trust *why* a recommendation was made, grounded in
the actual clinical guidelines.

**Our goal:** recommendations that are (a) clinically grounded in authoritative
sources and (b) fully **interpretable** — every suggestion comes with the exact
chain of reasoning behind it.

## 3. What the system does

**Input** — a patient profile: age, sex, weight, diagnosis, current symptoms,
current treatment, plus food allergies / likes / dislikes.

**Output** — a ranked list of recipes, each annotated with one or more **reasoning
paths**, e.g.:

```
Patient → Náuseas (symptom) → Sabor Suave (bland-diet constraint)
        → Arroz (food) → "Arroz, cocido" (recipe)
```

i.e. *"this child has nausea; nausea calls for a bland diet; rice is compatible
with a bland diet; this recipe is rice-based — so it's recommended."*

The engine also hard-blocks any recipe containing an allergen or a clinically
forbidden food, and factors in WHO weight-for-age z-scores to flag undernutrition
risk.

## 4. The key idea: graph reasoning, not a black box

The system is built around a **clinical knowledge graph** + **meta-path reasoning**
rather than an opaque model:

1. Knowledge is encoded as a typed graph (cancers, treatments, drugs, symptoms,
   nutrient goals, dietary constraints, foods, recipes, …).
2. A recommendation is a **typed path** from the patient to a recipe. Only a fixed
   set of clinically meaningful path *templates* (meta-paths) are allowed, so every
   path means something concrete.
3. The reasoning is therefore **transparent and auditable by construction** — the
   path *is* the explanation.

**Where the LLM fits — deliberately at the edges, never as the black box:**

- **Building the graph (offline):** an LLM reads the source clinical guideline PDF
  and extracts relationships, but it is **constrained by a fixed ontology** (it may
  only emit node/edge types that exist in the schema, and every output is
  validated). Output that violates the ontology is dropped.
- **Final ranking (online):** after the deterministic search has produced and
  scored the candidate reasoning paths, the LLM acts once as a **judge** — it reads
  the already-complete reasoning and keeps the best-justified recipes. It never
  *invents* reasoning, and if it errors the engine falls back to the deterministic
  result. **The LLM can never break or silently drive the pipeline.**

## 5. The two knowledge graphs

The engine runs over **two knowledge graphs merged into one** at load time.

```
  KG1  clinical nutrition ontology        KG2  recipes
  (cancer → treatment → drug →                 (one node per dish + its
   symptom → goal/constraint → food)            ingredients)
            │                                         │
            └──────────  share FoodCategory  ─────────┘
                                 │
                          unified graph  (+ per-session Patient overlay)
                                 │
                            recommender
```

### KG1 — the clinical graph (what's medically true)

- **Sources:** the **ICCC-3** international childhood-cancer classification
  (Steliarova-Foucher et al., *Cancer* 2005) and the **PAHO/WHO Nutritional Care
  Guide for Pediatric Cancer** (2022).
- **Shape:** **212 nodes, 473 edges** across 13 node types — 12 cancer groups, 47
  cancer subgroups, 6 treatments, 15 drugs, 20 symptoms, 16 nutrient goals, 15
  dietary constraints, 43 food categories, 11 supplements, 6 nutritional-risk
  levels, 8 assessment parameters, 4 feeding routes, 9 clinical-rationale nodes.
- **How it's built (two interchangeable builders that emit the same format):**
  - The **schema-guided extraction** pipeline (`kg_build/kg1_clinical/extract_kg.py`)
    is the direction of the project: it keeps the clean ICCC-3 cancer taxonomy
    hand-frozen and uses **Bedrock Claude** to extract the nutrition relationships
    directly from the PAHO guide PDF — sent as native PDF document blocks, with the
    ontology (allowed node/edge types + valid source/target + controlled vocabulary)
    in the system prompt, returning schema-validated JSON. Results are merged,
    validated, repaired (illegal edges dropped), and carry page-level provenance.
  - An earlier **rule-based draft** (`build_kg.py`) hand-codes the same edges; it is
    what the engine currently ships with and is kept for reference.

### KG2 — the recipe graph (what we can actually cook)

- **Source:** `TABLAS_ALIMENTOS.pdf` — the **Mexican food-composition database**
  (~600 pages of food entries with full nutrient columns).
- **How it's built (two steps):**
  1. `kg_build/kg2_recipes/build_dataset.py` parses the PDF with **pdfplumber** and
     reconstructs **1672 food rows** (`foods.pkl`).
  2. `kg_build/kg2_recipes/enrich_recipes.py` asks **Bedrock Claude** (as a "Mexican
     home-cooking expert") to infer, per food, its typical Spanish
     `main_ingredients`, `cooking_methods`, and `seasonings`. The first **100**
     enriched dishes become `new_foods.pkl`.
- **How it connects to KG1:** each recipe's ingredients are matched (accent-
  insensitively) to existing `FoodCategory` nodes, or new ones are auto-created.
  This shared food layer is the **bridge** that lets a clinical path reach a real
  dish.

### The unified graph (what the recommender sees)

Merging the two yields **348 nodes / 100 recipes**, with **79 food-category nodes**
(43 from the clinical guide + 36 auto-created from recipe ingredients). At query
time a per-session `Patient` node is overlaid with edges for the patient's
diagnosis, symptoms, treatment, food preferences, and inferred nutritional risk —
without mutating the base graph.

## 6. How a recommendation is produced

1. **Hard filter** — drop any recipe containing an allergen or a forbidden food.
2. **Meta-path beam search** — expand typed paths from the Patient toward recipes,
   following only the **6 allowed templates**:
   1. `Patient → Symptom → Constraint → Food → Recipe`
   2. `Patient → Symptom → ClinicalRationale → Constraint → Food → Recipe`
   3. `Patient → Symptom → NutrientGoal → Food → Recipe`
   4. `Patient → Symptom → (helped_by) Food → Recipe`
   5. `Patient → NutritionalRisk → NutrientGoal → Food → Recipe`
   6. `Patient → (likes) Food → Recipe`
3. **Frontier prune** — keep the highest-scoring partial paths (by edge weights).
4. **Recipe-level scoring** — group paths per recipe, sum the top *diverse* paths,
   reward recipes justified by *multiple independent* clinical anchors.
5. **LLM judgment** — the LLM reads each finalist's complete reasoning chains and
   keeps only those whose rationale soundly justifies recommending them.

The result for each recommended recipe is a score **plus** the human-readable
reasoning paths that produced it.

## 7. Data sources

| Source | Role |
|---|---|
| ICCC-3 (Steliarova-Foucher 2005) | childhood-cancer classification → KG1 taxonomy |
| PAHO/WHO Nutritional Care Guide for Pediatric Cancer (2022) | clinical nutrition relationships → KG1 (extracted) |
| TABLAS_ALIMENTOS.pdf (Mexican food-composition tables) | foods/recipes → KG2 |
| WHO weight-for-age LMS tables | z-score → nutritional-risk inference |

## 8. Tech stack

- **Core engine:** pure Python standard library — the recommender, graphs, and
  meta-path search have **no third-party runtime dependencies**.
- **LLM:** AWS **Bedrock Claude (Sonnet 4.5)** — used for the offline graph
  extraction/enrichment and the online final judgment (via `boto3`, credentials in
  a gitignored `.env`). Every LLM step degrades gracefully to deterministic
  behaviour.
- **Build-time tooling:** `pdfplumber` + `pandas` (recipe extraction), `PyPDF2`
  (clinical-PDF chunking).
- **Web UI:** a **FastAPI** JSON/NDJSON API (`web/server.py` + `web/services.py`)
  with a static front end (`web/static/`, cytoscape.js / vis-network / marked) —
  a chat assistant plus tabs to run the recommender and explore the reasoning
  paths and the knowledge graph interactively. The reasoning core stays
  stdlib-only; only the web layer uses a framework.

## 9. Repository structure

Two clearly separated build pipelines produce the data; a runtime engine consumes
it.

```
kg_build/                  ── the two graph-build pipelines ──
  kg1_clinical/            LINE 1 · clinical KG from the papers (schema-guided LLM extraction)
  kg2_recipes/             LINE 2 · recipes from the food-composition tables (pdfplumber + LLM)
reasoning/                 ── the runtime engine ──
  clinical_graph_data.py   KG1 data
  unified_graph.py         KG1 + recipes + per-session Patient overlay
  recommender.py           meta-path beam search + scoring + LLM hooks
  llm.py                   Bedrock Claude client
web/                       interactive demo UI
example.py                 minimal end-to-end run
```

The repo ships pre-built data, so `python example.py` runs the recommender out of
the box; the `kg_build/` pipelines only need to run to regenerate the graphs from
source.

## 10. Status & what's next

**Working today:** end-to-end recommendation with interpretable reasoning paths; a
212-node / 473-edge clinical graph; 100 enriched recipes; an interactive web demo;
LLM judgment with deterministic fallback; and both graph-build pipelines runnable
from source.

**Direction / open items:**

- Move KG1 fully onto the schema-guided extraction output (currently the engine
  ships the hand-curated graph; the extractor is validated but not yet adopted as
  the live KG).
- Scale KG2 beyond the first 100 dishes.
- Add adversarial verification of extracted clinical edges, and broaden the
  ontology where the guideline expresses relationships the current schema can't yet
  hold (e.g. symptom→symptom progressions).

---

*This document is a high-level overview. For developer-facing detail (commands,
module layout, the LLM-hook contract), see [README.md](README.md).*
