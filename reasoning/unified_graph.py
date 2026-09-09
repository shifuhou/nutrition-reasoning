"""
Unified Knowledge Graph
=======================
Merges Clinical KG (clinical_graph_data.CLINICAL_GRAPH) with Recipe nodes
(from new_foods.pkl), auto-creates FoodCategory nodes for ingredients
that don't already exist in the Clinical KG, and provides a per-session
Patient overlay via `inject_patient(profile, intent_symptoms)`.

The base graph is built once (module-level singleton via `get_graph()`)
and is immutable. PatientView is a thin overlay that adds the Patient
node + its edges without mutating the base.

Public API:
    get_graph() -> UnifiedGraph                          # cached singleton
    UnifiedGraph.build(recipes_path) -> UnifiedGraph     # explicit build
    UnifiedGraph.inject_patient(profile, symptoms) -> PatientView
    PatientView.iter_recipes()                           # all Recipe ids
    PatientView.outgoing(node_id) / incoming(node_id)    # adjacency lookups
    PatientView.node(node_id) -> dict
"""

from __future__ import annotations

import json
import logging
import math
import os
import pickle
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from .clinical_graph_data import CLINICAL_GRAPH

logger = logging.getLogger(__name__)


# ============================================================
# WHO weight-for-age z-score (server-side mirror of scripts.js)
# ============================================================

# Project root = parent of this package dir. Data files (static/, new_foods.pkl)
# live at the project root, NOT inside the reasoning/ package.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_RECIPES_PATH = os.path.join(_PROJECT_ROOT, "new_foods.pkl")
_INGREDIENT_PRICES_PATH = os.path.join(_PROJECT_ROOT, "ingredient_prices.pkl")

_WHO_DATA: dict | None = None
_WHO_PATH = os.path.join(_PROJECT_ROOT, "static", "data", "who", "growth_data.json")


def _load_who_data() -> dict | None:
    global _WHO_DATA
    if _WHO_DATA is not None:
        return _WHO_DATA
    try:
        with open(_WHO_PATH) as f:
            _WHO_DATA = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"WHO growth data unavailable ({e}); skipping nutritional-risk inference")
        _WHO_DATA = {}
    return _WHO_DATA


_SEX_NORMALIZE = {
    "m": "boys", "male": "boys", "boy": "boys", "masculino": "boys",
    "hombre": "boys", "niño": "boys", "nino": "boys", "varón": "boys", "varon": "boys",
    "f": "girls", "female": "girls", "girl": "girls", "femenino": "girls",
    "mujer": "girls", "niña": "girls", "nina": "girls",
}


def _parse_number_unit(s) -> tuple[float, str] | None:
    if s is None:
        return None
    txt = str(s).strip().lower()
    m = re.match(r"^\s*([\d]+(?:[.,]\d+)?)\s*([a-záéíóúñ]*)", txt)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    return val, m.group(2)


def _parse_age_months(age) -> float | None:
    p = _parse_number_unit(age)
    if not p:
        return None
    val, u = p
    if u.startswith("mes") or u.startswith("mo") or u == "m":
        return val
    if u.startswith("día") or u.startswith("dia") or u.startswith("day") or u == "d":
        return val / 30.4375
    return val * 12  # default: years


def _parse_weight_kg(s) -> float | None:
    p = _parse_number_unit(s)
    if not p:
        return None
    val, u = p
    if u.startswith("lb"):
        return val * 0.453592
    if u == "g":
        return val / 1000
    return val


def _lookup_lms(ds: dict, age_months: float) -> tuple[float, float, float] | None:
    ages = ds.get("age_months") or []
    if not ages or age_months < ages[0] or age_months > ages[-1]:
        return None
    lo, hi = 0, len(ages) - 1
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if ages[mid] <= age_months:
            lo = mid
        else:
            hi = mid
    a0, a1 = ages[lo], ages[hi]
    t = 0.0 if a1 == a0 else (age_months - a0) / (a1 - a0)
    def interp(key): return ds[key][lo] + t * (ds[key][hi] - ds[key][lo])
    return interp("L"), interp("M"), interp("S")


