"""
extract_kg.py — Schema-guided extraction of the clinical-nutrition KG (KG1) from
the PAHO *Nutritional Care Guide for Pediatric Cancer* PDF.

An LLM-based alternative to the hand-written edge rules in build_kg.py. The split
is HYBRID:

  * FROZEN (hand-curated, imported as-is from kg_nodes.py):
        - ICCC-3 cancer taxonomy:  CancerGroup / CancerSubgroup + has_subgroup
        - Treatment anchor nodes   (Chemotherapy / Radiotherapy / Surgery / HSCT / ...)
        - cancer -> treatment      (treated_by) bridge
    The cancer classification is a clean external taxonomy; LLM extraction would
    add noise, so we keep it deterministic.

  * EXTRACTED (LLM, grounded in the PAHO guide, page by page):
        every nutrition relationship — Drug -> Symptom (side effects),
        Symptom -> NutrientGoal / Constraint / forbidden & helpful Foods,
        NutrientGoal -> Food, Constraint -> Food, Supplements, NutritionalRisk
        -> FeedingRoute / goal, Treatment -> Drug / Constraint, etc.

Extraction is constrained by the ontology in kg_schema.py: the model is given the
node types, the relationship types with their valid source/target, and the
controlled vocabulary (existing canonical node ids) to reuse. It emits nodes +
edges per page-chunk, which are merged, validated with validate_graph(), repaired
(dangling / type-invalid edges dropped), and written in the CLINICAL_GRAPH format
that unified_graph.py and recommender.py consume.

By default this writes to reasoning/clinical_graph_data_extracted.py and does NOT
touch the in-use reasoning/clinical_graph_data.py. To adopt the extracted graph,
pass --out reasoning/clinical_graph_data.py explicitly.

Run (from the repo root):
    python -m kg_build.kg1_clinical.extract_kg              # full extraction -> *_extracted.py
    python -m kg_build.kg1_clinical.extract_kg --pages 1-12 # cheap single-chunk smoke test
    python -m kg_build.kg1_clinical.extract_kg --model claude-opus
    python -m kg_build.kg1_clinical.extract_kg --dry-run    # extract + validate, don't write

Needs PyPDF2 (build-time only) and Bedrock creds in the repo-root .env
(AWS_BEARER_TOKEN_BEDROCK, AWS_REGION) — same as reasoning/llm.py.
"""
import argparse
import base64
import io
import json
import logging
import pathlib
import re
from collections import defaultdict

from PyPDF2 import PdfReader, PdfWriter

from .kg_nodes import CANCER_GROUPS, CANCER_SUBGROUPS, TREATMENTS, DRUGS
from .kg_nodes_part2 import (SYMPTOMS, NUTRIENT_GOALS, CONSTRAINTS, FOOD_CATEGORIES,
                            SUPPLEMENTS, NUTRITIONAL_RISKS, ASSESSMENT_PARAMS,
                            FEEDING_ROUTES)
from .kg_schema import NODE_TYPES, RELATIONSHIP_TYPES, validate_graph
from reasoning.unified_graph import _normalize   # runtime util (accent-insensitive normalize)
from reasoning.llm import BedrockClaude           # runtime Bedrock client

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("extract_kg")

_ROOT = pathlib.Path(__file__).resolve().parents[2]   # repo root
GUIDE_PDF = str(_ROOT / "Nutritional Care Guide for Pediatric Cancer.pdf")
# Write next to the runtime KG; never clobbers the in-use clinical_graph_data.py.
DEFAULT_OUT = str(_ROOT / "reasoning" / "clinical_graph_data_extracted.py")

# ------------------------------------------------------------------
# What is frozen vs extracted
# ------------------------------------------------------------------
EXTRACT_RELATIONS = [
    "uses_drug", "causes_symptom", "drug_interaction", "requires_goal",
    "requires_constraint", "forbids", "helped_by", "found_in", "compatible_with",
    "indicates_risk", "risk_requires_route", "risk_requires_goal", "supplement_for",
    "contraindicated_in", "increases_risk_of", "phase_modifies",
    "manifests_as", "addressed_by",
]
EXTRACT_NODE_TYPES = [
    "Drug", "Symptom", "NutrientGoal", "Constraint", "FoodCategory", "Supplement",
    "NutritionalRisk", "AssessmentParam", "FeedingRoute", "ClinicalRationale",
]
VOCAB_SOURCES = {
    "Treatment (anchor — reuse these ids as edge sources)": TREATMENTS,
    "Drug": DRUGS,
    "Symptom": SYMPTOMS,
    "NutrientGoal": NUTRIENT_GOALS,
    "Constraint": CONSTRAINTS,
    "FoodCategory": FOOD_CATEGORIES,
    "Supplement": SUPPLEMENTS,
    "NutritionalRisk": NUTRITIONAL_RISKS,
    "AssessmentParam": ASSESSMENT_PARAMS,
    "FeedingRoute": FEEDING_ROUTES,
}


