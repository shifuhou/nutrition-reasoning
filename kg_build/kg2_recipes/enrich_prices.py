"""
enrich_prices.py — Mexican grocery price/brand enrichment for KG2 ingredients.

`enrich_recipes.py` adds `main_ingredients` (Spanish, 1-2 word strings) to each
recipe in `new_foods.pkl`. This script prices each *unique* ingredient (~48
strings across the 100 enriched recipes) against real price data from
PROFECO's "Quién es Quién en los Precios" (QQP) — Mexico's federal
consumer-protection agency's price-comparison program, which records real
per-store, per-brand prices across chains including Walmart, Soriana,
Chedraui, Bodega Aurrera, and La Comer.

Data source: PROFECO's own bulk **open-data download** (not a live API — an
earlier reverse-engineered live endpoint chain this script originally targeted
was retired when PROFECO relaunched the QQP site in March 2025; no live
per-query API replacement could be found). PROFECO publishes an annual
national price-observation dataset as a RAR archive of monthly CSVs at
https://datos.profeco.gob.mx/datos_abiertos/qqp.php — this script downloads
that archive once (cached locally), extracts only the most recent `--months`
of CSVs, and streams them looking for rows in `--city` whose `producto`
matches one of our ingredients.

Requires a system RAR-extraction tool on PATH — `bsdtar` (ships with macOS/BSD,
`libarchive-tools` on Debian/Ubuntu) or `unar` (Homebrew: `brew install unar`).
Neither is a Python package; there is no pure-stdlib way to read RAR archives.
If no tool is found, or the download/extraction fails for any reason, every
ingredient degrades to a clearly-marked `source: "unavailable"` record rather
than crashing the run.

Known upstream data-quality caveat: PROFECO's CSV export replaces accented
characters with a literal `?` (e.g. "azúcar" appears as "Az?car", confirmed at
the byte level) — matching treats a lone `?` as a single-character wildcard to
route around this rather than silently failing to match "azúcar", "maíz", etc.

Wiring this price data into the reasoning graph (`reasoning/unified_graph.py`)
is a separate, later step; this script only produces the enrichment artifacts.

Some ingredients (raw commodities like "trigo", "cal", "nixtamal") genuinely
aren't tracked by PROFECO's survey at all — checked against two other real
Mexican price sources (SNIIM wholesale market reports, Open Food Facts' Open
Prices) and neither covers them either; it's a real gap in what gets surveyed,
not a bug. `--llm-fallback` optionally fills *only* those specific gaps (never
ingredients that failed for pipeline reasons like a missing RAR tool or no
network) with an LLM-estimated price via the same `BedrockClaude` hook
`enrich_recipes.py` uses. Estimates are tagged `source: "llm_estimate"` and
kept structurally distinct from real `"qqp_bulk"` observations — anything
downstream must check that field rather than assume every record is a real
market price.

Writes:
    ingredient_prices.pkl  — flat {ingredient: price_record} dict
    data.pkl                — extends the 4-tuple written by enrich_recipes.py
                              to 5 elements: (new_recipes, cooking_methods_idx,
                              main_ingredients_idx, seasonings_idx,
                              ingredient_prices)

Run from the repo root:
    python -m kg_build.kg2_recipes.enrich_prices
    python -m kg_build.kg2_recipes.enrich_prices --dry-run --limit 5
    python -m kg_build.kg2_recipes.enrich_prices --city "Guadalajara" --months 2
    python -m kg_build.kg2_recipes.enrich_prices --offline   # no network, all fallback records
    python -m kg_build.kg2_recipes.enrich_prices --llm-fallback   # estimate the real gaps via LLM
"""
import argparse
import csv
import datetime
import io
import json
import os
import pickle
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request

# PROFECO open-data download tokens (from https://datos.profeco.gob.mx/datos_abiertos/qqp.php).
# Each year's dataset has its own stable `t=` token; add new years here as PROFECO publishes them.
DATASET_TOKENS = {
    2024: "2de3505b2d37e7db72557a09262d95c5",
    2025: "b9540b181657c2bc7735892091e81f96",
    2026: "9d62040eae6dcc63e36b8ac821427647",
}
DOWNLOAD_BASE = "https://datos.profeco.gob.mx/datos_abiertos/file.php"