def _lms_zscore(value: float, L: float, M: float, S: float) -> float | None:
    if value is None or M is None or S is None:
        return None
    if L == 0 or L is None:
        return math.log(value / M) / S
    return (math.pow(value / M, L) - 1) / (L * S)


def compute_weight_z(basic_info: dict) -> float | None:
    """Return WHO weight-for-age z-score, or None if any required field missing/invalid."""
    if not basic_info:
        return None
    raw_sex = (basic_info.get("sex") or basic_info.get("gender") or "")
    sex = _SEX_NORMALIZE.get(str(raw_sex).strip().lower())
    if not sex:
        return None
    age_m = _parse_age_months(basic_info.get("age"))
    weight = _parse_weight_kg(basic_info.get("weight"))
    if age_m is None or weight is None:
        return None
    data = _load_who_data()
    if not data:
        return None
    ds = (data.get(sex) or {}).get("weight_for_age")
    if not ds:
        return None
    lms = _lookup_lms(ds, age_m)
    if not lms:
        return None
    return _lms_zscore(weight, *lms)


def classify_nutritional_risk(basic_info: dict) -> str | None:
    """Map weight-for-age z-score to a NutritionalRisk node id (or None)."""
    z = compute_weight_z(basic_info)
    if z is None:
        return None
    if z < -3:
        return "Risk_SevereUndernutrition"
    if z < -2:
        return "Risk_ModerateUndernutrition"
    return None


# ============================================================
# Name normalization & matching
# ============================================================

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
# Edge & graph data classes
# ============================================================

@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    relation: str

    def as_dict(self) -> dict:
        return {"source": self.source, "target": self.target, "relation": self.relation}


# ============================================================
# Unified Graph (base, immutable after build)
# ============================================================