# ------------------------------------------------------------------
# Frozen scaffold (cancer taxonomy + treatment bridge)
# ------------------------------------------------------------------
def build_frozen_scaffold():
    nodes = [dict(n) for n in CANCER_GROUPS + CANCER_SUBGROUPS + TREATMENTS]
    edges = []
    for sg in CANCER_SUBGROUPS:
        edges.append({"source": sg["parent_group"], "target": sg["id"], "relation": "has_subgroup"})
    chemo = ["CG_I", "CG_II", "CG_III", "CG_IV", "CG_VI", "CG_VII", "CG_VIII", "CG_IX", "CG_X"]
    radio = ["CG_III", "CG_II", "CG_IV", "CG_VIII", "CG_IX", "CG_X", "CG_XI"]
    surgery = ["CG_III", "CG_IV", "CG_V", "CG_VI", "CG_VII", "CG_VIII", "CG_IX", "CG_X", "CG_XI", "CG_XII"]
    for g in chemo:
        edges.append({"source": g, "target": "Chemotherapy", "relation": "treated_by"})
    for g in radio:
        edges.append({"source": g, "target": "Radiotherapy", "relation": "treated_by"})
    for g in surgery:
        edges.append({"source": g, "target": "Surgery", "relation": "treated_by"})
    for s, t in [("CG_I", "HSCT"), ("CG_II", "HSCT"), ("CG_I", "Corticosteroids"),
                 ("CG_II", "Corticosteroids"), ("CS_Ia", "Corticosteroids"),
                 ("CS_Ia", "Chemotherapy"), ("CS_Ib", "Chemotherapy"), ("CS_Ib", "HSCT")]:
        edges.append({"source": s, "target": t, "relation": "treated_by"})
    return nodes, edges


# ------------------------------------------------------------------
# Prompt construction
# ------------------------------------------------------------------
def build_system_prompt():
    node_lines = [f"  - {t}: {NODE_TYPES[t]['description']}" for t in EXTRACT_NODE_TYPES]
    rel_lines = []
    for r in EXTRACT_RELATIONS:
        rs = RELATIONSHIP_TYPES[r]
        rel_lines.append(
            f"  - {r}: {' | '.join(rs['valid_source'])} -> {' | '.join(rs['valid_target'])}"
            f"  ({rs['description']})")
    vocab_lines = []
    for label, src in VOCAB_SOURCES.items():
        items = ", ".join(f'{n["id"]}("{n.get("label_es") or n["label"]}")' for n in src)
        vocab_lines.append(f"  {label}:\n    {items}")

    return f"""You are a clinical-nutrition knowledge-graph extractor working on the PAHO
"Nutritional Care Guide for Pediatric Cancer". You are given a few pages of the
guide as a PDF and must extract a knowledge graph of NUTRITION relationships that
are explicitly supported by the text (including its tables, e.g. drug side-effect
tables and food-recommendation tables).

OUTPUT: a single JSON object: {{"nodes": [...], "edges": [...]}}.
  node  = {{"id": "...", "type": "...", "label": "...", "label_es": "..."}}
  edge  = {{"source": "<node id>", "target": "<node id>", "relation": "...",
            "note": "<optional short qualifier from the text>"}}

NODE TYPES you may create (do NOT create cancer-classification nodes — those are
handled separately):
{chr(10).join(node_lines)}

RELATIONSHIP TYPES (each line is  relation: allowed source types -> allowed target
types). Only emit edges whose endpoint types match:
{chr(10).join(rel_lines)}

CONTROLLED VOCABULARY — when a concept matches one of these, REUSE its exact id
(this keeps the graph consistent and lets recipes link to food ids). Spanish food
ids/labels matter: foods are matched against recipe ingredients in Spanish. Only
mint a NEW id (lower_snake_case, ascii) for a concept genuinely present in the
text but absent from this list.
{chr(10).join(vocab_lines)}

RULES:
  - Ground every edge in the text on THESE pages. Do not infer from outside
    knowledge; if the page doesn't support it, don't emit it.
  - Reuse canonical ids above for both nodes and edge endpoints. Every edge
    endpoint must be a node id (either canonical, or one you emit in "nodes").
  - Foods: use Spanish ids/labels (e.g. "grasoso", "jengibre", "carne cruda").
  - Treatment ids ("Chemotherapy","Radiotherapy","Surgery","HSCT",
    "Corticosteroids") already exist — use them as sources, don't redefine them.
  - Skip anything about cancer classification, epidemiology, or treatment
    protocols that is not a nutrition relationship.
  - Return ONLY the JSON object, no prose."""