CSV_NAME_RE = re.compile(r"(\d{2})-(\d{4})_Q([12])\.csv$", re.IGNORECASE)


def _today() -> str:
    return datetime.date.today().isoformat()


def _normalize(s: str) -> str:
    """Lowercase, strip accents, collapse whitespace — for fuzzy ingredient matching."""
    if not s:
        return ""
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower().strip()
    s = re.sub(r"\s+", " ", s)
    return s


# ============================================================
# Archive download
# ============================================================

def download_archive(year, dest_path, *, timeout, retries, backoff):
    token = DATASET_TOKENS.get(year)
    if not token:
        raise RuntimeError(f"no known QQP open-data token for year {year}; update DATASET_TOKENS")
    url = f"{DOWNLOAD_BASE}?t={token}"

    last_exc = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nutrition-reasoning/enrich_prices"})
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as f:
                shutil.copyfileobj(resp, f)
            return
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_exc = e
            if os.path.exists(dest_path):
                os.remove(dest_path)
            if attempt < retries:
                time.sleep(backoff * (attempt + 1))
    raise RuntimeError(f"failed to download QQP {year} archive after {retries + 1} attempt(s): {last_exc}")


# ============================================================
# RAR extraction (system tool required — no pure-stdlib RAR reader)
# ============================================================

def find_rar_tool():
    if shutil.which("bsdtar"):
        return "bsdtar"
    if shutil.which("unar"):
        return "unar"
    return None


def list_archive_entries(archive_path, tool):
    if tool == "bsdtar":
        out = subprocess.run(["bsdtar", "-tf", archive_path], capture_output=True, text=True, check=True)
        return [line.strip() for line in out.stdout.splitlines() if line.strip()]
    if tool == "unar":
        out = subprocess.run(["lsar", archive_path], capture_output=True, text=True, check=True)
        return [line.strip() for line in out.stdout.splitlines()[1:] if line.strip()]
    raise RuntimeError(f"unsupported rar tool: {tool!r}")


def open_archive_entry_stream(archive_path, entry, tool):
    """Return (process_or_None, text_file_object) streaming one archive entry's decoded content.
    Caller must close the file object (and .wait() the process, if any) when done."""
    if tool == "bsdtar":
        proc = subprocess.Popen(["bsdtar", "-xOf", archive_path, entry], stdout=subprocess.PIPE)
        return proc, io.TextIOWrapper(proc.stdout, encoding="utf-8-sig", errors="replace", newline="")
    if tool == "unar":
        tmp_dir = tempfile.mkdtemp(prefix="qqp_extract_")
        subprocess.run(["unar", "-f", "-o", tmp_dir, archive_path, entry], capture_output=True, check=True)
        f = open(os.path.join(tmp_dir, entry), "r", encoding="utf-8-sig", errors="replace", newline="")
        return None, f
    raise RuntimeError(f"unsupported rar tool: {tool!r}")


def select_recent_entries(entries, months):
    """Group CSV entries by (year, month) and return the `months` most recent months' files."""
    grouped = {}
    for e in entries:
        m = CSV_NAME_RE.search(e)
        if not m:
            continue
        mm, yyyy, _q = m.groups()
        grouped.setdefault((int(yyyy), int(mm)), []).append(e)
    if not grouped:
        return []
    latest_keys = sorted(grouped.keys(), reverse=True)[:months]
    selected = []
    for k in latest_keys:
        selected.extend(sorted(grouped[k]))
    return selected


# ============================================================
# Ingredient <-> producto matching
# ============================================================

def build_ingredient_lookup(ingredients):
    return {_normalize(ing): ing for ing in ingredients}