class UnifiedGraph:
    """Base unified graph: clinical KG + recipes + auto-created food ingredient nodes."""

    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self._out: dict[str, list[Edge]] = defaultdict(list)
        self._in:  dict[str, list[Edge]] = defaultdict(list)
        # Name index: normalized label -> node_id (only FoodCategory nodes; collisions resolved by first-seen)
        self._food_name_index: dict[str, str] = {}
        # All recipe ids (for fast enumeration)
        self.recipe_ids: list[str] = []

    # -------- mutation only used during build --------
    def _add_node(self, node: dict) -> None:
        nid = node["id"]
        if nid in self.nodes:
            return
        self.nodes[nid] = node
        if node["type"] == "FoodCategory":
            for key in ("id", "label", "label_es"):
                v = node.get(key)
                if v:
                    norm = _normalize(v)
                    self._food_name_index.setdefault(norm, nid)
        if node["type"] == "Recipe":
            self.recipe_ids.append(nid)

    def _add_edge(self, src: str, tgt: str, rel: str) -> None:
        e = Edge(src, tgt, rel)
        self._out[src].append(e)
        self._in[tgt].append(e)

    # -------- builder --------
    @classmethod
    def build(cls, recipes_path: str = _RECIPES_PATH, prices_path: str = _INGREDIENT_PRICES_PATH) -> "UnifiedGraph":
        g = cls()
        # 1) Clinical KG
        for n in CLINICAL_GRAPH["nodes"]:
            g._add_node(dict(n))
        for e in CLINICAL_GRAPH["edges"]:
            g._add_edge(e["source"], e["target"], e["relation"])

        clinical_node_count = len(g.nodes)
        clinical_edge_count = sum(len(v) for v in g._out.values())

        # 2) Recipes + ingredient bridge nodes
        try:
            with open(recipes_path, "rb") as f:
                recipes = pickle.load(f)
        except FileNotFoundError:
            logger.warning(f"recipes file not found at {recipes_path}; building graph without recipes")
            recipes = []

        # 2a) Ingredient prices (kg_build/kg2_recipes/enrich_prices.py output). Optional —
        # a graph with no price data still builds fine, just without price fields.
        try:
            with open(prices_path, "rb") as f:
                ingredient_prices = pickle.load(f)
        except FileNotFoundError:
            logger.warning(f"ingredient prices file not found at {prices_path}; building graph without price data")
            ingredient_prices = {}

        auto_ingredients_created = 0
        for idx, r in enumerate(recipes):
            recipe_id = f"recipe_{idx}"
            label = r.get("desc_es") or r.get("desc_en") or f"recipe {idx}"
            main_ings = r.get("main_ingredients") or []

            priced_total, priced_count, includes_estimates = 0.0, 0, False
            store_chains_union: set[str] = set()
            for ing_raw in main_ings:
                rec = ingredient_prices.get(ing_raw)
                if rec and rec.get("source") in ("qqp_bulk", "llm_estimate") and rec.get("avg_price") is not None:
                    priced_total += rec["avg_price"]
                    priced_count += 1
                    if rec["source"] == "llm_estimate":
                        includes_estimates = True
                    store_chains_union.update(rec.get("store_chains") or [])

            g._add_node({
                "id": recipe_id,
                "type": "Recipe",
                "label": label,
                "label_es": r.get("desc_es") or label,
                "tipo_es": r.get("tipo_es", ""),
                "recipe_index": idx,
                "main_ingredients": main_ings,
                "cooking_methods": r.get("cooking_methods") or [],
                "seasonings": r.get("seasonings") or [],
            })
            price_id = f"price_{recipe_id}"
            g._add_node({
                "id": price_id,
                "type": "Price",
                "label": "Price",
                "label_es": "Precio",
                "amount_mxn": round(priced_total, 2) if priced_count > 0 else None,
                "currency": "MXN",
                "coverage": (priced_count / len(main_ings)) if main_ings else 0.0,
                "includes_estimates": includes_estimates,
                "store_chains": sorted(store_chains_union),
            })
            g._add_edge(recipe_id, price_id, "has_price")
            for ing_raw in main_ings:
                fc_id = g._resolve_or_create_food(ing_raw)
                if fc_id:
                    g._add_edge(recipe_id, fc_id, "contains")
                    auto_ingredients_created += int(fc_id.startswith("auto_"))
                    g._attach_price(fc_id, ing_raw, ingredient_prices)

        logger.info(
            f"UnifiedGraph built: {clinical_node_count} clinical nodes + "
            f"{len(g.recipe_ids)} recipes + "
            f"{sum(1 for n in g.nodes.values() if n.get('id','').startswith('auto_'))} auto ingredients "
            f"= {len(g.nodes)} total nodes; "
            f"{sum(len(v) for v in g._out.values())} edges total"
        )
        return g

    def _resolve_or_create_food(self, raw_name: str) -> str | None:
        """Return existing FoodCategory id (exact or fuzzy match), or create an auto_* one."""
        if not raw_name:
            return None
        norm = _normalize(raw_name)
        if norm in self._food_name_index:
            return self._food_name_index[norm]
        # Try substring match against existing food labels for compound names like "aceite vegetal"
        for k, nid in self._food_name_index.items():
            if k and (k in norm or norm in k) and abs(len(k) - len(norm)) <= 3:
                return nid
        # Auto-create
        auto_id = "auto_" + norm.replace(" ", "_")
        if auto_id not in self.nodes:
            self._add_node({
                "id": auto_id,
                "type": "FoodCategory",
                "label": raw_name,
                "label_es": raw_name,
            })
        return auto_id

    def _attach_price(self, fc_id: str, ing_raw: str, ingredient_prices: dict) -> None:
        """Attach a Price node to a FoodCategory via has_price. First non-empty
        price wins — multiple raw ingredient strings can resolve to the same fc_id
        (see _resolve_or_create_food's fuzzy substring match), so later resolutions
        to an already-priced node are no-ops rather than overwriting."""
        node = self.nodes.get(fc_id)
        if node is None or any(e.relation == "has_price" for e in self._out.get(fc_id, [])):
            return
        rec = ingredient_prices.get(ing_raw)
        if not rec or rec.get("source") not in ("qqp_bulk", "llm_estimate") or rec.get("avg_price") is None:
            return
        price_id = f"price_{fc_id}"
        self._add_node({
            "id": price_id,
            "type": "Price",
            "label": "Price",
            "label_es": "Precio",
            "amount_mxn": rec["avg_price"],
            "currency": rec.get("currency", "MXN"),
            "source": rec["source"],
            "brands": rec.get("brands") or [],
            "store_chains": rec.get("store_chains") or [],
        })
        self._add_edge(fc_id, price_id, "has_price")

    # -------- read-only API used by recommender / overlay --------
    def outgoing(self, nid: str) -> list[Edge]:
        return list(self._out.get(nid, ()))

    def incoming(self, nid: str) -> list[Edge]:
        return list(self._in.get(nid, ()))

    def node(self, nid: str) -> dict | None:
        return self.nodes.get(nid)

    def resolve_food_name(self, raw_name: str) -> str | None:
        """Match a user-supplied food string to an existing FoodCategory id. No auto-create."""
        if not raw_name:
            return None
        norm = _normalize(raw_name)
        if norm in self._food_name_index:
            return self._food_name_index[norm]
        for k, nid in self._food_name_index.items():
            if k and (k in norm or norm in k) and abs(len(k) - len(norm)) <= 3:
                return nid
        return None

    def resolve_clinical_label(self, raw: str, allowed_types: tuple[str, ...]) -> list[str]:
        """Match a freeform label string against any clinical node by label/label_es, optionally
        filtered by node type(s). Prefers exact matches; falls back to substring matches only
        if no exact match is found. Returns deduped list of matching node ids."""
        if not raw:
            return []
        norm = _normalize(raw)
        exact = []
        substr = []
        for nid, n in self.nodes.items():
            if allowed_types and n.get("type") not in allowed_types:
                continue
            hit_exact = False
            for key in ("id", "label", "label_es"):
                v = n.get(key)
                if v and _normalize(v) == norm:
                    exact.append(nid)
                    hit_exact = True
                    break
            if hit_exact:
                continue
            for key in ("label", "label_es"):
                v = n.get(key)
                if v and norm and norm in _normalize(v):
                    substr.append(nid)
                    break
        chosen = exact if exact else substr
        seen, ordered = set(), []
        for m in chosen:
            if m not in seen:
                ordered.append(m); seen.add(m)
        return ordered

    # -------- patient overlay --------
    def inject_patient(self, profile: dict, intent_symptoms: list[str] | None = None) -> "PatientView":
        return PatientView(self, profile, intent_symptoms or [])


