"""
enrich_recipes.py — LLM enrichment step that turns foods.pkl into new_foods.pkl.

`build_dataset.py` extracts the raw food-composition rows (foods.pkl) from
TABLAS_ALIMENTOS.pdf. Those rows have nutrient columns but no culinary metadata.
This script asks Bedrock Claude — as a "Mexican home-cooking expert" — to infer,
for each food, its typical Spanish `cooking_methods`, `main_ingredients`, and
`seasonings`, and merges those three fields into the row. The first `--limit`
rows (default 100) become `new_foods.pkl`, the file `reasoning/unified_graph.py`
loads as the KG2 recipe source.

It also writes `data.pkl = (new_recipes, cooking_methods, main_ingredients,
seasonings)` — the enriched rows plus inverted `field-value -> [recipe indices]`
indexes — to match the original pipeline.

This is a faithful port of the enrichment loop in the original `test.ipynb`
(the `gen_recipe` prompt is inlined below). Build-time only; needs Bedrock creds
in the repo-root `.env` (same as the LLM hooks).

Run from the repo root:
    python -m kg_build.kg2_recipes.enrich_recipes              # foods.pkl -> new_foods.pkl (+ data.pkl)
    python -m kg_build.kg2_recipes.enrich_recipes --limit 100 --model claude-sonnet
"""
import argparse
import json
import pickle
import re

from reasoning.llm import BedrockClaude

# Inlined from the original prompts.py (gen_recipe). {food_item_json} is filled
# per row; the doubled braces are a literal JSON template for the model.
GEN_RECIPE = """
You are a Mexican home-cooking expert and nutrition assistant.

Given the following food item from a Mexican nutrition table:
{food_item_json}

Using ONLY the fields "tipo_es", "desc_es", and "scientific_name", infer three things:
1) Simple Mexican cooking methods
2) Typical main raw ingredients
3) Typical seasonings (condiments)

Strict requirements:
- Treat this as part of a Mexican-style recipe.
- All outputs must be in Spanish.
- Each item must be only 1–2 words.
- Return ONLY a JSON object with THREE keys:
    "cooking_methods": list of 1–3 short Spanish phrases
    "main_ingredients": list of 1–5 short Spanish phrases
    "seasonings": list of 1–5 short Spanish phrases
- Use generic, widely used Mexican ingredients and condiments (e.g., "aceite vegetal", "sal", "ajo", "cebolla", "chile", "limón").
- Avoid regional dish names, brand names, and long phrases.
- If unsure, keep the lists simple and generic (but not empty).
- Do NOT add any explanation, text, or formatting — only valid JSON.

Now generate the JSON response.
Output MUST be valid JSON (no explanation, no comments):
{{
    "cooking_methods": [],
    "main_ingredients": [],
    "seasonings": []
}}"""

FIELDS = ("cooking_methods", "main_ingredients", "seasonings")


def parse_json(text):
    """Pull a JSON object out of the model reply (tolerating ``` fences)."""
    if not text:
        return None
    if "```" in text:
        m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
        if m:
            text = m.group(1)
    s, e = text.find("{"), text.rfind("}")
    if s == -1 or e == -1:
        return None
    try:
        return json.loads(text[s:e + 1])
    except json.JSONDecodeError:
        return None


def enrich(foods, limit, model):
    """For the first `limit` food rows, add cooking_methods / main_ingredients /
    seasonings via the LLM. foods.pkl elements are single-item [dict] lists."""
    claude = BedrockClaude(model=model)
    out = []
    for i, row in enumerate(foods):
        if limit and i >= limit:
            break
        rec = row[0] if isinstance(row, list) else row
        prompt = GEN_RECIPE.format(food_item_json=str(rec))
        result = parse_json(claude.complete(prompt, max_tokens=1024)) or {}
        rec.update({k: result.get(k, []) for k in FIELDS})
        out.append(rec)
        print(f"  [{i}] {rec.get('desc_es')}: "
              f"{len(rec['main_ingredients'])} ingredients, "
              f"{len(rec['cooking_methods'])} methods, "
              f"{len(rec['seasonings'])} seasonings")
    return out


def build_indexes(recipes):
    """field-value -> [recipe indices], one dict per enriched field."""
    idx = {f: {} for f in FIELDS}
    for i, rec in enumerate(recipes):
        for f in FIELDS:
            for val in rec.get(f, []):
                idx[f].setdefault(val, []).append(i)
    return idx["cooking_methods"], idx["main_ingredients"], idx["seasonings"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="foods.pkl")
    ap.add_argument("--out", default="new_foods.pkl")
    ap.add_argument("--data-out", default="data.pkl")
    ap.add_argument("--limit", type=int, default=100, help="rows to enrich (0 = all)")
    ap.add_argument("--model", default="claude-sonnet")
    args = ap.parse_args()

    with open(args.inp, "rb") as f:
        foods = pickle.load(f)
    print(f"Loaded {len(foods)} rows from {args.inp}; enriching {args.limit or len(foods)} ...")

    new_recipes = enrich(foods, args.limit, args.model)

    with open(args.out, "wb") as f:
        pickle.dump(new_recipes, f)
    print(f"Wrote {args.out} ({len(new_recipes)} enriched recipes)")

    cm, mi, se = build_indexes(new_recipes)
    with open(args.data_out, "wb") as f:
        pickle.dump((new_recipes, cm, mi, se), f)
    print(f"Wrote {args.data_out} (recipes + inverted indexes)")


if __name__ == "__main__":
    main()