def match_producto(norm_producto, norm_ingredient_lookup):
    """Exact normalized match; else '?' (a corrupted accented char, see module docstring)
    treated as a single-char wildcard; else a word-*prefix* match on the head noun.

    QQP product names are consistently "<head noun> de <modifier>" (e.g. "Manteca de
    Cerdo" = lard, "Chuleta de Cerdo" = pork chop, "Carne de Cerdo" = pork meat — three
    different products that all happen to contain the word "cerdo"). Matching on *any*
    shared word (rather than a shared prefix) previously let "cerdo" (pork meat) claim
    lard and pork-chop rows too, silently corrupting its price average. Anchoring to a
    prefix match means only the head noun decides the match.
    """
    if norm_producto in norm_ingredient_lookup:
        return norm_ingredient_lookup[norm_producto]

    if "?" in norm_producto:
        pattern = re.compile("^" + re.escape(norm_producto).replace(r"\?", ".") + "$")
        for norm_ing, raw_ing in norm_ingredient_lookup.items():
            if pattern.match(norm_ing):
                return raw_ing

    producto_words = norm_producto.split()
    best = None
    for norm_ing, raw_ing in norm_ingredient_lookup.items():
        ing_words = norm_ing.split()
        if not ing_words:
            continue
        if ing_words == producto_words[:len(ing_words)] or producto_words == ing_words[:len(producto_words)]:
            if best is None or len(ing_words) > len(best[0].split()):
                best = (norm_ing, raw_ing)
    return best[1] if best else None


# ============================================================
# Streaming CSV filter + aggregate
# ============================================================

def process_csv_stream(fileobj, target_estado_norm, norm_ingredient_lookup, match_cache, stats):
    reader = csv.reader(fileobj)
    try:
        header = next(reader)
    except StopIteration:
        return

    idx = {name.strip().lower().lstrip("﻿"): i for i, name in enumerate(header)}
    try:
        i_producto = idx["producto"]
        i_marca = idx["marca"]
        i_precio = idx["precio"]
        i_cadena = idx["cadena_comercial"]
        i_estado = idx["estado"]
    except KeyError as e:
        raise RuntimeError(f"unexpected QQP CSV header, missing column {e}")

    needed = max(i_producto, i_marca, i_precio, i_cadena, i_estado)
    for row in reader:
        if len(row) <= needed:
            continue
        if _normalize(row[i_estado]) != target_estado_norm:
            continue

        norm_producto = _normalize(row[i_producto])
        if norm_producto not in match_cache:
            match_cache[norm_producto] = match_producto(norm_producto, norm_ingredient_lookup)
        ingredient = match_cache[norm_producto]
        if ingredient is None:
            continue

        try:
            price = float(row[i_precio])
        except (TypeError, ValueError):
            continue

        entry = stats.setdefault(ingredient, {"prices": [], "brands": set(), "chains": set()})
        entry["prices"].append(price)
        if row[i_marca] and row[i_marca] != "S/M":
            entry["brands"].add(row[i_marca])
        if row[i_cadena]:
            entry["chains"].add(row[i_cadena])


# ============================================================
# Output records
# ============================================================

def fallback_record(ingredient, reason, *, city=None):
    return {
        "ingredient": ingredient,
        "matched": False,
        "city": city,
        "dataset_year": None,
        "months_sampled": None,
        "min_price": None,
        "max_price": None,
        "avg_price": None,
        "currency": "MXN",
        "n_price_points": 0,
        "brands": [],
        "store_chains": [],
        "source": "unavailable",
        "reason": reason,
        "fetched_at": _today(),
    }


def build_records(ingredients, stats, city, year, months_sampled):
    out = {}
    for ing in ingredients:
        s = stats.get(ing)
        if not s or not s["prices"]:
            out[ing] = fallback_record(ing, "no_price_data_in_sample", city=city)
            continue
        prices = s["prices"]
        out[ing] = {
            "ingredient": ing,
            "matched": True,
            "city": city,
            "dataset_year": year,
            "months_sampled": months_sampled,
            "min_price": round(min(prices), 2),
            "max_price": round(max(prices), 2),
            "avg_price": round(sum(prices) / len(prices), 2),
            "currency": "MXN",
            "n_price_points": len(prices),
            "brands": sorted(s["brands"])[:10],
            "store_chains": sorted(s["chains"]),
            "source": "qqp_bulk",
            "reason": None,
            "fetched_at": _today(),
        }
    return out


# ============================================================
# Optional LLM fallback for ingredients PROFECO genuinely doesn't track
# ============================================================

LLM_PRICE_PROMPT = """
Eres un experto en precios de supermercado en México.

¿Cuál es el precio típico (en pesos mexicanos, MXN) de "{ingredient}" en un
supermercado mexicano?

Responde ÚNICAMENTE con un objeto JSON válido con esta forma exacta (sin
explicación, sin texto adicional, sin comentarios):
{{
    "avg_price": <precio promedio típico, número>,
    "min_price": <precio mínimo típico, número>,
    "max_price": <precio máximo típico, número>,
    "brands": [<0 a 3 marcas comunes en México, como strings>],
    "store_chains": [<0 a 3 cadenas de supermercado comunes en México, como strings>]
}}
"""