# ============================================================
# Patient overlay (thin, per-session)
# ============================================================

PATIENT_ID = "_patient"


@dataclass
class PatientView:
    """
    Read-only overlay on top of UnifiedGraph that adds a Patient node + edges
    derived from the user's profile. Does NOT mutate the base graph.
    """
    base: UnifiedGraph
    profile: dict
    intent_symptoms: list[str]

    # populated in __post_init__
    patient_node: dict = field(default_factory=dict)
    extra_out: dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    extra_in:  dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    # quick lookups for blocking
    allergy_fc_ids: set[str] = field(default_factory=set)
    likes_fc_ids:   set[str] = field(default_factory=set)
    dislikes_fc_ids: set[str] = field(default_factory=set)
    patient_summary: str = ""
    # Which of intent_symptoms (the caller's own search terms, not profile
    # facts) matched nothing in the KG -- see resolve_clinical_label(). A
    # batched search can partially fail silently otherwise: some symptoms
    # resolve, others don't, and the aggregate recommendation result looks
    # complete either way with no signal of the gap.
    unmatched_intent_symptoms: list[str] = field(default_factory=list)

    def __post_init__(self):
        p = self.profile or {}
        bi = p.get("basic_info") or {}
        mi = p.get("medical_info") or {}
        di = p.get("dietary_info") or {}

        bits = []
        if bi.get("age"): bits.append(str(bi["age"]))
        if bi.get("sex"): bits.append(str(bi["sex"]))
        if mi.get("diagnosis"): bits.append(str(mi["diagnosis"]))
        summary = " · ".join(bits) if bits else "Paciente"
        self.patient_summary = summary

        self.patient_node = {
            "id": PATIENT_ID,
            "type": "Patient",
            "label": "Patient",
            "label_es": "Paciente",
            "summary": summary,
            "age": bi.get("age"),
            "sex": bi.get("sex"),
        }

        # has_diagnosis
        for cancer_id in self.base.resolve_clinical_label(
            mi.get("diagnosis"), ("CancerSubgroup", "CancerGroup")
        ):
            self._add(PATIENT_ID, cancer_id, "has_diagnosis")

        # has_nutritional_risk: inferred from WHO weight-for-age z-score.
        # Only attach when the target NutritionalRisk node actually exists in the KG.
        risk_id = classify_nutritional_risk(bi)
        if risk_id and risk_id in self.base.nodes:
            self._add(PATIENT_ID, risk_id, "has_nutritional_risk")

        # experiences_symptom (profile + intent symptoms, deduped both at input and target level)
        sym_inputs = []
        seen_inputs = set()
        for raw in (mi.get("current_symptoms") or []) + (self.intent_symptoms or []):
            k = _normalize(raw)
            if k and k not in seen_inputs:
                seen_inputs.add(k)
                sym_inputs.append(raw)
        added_symptoms: set[str] = set()
        matched_raw: set[str] = set()
        for raw in sym_inputs:
            matches = self.base.resolve_clinical_label(raw, ("Symptom",))
            if matches:
                matched_raw.add(_normalize(raw))
            for sid in matches:
                if sid not in added_symptoms:
                    self._add(PATIENT_ID, sid, "experiences_symptom")
                    added_symptoms.add(sid)
        self.unmatched_intent_symptoms = [
            raw for raw in (self.intent_symptoms or [])
            if _normalize(raw) and _normalize(raw) not in matched_raw
        ]

        # on_treatment (treatment_type + treatment_phase)
        for raw in [mi.get("treatment_type"), mi.get("treatment_phase")]:
            for tid in self.base.resolve_clinical_label(raw, ("Treatment",)):
                self._add(PATIENT_ID, tid, "on_treatment")

        # allergic_to (HARD)
        for raw in (di.get("allergies") or []):
            fid = self.base.resolve_food_name(raw)
            if fid:
                self._add(PATIENT_ID, fid, "allergic_to")
                self.allergy_fc_ids.add(fid)

        # likes
        for raw in (di.get("likes") or []):
            fid = self.base.resolve_food_name(raw)
            if fid:
                self._add(PATIENT_ID, fid, "likes")
                self.likes_fc_ids.add(fid)

        # dislikes
        for raw in (di.get("dislikes") or []):
            fid = self.base.resolve_food_name(raw)
            if fid:
                self._add(PATIENT_ID, fid, "dislikes")
                self.dislikes_fc_ids.add(fid)

    def _add(self, src: str, tgt: str, rel: str):
        e = Edge(src, tgt, rel)
        self.extra_out[src].append(e)
        self.extra_in[tgt].append(e)

    # -------- unified adjacency (base + overlay) --------
    def outgoing(self, nid: str) -> list[Edge]:
        return self.base.outgoing(nid) + self.extra_out.get(nid, [])

    def incoming(self, nid: str) -> list[Edge]:
        return self.base.incoming(nid) + self.extra_in.get(nid, [])

    def node(self, nid: str) -> dict | None:
        if nid == PATIENT_ID:
            return self.patient_node
        return self.base.node(nid)

    def iter_recipes(self) -> Iterable[str]:
        return iter(self.base.recipe_ids)

    def patient_id(self) -> str:
        return PATIENT_ID


# ============================================================
# Module-level singleton
# ============================================================

_singleton: UnifiedGraph | None = None


def get_graph(recipes_path: str = _RECIPES_PATH, prices_path: str = _INGREDIENT_PRICES_PATH) -> UnifiedGraph:
    """Return cached unified graph, building on first call."""
    global _singleton
    if _singleton is None:
        _singleton = UnifiedGraph.build(recipes_path, prices_path)
    return _singleton


def reset_graph() -> None:
    """Force rebuild on next get_graph(). Useful for tests."""
    global _singleton
    _singleton = None