CHUNK_INSTRUCTION = (
    "These are pages {a}-{b} of the guide. Extract every nutrition node and "
    "relationship explicitly supported by the text and tables on these pages, as "
    "the JSON object described in the system prompt."
)

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "nodes": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "type": {"type": "string", "enum": EXTRACT_NODE_TYPES},
                "label": {"type": "string"},
                "label_es": {"type": "string"},
            },
            "required": ["id", "type", "label"], "additionalProperties": False}},
        "edges": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "target": {"type": "string"},
                "relation": {"type": "string", "enum": EXTRACT_RELATIONS},
                "note": {"type": "string"},
            },
            "required": ["source", "target", "relation"], "additionalProperties": False}},
    },
    "required": ["nodes", "edges"], "additionalProperties": False,
}


# ------------------------------------------------------------------
# PDF chunking + parsing
# ------------------------------------------------------------------
def pdf_chunks(path, chunk_pages, only_range=None):
    reader = PdfReader(path)
    n = len(reader.pages)
    lo, hi = only_range if only_range else (1, n)
    hi = min(hi, n)
    p = lo
    while p <= hi:
        end = min(p + chunk_pages - 1, hi)
        writer = PdfWriter()
        for i in range(p - 1, end):
            writer.add_page(reader.pages[i])
        buf = io.BytesIO()
        writer.write(buf)
        yield p, end, base64.standard_b64encode(buf.getvalue()).decode("ascii")
        p = end + 1


def parse_json_blob(text):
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
    except json.JSONDecodeError as exc:
        logger.warning(f"  JSON parse failed: {exc}")
        return None