def _parse_llm_json(text):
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


def llm_estimate_record(claude, ingredient, city):
    result = _parse_llm_json(claude.complete(LLM_PRICE_PROMPT.format(ingredient=ingredient), max_tokens=512)) or {}
    avg = result.get("avg_price")
    if avg is None:
        return fallback_record(ingredient, "llm_estimate_failed", city=city)
    return {
        "ingredient": ingredient,
        "matched": False,
        "city": city,
        "dataset_year": None,
        "months_sampled": None,
        "min_price": result.get("min_price"),
        "max_price": result.get("max_price"),
        "avg_price": avg,
        "currency": "MXN",
        "n_price_points": None,
        "brands": (result.get("brands") or [])[:5],
        "store_chains": (result.get("store_chains") or [])[:5],
        "source": "llm_estimate",
        "reason": "no_real_data_source",
        "fetched_at": _today(),
    }


def apply_llm_fallback(records, args):
    """Estimate prices only for ingredients PROFECO's dataset genuinely doesn't
    track (reason == "no_price_data_in_sample") — never for ingredients that
    failed for pipeline reasons (offline, missing RAR tool, archive download
    failure), since those deserve a real retry, not a guess standing in for one."""
    targets = [ing for ing, rec in records.items() if rec.get("reason") == "no_price_data_in_sample"]
    if not targets:
        return records

    try:
        from reasoning.llm import BedrockClaude
        claude = BedrockClaude(model=args.llm_model)
    except Exception as e:
        print(f"Warning: LLM fallback unavailable ({e}); leaving {len(targets)} ingredient(s) as unavailable.")
        return records

    print(f"LLM fallback: estimating prices for {len(targets)} ingredient(s) with no real QQP data ...")
    for i, ingredient in enumerate(targets):
        city = records[ingredient].get("city")
        try:
            records[ingredient] = llm_estimate_record(claude, ingredient, city)
        except Exception as e:
            print(f"  [{i}] {ingredient}: LLM estimate failed ({e}); leaving as unavailable.")
            continue
        rec = records[ingredient]
        print(f"  [{i}] {ingredient}: {rec['source']} avg={rec['avg_price']}")
    return records


# ============================================================
# Ingredient extraction
# ============================================================

def extract_ingredients(recipes, limit):
    """Deduped (exact-string), sorted main_ingredients across all recipes."""
    seen, ordered = set(), []
    for rec in recipes:
        row = rec[0] if isinstance(rec, list) else rec
        for ing in row.get("main_ingredients") or []:
            if ing not in seen:
                seen.add(ing)
                ordered.append(ing)
    ordered.sort()
    if limit:
        ordered = ordered[:limit]
    return ordered