def extract_chunk(claude, system_blocks, system_plain, b64, a, b, use_structured):
    doc_block = {"type": "document",
                 "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
    content = [doc_block, {"type": "text", "text": CHUNK_INSTRUCTION.format(a=a, b=b)}]
    out_cfg = {"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}} if use_structured else None
    for attempt, (sys_arg, cfg) in enumerate([(system_blocks, out_cfg), (system_plain, None)]):
        try:
            raw = claude.complete_blocks(sys_arg, content, max_tokens=16000, output_config=cfg)
            data = parse_json_blob(raw)
            if data and isinstance(data.get("nodes"), list):
                return data
            logger.warning(f"  pages {a}-{b}: unusable response on attempt {attempt + 1}")
        except Exception as exc:
            logger.warning(f"  pages {a}-{b}: call failed on attempt {attempt + 1}: {exc}")
    return {"nodes": [], "edges": []}


# ------------------------------------------------------------------
# Merge / normalize / validate
# ------------------------------------------------------------------
def build_canonical_index():
    idx = {}
    pools = [CANCER_GROUPS, CANCER_SUBGROUPS, TREATMENTS, DRUGS, SYMPTOMS, NUTRIENT_GOALS,
             CONSTRAINTS, FOOD_CATEGORIES, SUPPLEMENTS, NUTRITIONAL_RISKS,
             ASSESSMENT_PARAMS, FEEDING_ROUTES]
    for pool in pools:
        for nd in pool:
            for key in ("id", "label", "label_es"):
                v = nd.get(key)
                if v:
                    idx.setdefault(_normalize(v), nd["id"])
    return idx


def build_canonical_nodes():
    cn = {}
    for pool in [TREATMENTS, DRUGS, SYMPTOMS, NUTRIENT_GOALS, CONSTRAINTS, FOOD_CATEGORIES,
                 SUPPLEMENTS, NUTRITIONAL_RISKS, ASSESSMENT_PARAMS, FEEDING_ROUTES]:
        for nd in pool:
            cn[nd["id"]] = nd
    return cn


def sanitize_id(raw):
    s = _normalize(raw).replace(" ", "_")
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s or "node"


def merge_extractions(chunk_results, canonical_idx):
    """Node set is driven by what extraction references: canonical vocabulary nodes
    that get used are materialized from their curated definitions; concepts new to
    the paper are minted. Edges (the knowledge) come entirely from extraction."""
    canonical_ids = set(canonical_idx.values())
    canonical_nodes = build_canonical_nodes()
    id_remap, minted, used_canonical = {}, {}, set()
    ref_pages = defaultdict(set)

    def resolve(raw_id, label=None, label_es=None, ntype=None):
        if raw_id in id_remap:
            rid = id_remap[raw_id]
        else:
            rid = None
            for cand in (raw_id, label, label_es):
                if cand and _normalize(cand) in canonical_idx:
                    rid = canonical_idx[_normalize(cand)]
                    break
            if rid is None:
                rid = raw_id if raw_id in canonical_ids else sanitize_id(raw_id)
            id_remap[raw_id] = rid
        if rid in canonical_ids:
            used_canonical.add(rid)
        elif rid not in minted and ntype:
            minted[rid] = {"id": rid, "type": ntype,
                           "label": label or rid, "label_es": label_es or label or rid}
        return rid

    for a, b, res in chunk_results:
        for nd in res.get("nodes") or []:
            if not nd.get("id") or not nd.get("type"):
                continue
            rid = resolve(nd["id"], nd.get("label"), nd.get("label_es"), nd.get("type"))
            ref_pages[rid].add((a, b))

    edge_map, edge_pages = {}, defaultdict(set)
    for a, b, res in chunk_results:
        for ed in res.get("edges") or []:
            if not (ed.get("source") and ed.get("target") and ed.get("relation")):
                continue
            s, t = resolve(ed["source"]), resolve(ed["target"])
            ref_pages[s].add((a, b)); ref_pages[t].add((a, b))
            key = (s, t, ed["relation"])
            if key not in edge_map:
                e = {"source": s, "target": t, "relation": ed["relation"]}
                if ed.get("note"):
                    e["note"] = ed["note"]
                edge_map[key] = e
            edge_pages[key].add((a, b))

    extracted_nodes = []
    for cid in used_canonical:
        nd = dict(canonical_nodes[cid])
        nd["source_pages"] = sorted(f"{a}-{b}" for a, b in ref_pages[cid])
        extracted_nodes.append(nd)
    for rid, nd in minted.items():
        nd["source_pages"] = sorted(f"{a}-{b}" for a, b in ref_pages[rid])
        extracted_nodes.append(nd)
    extracted_edges = []
    for key, e in edge_map.items():
        e["source_pages"] = sorted(f"{a}-{b}" for a, b in edge_pages[key])
        extracted_edges.append(e)
    return extracted_nodes, extracted_edges


def repair(nodes, edges):
    """Drop duplicates, dangling edges, and edges whose endpoint types violate the
    relationship's valid_source/valid_target. Returns (kept, dangling, type_invalid)."""
    ntype = {n["id"]: n["type"] for n in nodes}
    kept, dangling, type_invalid = [], [], []
    seen = set()
    for e in edges:
        key = (e["source"], e["target"], e["relation"])
        if key in seen:
            continue
        seen.add(key)
        if e["source"] not in ntype or e["target"] not in ntype:
            dangling.append(e)
            continue
        rs = RELATIONSHIP_TYPES.get(e["relation"])
        if rs and (ntype[e["source"]] not in rs["valid_source"]
                   or ntype[e["target"]] not in rs["valid_target"]):
            type_invalid.append(e)
            continue
        kept.append(e)
    return kept, dangling, type_invalid


# ------------------------------------------------------------------
# Emit
# ------------------------------------------------------------------
def write_clinical_graph_data(graph, path):
    with open(path, "w", encoding="utf-8") as f:
        f.write('# Clinical Knowledge Graph (KG1)\n')
        f.write('# Cancer taxonomy + treatment bridge: hand-curated (ICCC-3, kg_nodes.py).\n')
        f.write('# Nutrition relationships: EXTRACTED from the PAHO Nutritional Care Guide\n')
        f.write('#   for Pediatric Cancer by extract_kg.py (schema-guided LLM extraction).\n')
        f.write('# Regenerate with: python -m reasoning.extract_kg\n')
        f.write('# Nodes/edges carry "source_pages" provenance for extracted facts.\n\n')
        f.write('CLINICAL_GRAPH = ')
        f.write(json.dumps(graph, indent=2, ensure_ascii=False))
        f.write('\n\nif __name__ == "__main__":\n')
        f.write('    print(len(CLINICAL_GRAPH["nodes"]), "nodes,",'
                ' len(CLINICAL_GRAPH["edges"]), "edges")\n')


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", default=GUIDE_PDF)
    ap.add_argument("--model", default="claude-sonnet")
    ap.add_argument("--chunk-pages", type=int, default=8)
    ap.add_argument("--pages", help="limit to a page range e.g. 1-12 (smoke test; implies --dry-run)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--no-structured", action="store_true", help="disable output_config json_schema")
    ap.add_argument("--dry-run", action="store_true", help="extract + validate, do not write file")
    args = ap.parse_args()

    only_range = None
    if args.pages:
        lo, hi = args.pages.split("-")
        only_range = (int(lo), int(hi))
        args.dry_run = True

    claude = BedrockClaude(model=args.model)
    system_text = build_system_prompt()
    system_blocks = [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}]
    canonical_idx = build_canonical_index()

    chunk_results = []
    for a, b, b64 in pdf_chunks(args.pdf, args.chunk_pages, only_range):
        logger.info(f"Extracting pages {a}-{b} (model={args.model}) ...")
        res = extract_chunk(claude, system_blocks, system_text, b64, a, b, not args.no_structured)
        logger.info(f"  -> {len(res.get('nodes', []))} nodes, {len(res.get('edges', []))} edges")
        chunk_results.append((a, b, res))

    ex_nodes, ex_edges = merge_extractions(chunk_results, canonical_idx)
    frozen_nodes, frozen_edges = build_frozen_scaffold()
    seen_ids = {n["id"] for n in frozen_nodes}
    all_nodes = frozen_nodes + [n for n in ex_nodes if n["id"] not in seen_ids]
    all_edges = frozen_edges + ex_edges

    all_edges, dangling, type_invalid = repair(all_nodes, all_edges)
    if dangling:
        logger.warning(f"Dropped {len(dangling)} dangling edges (endpoint missing). e.g.:")
        for e in dangling[:6]:
            logger.warning(f"    {e['source']} -[{e['relation']}]-> {e['target']}")
    if type_invalid:
        logger.warning(f"Dropped {len(type_invalid)} edges violating the ontology's "
                       f"valid source/target types (extend kg_schema.py to keep them). e.g.:")
        for e in type_invalid[:6]:
            logger.warning(f"    {e['source']} -[{e['relation']}]-> {e['target']}")
    frozen_ids = {n["id"] for n in frozen_nodes}
    connected = {e["source"] for e in all_edges} | {e["target"] for e in all_edges}
    all_nodes = [n for n in all_nodes if n["id"] in frozen_ids or n["id"] in connected]

    graph = {"nodes": all_nodes, "edges": all_edges}
    result = validate_graph(graph)

    type_counts, rel_counts = defaultdict(int), defaultdict(int)
    for n in all_nodes:
        type_counts[n["type"]] += 1
    for e in all_edges:
        rel_counts[e["relation"]] += 1
    print(f"\n{'='*50}")
    print(f"Nodes: {len(all_nodes)}  ({len(frozen_nodes)} frozen + {len(all_nodes)-len(frozen_nodes)} extracted)")
    print(f"Edges: {len(all_edges)}  ({len(frozen_edges)} frozen + {len(all_edges)-len(frozen_edges)} extracted)")
    print("Node types:", dict(sorted(type_counts.items())))
    print("Edge relations:", dict(sorted(rel_counts.items())))
    print(f"Schema validation: {'PASS' if result['valid'] else 'FAIL'} "
          f"({len(result['errors'])} errors, {len(result['warnings'])} warnings)")
    for e in result["errors"][:10]:
        print("  ERROR:", e)
    for w in result["warnings"][:10]:
        print("  WARN :", w)

    if args.dry_run:
        print("\n[dry-run] not writing", args.out)
    else:
        write_clinical_graph_data(graph, args.out)
        print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