def _write_outputs(records, args):
    if getattr(args, "llm_fallback", False):
        records = apply_llm_fallback(records, args)

    with open(args.out, "wb") as f:
        pickle.dump(records, f)
    print(f"Wrote {args.out} ({len(records)} ingredient price records)")

    if os.path.exists(args.data_in):
        with open(args.data_in, "rb") as f:
            existing = pickle.load(f)
        base = tuple(existing[:4]) if len(existing) >= 4 else tuple(existing)
        merged = base + (records,)
        with open(args.data_out, "wb") as f:
            pickle.dump(merged, f)
        print(f"Wrote {args.data_out} ({len(merged)}-tuple, added ingredient_prices)")
    else:
        print(f"Warning: {args.data_in} not found; skipped data.pkl merge.")

    n_real = sum(1 for r in records.values() if r["source"] == "qqp_bulk")
    n_estimated = sum(1 for r in records.values() if r["source"] == "llm_estimate")
    n_unavailable = len(records) - n_real - n_estimated
    print(f"Priced {n_real}/{len(records)} ingredients from QQP"
          + (f", {n_estimated} LLM-estimated" if n_estimated else "")
          + f", {n_unavailable} unavailable.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="new_foods.pkl")
    ap.add_argument("--data-in", default="data.pkl")
    ap.add_argument("--data-out", default="data.pkl")
    ap.add_argument("--out", default="ingredient_prices.pkl")
    ap.add_argument("--city", default="Ciudad de México", help="must match a QQP 'estado' value")
    ap.add_argument("--limit", type=int, default=0, help="unique ingredients to price (0 = all)")
    ap.add_argument("--year", type=int, default=datetime.date.today().year)
    ap.add_argument("--months", type=int, default=1, help="most recent N months of data to sample")
    ap.add_argument("--archive-cache-dir", default="qqp_archive_cache")
    ap.add_argument("--refresh-archive", action="store_true")
    ap.add_argument("--rar-tool", choices=["bsdtar", "unar"], default=None,
                     help="override auto-detected extraction tool")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--backoff", type=float, default=2.0)
    ap.add_argument("--dry-run", action="store_true", help="acquire archive + select files, skip full parse")
    ap.add_argument("--offline", action="store_true", help="no network at all; every ingredient falls back")
    ap.add_argument("--llm-fallback", action="store_true",
                     help="estimate prices via LLM for ingredients with no real QQP data "
                          "(tagged source='llm_estimate', never overrides real data or pipeline failures)")
    ap.add_argument("--llm-model", default="claude-sonnet")
    args = ap.parse_args()

    with open(args.inp, "rb") as f:
        recipes = pickle.load(f)
    ingredients = extract_ingredients(recipes, args.limit)
    print(f"Loaded {len(recipes)} recipes from {args.inp}; pricing {len(ingredients)} unique ingredients ...")

    if args.offline:
        print("Offline mode: skipping all QQP archive access.")
        records = {ing: fallback_record(ing, "offline_mode", city=args.city) for ing in ingredients}
        _write_outputs(records, args)
        return

    tool = args.rar_tool or find_rar_tool()
    if tool is None:
        print("Warning: no RAR extraction tool found (looked for bsdtar, unar). Install one "
              "(macOS/BSD: bsdtar ships with the OS; Debian/Ubuntu: `apt install libarchive-tools`; "
              "or `brew install unar`) to enable real price data. Falling back to unavailable records.")
        records = {ing: fallback_record(ing, "no_rar_tool", city=args.city) for ing in ingredients}
        _write_outputs(records, args)
        return

    os.makedirs(args.archive_cache_dir, exist_ok=True)
    archive_path = os.path.join(args.archive_cache_dir, f"QQP_{args.year}.rar")

    try:
        if args.refresh_archive or not os.path.exists(archive_path):
            print(f"Downloading QQP {args.year} open-data archive ...")
            download_archive(args.year, archive_path, timeout=args.timeout, retries=args.retries, backoff=args.backoff)
            print(f"Downloaded to {archive_path} ({os.path.getsize(archive_path):,} bytes)")
        else:
            print(f"Using cached archive {archive_path} ({os.path.getsize(archive_path):,} bytes)")

        entries = list_archive_entries(archive_path, tool)
        csv_entries = select_recent_entries(entries, args.months)
        if not csv_entries:
            raise RuntimeError(f"no CSV entries found in archive for year {args.year}")
        print(f"Sampling {len(csv_entries)} file(s): {', '.join(csv_entries)}")
    except Exception as e:
        print(f"Warning: QQP archive acquisition failed ({e}); falling back to unavailable records for all ingredients.")
        records = {ing: fallback_record(ing, "archive_unavailable", city=args.city) for ing in ingredients}
        _write_outputs(records, args)
        return

    if args.dry_run:
        print(f"Dry run: would sample {len(csv_entries)} file(s) for city={args.city!r}, "
              f"matching against {len(ingredients)} ingredients. Skipping full parse.")
        return

    target_estado_norm = _normalize(args.city)
    norm_lookup = build_ingredient_lookup(ingredients)
    match_cache = {}
    stats = {}

    for i, entry in enumerate(csv_entries):
        print(f"  [{i + 1}/{len(csv_entries)}] scanning {entry} ...")
        proc, stream = open_archive_entry_stream(archive_path, entry, tool)
        try:
            process_csv_stream(stream, target_estado_norm, norm_lookup, match_cache, stats)
        finally:
            stream.close()
            if proc is not None:
                proc.wait()

    records = build_records(ingredients, stats, args.city, args.year, len(csv_entries))
    _write_outputs(records, args)


if __name__ == "__main__":
    main()
