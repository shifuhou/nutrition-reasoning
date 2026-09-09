"""
Recipe Recommender — unified KG, multi-path scoring + hard blocking.

Pipeline:
  1. Inject Patient into UnifiedGraph.
  2. Compute hard-block set (allergic_to + reachable forbids).
  3. For each non-blocked Recipe, enumerate up to top_k_paths simple paths
     from Patient to the Recipe via BFS, capped at max_depth.
  4. Score each path by summing edge weights (with combo bonuses); recipe
     score = sum of top-3 path scores.
  5. Return top_k_recipes plus the list of blocked recipes with reasons.

See docs/superpowers/specs/2026-05-18-unified-kg-recommender-design.md
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, asdict, field

from .unified_graph import Edge, PatientView, UnifiedGraph, get_graph, PATIENT_ID

logger = logging.getLogger(__name__)


# ============================================================
# Edge weights
# ============================================================

EDGE_WEIGHT: dict[str, int] = {
    "helped_by":          10,
    "found_in":            5,   # combo with requires_goal handled below
    "compatible_with":     3,   # base; combo bumps to +5 / +4
    # Patient-direct edges: high weight grounds the path in user-stated facts.
    # A direct experiences_symptom→…→Recipe must outscore any drug-inference path.
    "experiences_symptom": 8,
    "on_treatment":        3,
    "has_diagnosis":       3,
    # Inferred from WHO z-score; same tier as experiences_symptom so the
    # nutritional-risk path is visible alongside symptom paths in reasoning.
    "has_nutritional_risk": 8,
    "likes":               5,
    "dislikes":           -3,
    # Drug-inference edges: we don't actually know the patient takes this drug,
    # so following uses_drug to predict side-effects is penalized.
    "uses_drug":          -3,
    "causes_symptom":      0,
    # Clinical rationale linkages: small positive bonus so paths via a
    # ClinicalRationale node outscore direct Symptom -> Constraint paths
    # (more clinical depth shown to the user).
    "manifests_as":        2,
    "addressed_by":        3,
    # Pass-through structural edges
    "contains":            0,
    # Informational hop onto a Price node; doesn't affect recipe ranking.
    "has_price":           0,
    "has_subgroup":        0,
    "requires_goal":       0,   # base; bonus added via combo below
    "requires_constraint": 0,
    "phase_modifies":      0,
    "treated_by":          0,
    "increases_risk_of":   0,
    "indicates_risk":      0,
    # +3 mirrors addressed_by: enough lift so the nutritional path beats inert
    # structural traversals but still defers to symptom→rationale chains.
    "risk_requires_goal":  3,
    "risk_requires_route": 0,
    "supplement_for":      0,
    "drug_interaction":    0,
    "contraindicated_in":  0,
}

# Pair-of-consecutive-edges bonuses (applied to the LATER edge in the pair).
# Key: (prev_relation, this_relation) -> bonus added on top of EDGE_WEIGHT[this_relation]
COMBO_BONUS: dict[tuple[str, str], int] = {
    ("requires_goal",       "found_in"):        7 - EDGE_WEIGHT["found_in"],          # net +7
    ("requires_constraint", "compatible_with"): 5 - EDGE_WEIGHT["compatible_with"],   # net +5
    ("phase_modifies",      "compatible_with"): 4 - EDGE_WEIGHT["compatible_with"],   # net +4
}

# Recipe-level bonus per extra patient-side "anchor" (Symptom, NutritionalRisk,
# Diagnosis, …) covered by its top paths. Rewards recipes that satisfy multiple
# concerns simultaneously, so the visualization shows convergent reasoning
# instead of a single dominant pathway crowding out the others.
DIVERSITY_BONUS_PER_EXTRA_ANCHOR: int = 6

# Hard-block relations on the Patient side. Forbids is handled separately
# (it lives on Symptom/Constraint/Drug, not on Patient directly).
BLOCK_RELATIONS_DIRECT: set[str] = {"allergic_to"}


# ============================================================
# Meta-paths: the fixed set of Patient -> Recipe reasoning templates.
# ============================================================
# Each template is a sequence of (relation, target_node_type) steps starting
# from the Patient node. All steps follow edge direction EXCEPT the terminal
# ("contains", "Recipe") step, which is traversed in REVERSE (FoodCategory
# <-contains- Recipe) so a path can terminate on a Recipe. Directions and
# target types were verified against clinical_graph_data + the patient overlay.
#
# We no longer free-form BFS the graph: only these templates may connect a
# Patient to a Recipe. New reasoning shapes are added here explicitly.

META_PATHS: list[list[tuple[str, str]]] = [
    # symptom -> constraint -> food
    [("experiences_symptom", "Symptom"), ("requires_constraint", "Constraint"),
     ("compatible_with", "FoodCategory"), ("contains", "Recipe")],
    # symptom -> clinical rationale -> constraint -> food
    [("experiences_symptom", "Symptom"), ("manifests_as", "ClinicalRationale"),
     ("addressed_by", "Constraint"), ("compatible_with", "FoodCategory"),
     ("contains", "Recipe")],
    # symptom -> nutrient goal -> food
    [("experiences_symptom", "Symptom"), ("requires_goal", "NutrientGoal"),
     ("found_in", "FoodCategory"), ("contains", "Recipe")],
    # symptom -> food (direct "helped by")
    [("experiences_symptom", "Symptom"), ("helped_by", "FoodCategory"),
     ("contains", "Recipe")],
    # nutritional risk -> nutrient goal -> food
    [("has_nutritional_risk", "NutritionalRisk"), ("risk_requires_goal", "NutrientGoal"),
     ("found_in", "FoodCategory"), ("contains", "Recipe")],
    # patient preference -> food
    [("likes", "FoodCategory"), ("contains", "Recipe")],
]

# The terminal step that is traversed against edge direction (Recipe -contains-> FC).
_REVERSE_CONTAINS = ("contains", "Recipe")

# Beam-search gating defaults (see Recommender.__init__).
DEFAULT_BEAM_K1 = 20   # frontier size above which the LLM gate fires
DEFAULT_BEAM_K2 = 5    # paths kept after the gate prunes
DEFAULT_PREFILTER_RECIPES = 20   # deterministic top-N handed to the final LLM select


@dataclass
class _Partial:
    """In-flight beam state: a partial Patient->… path still under expansion."""
    node: str
    nodes: list[str]
    rels: list[str]
    score: int


# ============================================================
# Result data classes
# ============================================================

# Fields we pull from the underlying KG node into the PathNode.extras dict
# so the frontend can show node-detail popups without an extra API call.
_NODE_EXTRA_FIELDS = (
    "description",
    "iccc_code",
    "side_effects_text",
    "food_interaction_text",
    "target_range",
    "unit",
    "indications",
    "dosage",
    "safety_notes",
    "food_group",
    "z_score_range",
    "tipo_es",
    "main_ingredients",
    "cooking_methods",
    "seasonings",
    "summary",
    "age",
    "sex",
    "amount_mxn",
    "currency",
    "source",
    "brands",
    "store_chains",
    "coverage",
    "includes_estimates",
)


@dataclass
class PathNode:
    id: str
    type: str
    label: str
    label_en: str | None = None
    extras: dict | None = None

    @classmethod
    def from_node(cls, n: dict) -> "PathNode":
        label_es = n.get("label_es")
        label_en = n.get("label")
        extras = {k: n[k] for k in _NODE_EXTRA_FIELDS if n.get(k) not in (None, "", [])}
        return cls(
            id=n["id"],
            type=n["type"],
            label=label_es or label_en or n["id"],
            label_en=label_en if label_es and label_en and label_en != label_es else None,
            extras=extras or None,
        )


@dataclass
class PathEdge:
    source: str
    target: str
    relation: str
    weight: int


@dataclass
class Path:
    score: int
    nodes: list[PathNode]
    edges: list[PathEdge]


@dataclass
class Recommendation:
    recipe_id: str
    recipe_name: str
    recipe_index: int | None
    score: int
    top_paths: list[Path]
    price_mxn: float | None = None
    price_coverage: float | None = None
    price_includes_estimates: bool = False
    price_store_chains: list[str] = field(default_factory=list)


@dataclass
class BlockReason:
    recipe_id: str
    recipe_name: str
    recipe_index: int | None
    reason: str
    blocker_node: str


@dataclass
class ContextEdge:
    source: str
    target: str
    relation: str


@dataclass
class RecommendResult:
    recommendations: list[Recommendation]
    blocked: list[BlockReason]
    patient_summary: str
    # Clinical "halo" around Patient — informational nodes/edges showing the
    # KG knowledge that surrounds this patient (diagnosis chains, treatment
    # drugs, etc.). NOT part of any scoring path.
    context_nodes: list[PathNode]
    context_edges: list[ContextEdge]
    # Which requested intent_symptoms matched nothing in the KG -- see
    # PatientView.unmatched_intent_symptoms. Lets a caller (the chat agent
    # loop) tell a partially-failed batched search apart from a fully
    # successful one, instead of only ever seeing "some recipes came back".
    unmatched_intent_symptoms: list[str] = field(default_factory=list)

    def to_jsonable(self) -> dict:
        return {
            "recommendations": [
                {
                    "recipe_id": r.recipe_id,
                    "recipe_name": r.recipe_name,
                    "recipe_index": r.recipe_index,
                    "score": r.score,
                    "price_mxn": r.price_mxn,
                    "price_coverage": r.price_coverage,
                    "price_includes_estimates": r.price_includes_estimates,
                    "price_store_chains": r.price_store_chains,
                    "top_paths": [
                        {
                            "score": p.score,
                            "nodes": [asdict(n) for n in p.nodes],
                            "edges": [asdict(e) for e in p.edges],
                        }
                        for p in r.top_paths
                    ],
                }
                for r in self.recommendations
            ],
            "blocked": [asdict(b) for b in self.blocked],
            "patient_summary": self.patient_summary,
            "context_nodes": [asdict(n) for n in self.context_nodes],
            "context_edges": [asdict(e) for e in self.context_edges],
            "unmatched_intent_symptoms": list(self.unmatched_intent_symptoms),
        }


# ============================================================
# Recommender
# ============================================================

class Recommender:
    """Unified-graph recommender. Cheap to construct; expensive work is per `recommend()` call."""

    def __init__(
        self,
        graph: UnifiedGraph | None = None,
        max_depth: int = 6,
        top_k_paths: int = 3,
        top_k_recipes: int = 5,
        beam_k1: int = DEFAULT_BEAM_K1,
        beam_k2: int = DEFAULT_BEAM_K2,
        prefilter_recipes: int = DEFAULT_PREFILTER_RECIPES,
        llm_gate=None,
        llm_select=None,
    ):
        self.graph = graph if graph is not None else get_graph()
        self.max_depth = max_depth
        self.top_k_paths = top_k_paths
        self.top_k_recipes = top_k_recipes
        # Beam search: when the in-flight frontier exceeds beam_k1, prune it
        # down to beam_k2 (LLM-judged if llm_gate is wired, else by score).
        self.beam_k1 = beam_k1
        self.beam_k2 = beam_k2
        self.prefilter_recipes = prefilter_recipes
        # Optional LLM hooks. Both fall back to deterministic behaviour when None.
        #   llm_gate(pv, frontier: list[_Partial], k2) -> list[_Partial]
        #   llm_select(pv, recs: list[Recommendation], k) -> list[Recommendation]
        self.llm_gate = llm_gate
        self.llm_select = llm_select

    # ---------- public ----------
    def recommend(self, profile: dict, intent_symptoms: list[str] | None = None) -> RecommendResult:
        pv = self.graph.inject_patient(profile, intent_symptoms or [])
        # 1) Blocks
        block_map = self._compute_blocks(pv)
        blocked_list = self._format_blocks(pv, block_map)

        # 2) Meta-path beam search: enumerate every Patient->Recipe path that
        #    matches a META_PATHS template, gating the in-flight frontier with
        #    the LLM (or score fallback) whenever it exceeds beam_k1.
        completed = self._enumerate_paths(pv, block_map)

        # 3) Group paths per recipe + deterministic aggregate score.
        scored = self._group_recipes(pv, completed)

        # 4) Keep a deterministic top-N, then let the LLM pick the final few.
        prefilter = scored[: self.prefilter_recipes]
        top_recs = self._final_select(pv, prefilter)

        # Extract a small clinical "halo" around Patient for the visualization.
        context_nodes, context_edges = self._extract_patient_context(pv, top_recs)

        return RecommendResult(
            recommendations=top_recs,
            blocked=blocked_list,
            patient_summary=pv.patient_summary,
            context_nodes=context_nodes,
            context_edges=context_edges,
            unmatched_intent_symptoms=pv.unmatched_intent_symptoms,
        )

    def _extract_patient_context(self, pv: PatientView, top_recs: list[Recommendation]):
        """Walk a few steps from Patient via clinically meaningful edges and
        return informational nodes/edges that aren't already on scoring paths.

        We surface: Diagnosis(es) → treated_by → Treatment(s) → uses_drug →
        Drug(s) → causes_symptom → Symptom(s). Capped to keep the graph small.
        """
        # Collect all node ids that are ALREADY part of any recipe path — those
        # don't need duplicating in context.
        already: set[str] = set()
        for r in top_recs:
            for p in r.top_paths[:3]:  # frontend renders top 3 paths per recipe
                for n in p.nodes:
                    already.add(n.id)

        ctx_nodes: dict[str, PathNode] = {}
        ctx_edges: list[ContextEdge] = []

        def _add_node(nid: str):
            if nid in ctx_nodes or nid in already:
                return False
            n = pv.node(nid)
            if not n:
                return False
            ctx_nodes[nid] = PathNode.from_node(n)
            return True

        def _add_edge(src: str, tgt: str, rel: str):
            ctx_edges.append(ContextEdge(source=src, target=tgt, relation=rel))

        patient_id = pv.patient_id()
        # Always include the Patient itself if not already in paths
        _add_node(patient_id)

        # 1. Patient's direct clinical edges (diagnosis, treatment) — these
        #    may already be in scoring paths, so we re-emit edges only when
        #    they are NOT covered there.
        direct_edges = [e for e in pv.outgoing(patient_id)
                        if e.relation in ("has_diagnosis", "on_treatment")]
        diagnosis_ids: list[str] = []
        treatment_ids: list[str] = []
        for e in direct_edges:
            is_new = _add_node(e.target)
            # Always render the patient→clinical edge as context (even if the
            # target node is already on a path, the edge gives the connection)
            _add_edge(patient_id, e.target, e.relation)
            if e.relation == "has_diagnosis":
                diagnosis_ids.append(e.target)
            elif e.relation == "on_treatment":
                treatment_ids.append(e.target)

        # 2. For each Diagnosis: add its `treated_by → Treatment` edges (1 hop).
        for did in diagnosis_ids[:2]:  # cap diagnoses
            for e in pv.outgoing(did):
                if e.relation == "treated_by":
                    _add_node(e.target)
                    _add_edge(did, e.target, e.relation)
                    if e.target not in treatment_ids:
                        treatment_ids.append(e.target)

        # 3. For each Treatment: add 2 uses_drug → Drug nodes.
        drug_ids: list[str] = []
        for tid in treatment_ids[:2]:
            drugs_added = 0
            for e in pv.outgoing(tid):
                if e.relation == "uses_drug" and drugs_added < 2:
                    if _add_node(e.target):
                        _add_edge(tid, e.target, e.relation)
                        drug_ids.append(e.target)
                        drugs_added += 1

        # 4. For each Drug: add 1 causes_symptom edge.
        for did in drug_ids[:3]:
            sym_added = 0
            for e in pv.outgoing(did):
                if e.relation == "causes_symptom" and sym_added < 1:
                    _add_node(e.target)
                    _add_edge(did, e.target, e.relation)
                    sym_added += 1

        return list(ctx_nodes.values()), ctx_edges

    # ---------- internal ----------
    def _compute_blocks(self, pv: PatientView) -> dict[str, tuple[str, str]]:
        """Return {recipe_id: (reason, blocker_node_id)} for every blocked recipe."""
        blocked: dict[str, tuple[str, str]] = {}

        # (a) Allergies: any recipe containing an allergic_to FoodCategory.
        for fc_id in pv.allergy_fc_ids:
            n = pv.node(fc_id)
            label = (n.get("label_es") or n.get("label")) if n else fc_id
            for inc in pv.incoming(fc_id):
                if inc.relation == "contains":
                    rid = inc.source
                    if rid not in blocked:
                        rn = pv.node(rid) or {}
                        blocked[rid] = (f"Contains {label} (allergic)", fc_id)

        # (a2) Dislikes: soft-block recipes that contain a disliked FoodCategory.
        # Semantically weaker than an allergy (no safety risk), but for explicit
        # "give me other options" requests we want the disliked item removed from
        # the recommendation set, not merely down-ranked via the -3 edge weight
        # (which only fires on paths that actually traverse the dislike edge —
        # most paths reach the recipe via other ingredients and bypass it).
        for fc_id in pv.dislikes_fc_ids:
            n = pv.node(fc_id)
            label = (n.get("label_es") or n.get("label")) if n else fc_id
            for inc in pv.incoming(fc_id):
                if inc.relation == "contains":
                    rid = inc.source
                    if rid not in blocked:
                        blocked[rid] = (f"Contains {label} (disliked)", fc_id)

        # (b) Forbids reachable from Patient.
        # First, find every node reachable from Patient via clinical edges within max_depth.
        reachable = self._reachable_from_patient(pv)
        # Find FoodCategory ids that are targets of forbids from any reachable node.
        forbidden_fcs: dict[str, tuple[str, str]] = {}   # fc_id -> (reason, blocker_node)
        for src in reachable:
            for e in pv.outgoing(src):
                if e.relation == "forbids":
                    tgt = e.target
                    if tgt not in forbidden_fcs:
                        src_n = pv.node(src) or {}
                        src_label = src_n.get("label_es") or src_n.get("label") or src
                        tgt_n = pv.node(tgt) or {}
                        tgt_label = tgt_n.get("label_es") or tgt_n.get("label") or tgt
                        forbidden_fcs[tgt] = (f"{tgt_label} is forbidden by {src_label}", src)
        # Apply to recipes
        for fc_id, (reason, blocker) in forbidden_fcs.items():
            for inc in pv.incoming(fc_id):
                if inc.relation == "contains":
                    rid = inc.source
                    if rid not in blocked:
                        blocked[rid] = (reason, blocker)

        return blocked

    def _reachable_from_patient(self, pv: PatientView) -> set[str]:
        """BFS from Patient up to max_depth, ignoring blocking edges themselves."""
        start = pv.patient_id()
        seen = {start}
        frontier = deque([(start, 0)])
        while frontier:
            cur, d = frontier.popleft()
            if d >= self.max_depth:
                continue
            for e in pv.outgoing(cur):
                if e.relation in ("forbids", "allergic_to", "dislikes"):
                    # Don't propagate through blockers; we use forbids targets directly elsewhere.
                    continue
                nxt = e.target
                if nxt not in seen:
                    seen.add(nxt)
                    frontier.append((nxt, d + 1))
        return seen

    def _format_blocks(self, pv: PatientView, block_map: dict[str, tuple[str, str]]) -> list[BlockReason]:
        out = []
        for rid, (reason, blocker) in block_map.items():
            n = pv.node(rid) or {}
            out.append(BlockReason(
                recipe_id=rid,
                recipe_name=n.get("label_es") or n.get("label") or rid,
                recipe_index=n.get("recipe_index"),
                reason=reason,
                blocker_node=blocker,
            ))
        return out

    # ---------- meta-path beam search ----------
    def _enumerate_paths(self, pv: PatientView, block_map: dict) -> list[Path]:
        """Beam-search every Patient->Recipe path that matches a META_PATHS
        template. Returns the materialized completed paths (blocked recipes
        dropped).

        Expansion is breadth-first, one edge per round. Recipes are terminal:
        a reverse-`contains` step lands directly on a Recipe and goes to the
        completed set, so it never enters the frontier. The frontier therefore
        only ever holds partial reasoning lines (up to FoodCategory). When that
        frontier exceeds beam_k1, the gate prunes it to beam_k2 — this is the
        fallback safety valve for symptom/constraint combinatorial blow-ups.
        """
        start = pv.patient_id()
        frontier: list[_Partial] = [_Partial(node=start, nodes=[start], rels=[], score=0)]
        completed: list[Path] = []
        gate_fires = 0
        depth = 0
        while frontier and depth < self.max_depth:
            depth += 1
            next_frontier: list[_Partial] = []
            for part in frontier:
                for child in self._expand(pv, part):
                    cn = pv.node(child.node)
                    if cn and cn.get("type") == "Recipe":
                        if child.node in block_map:
                            continue   # hard-filtered recipe
                        completed.append(
                            self._materialize_path(pv, child.nodes, child.rels))
                    else:
                        next_frontier.append(child)
            # Gate: shrink an over-large in-flight frontier (k1 -> k2).
            if len(next_frontier) > self.beam_k1:
                gate_fires += 1
                next_frontier = self._gate_frontier(pv, next_frontier)
            frontier = next_frontier

        logger.info(
            f"meta-path beam: {len(completed)} paths to recipes, "
            f"gate fired {gate_fires}x"
        )
        return completed

    def _expand(self, pv: PatientView, part: _Partial) -> list[_Partial]:
        """Expand a partial path by one edge, restricted to META_PATHS steps
        whose relation-prefix matches this partial."""
        expected = self._expected_steps(tuple(part.rels))
        if not expected:
            return []
        children: list[_Partial] = []
        for rel, ttype in expected:
            if (rel, ttype) == _REVERSE_CONTAINS:
                # Reverse traversal: FoodCategory <-contains- Recipe.
                for e in pv.incoming(part.node):
                    if e.relation != "contains" or e.source in part.nodes:
                        continue
                    children.append(self._advance(part, e.source, "contains"))
            else:
                for e in pv.outgoing(part.node):
                    if e.relation != rel or e.target in part.nodes:
                        continue
                    tn = pv.node(e.target)
                    if not tn or tn.get("type") != ttype:
                        continue
                    children.append(self._advance(part, e.target, rel))
        return children

    @staticmethod
    def _expected_steps(prefix: tuple[str, ...]) -> set[tuple[str, str]]:
        """The set of (relation, target_type) steps any META_PATH allows next,
        given the relation sequence walked so far."""
        d = len(prefix)
        out: set[tuple[str, str]] = set()
        for mp in META_PATHS:
            if d < len(mp) and tuple(s[0] for s in mp[:d]) == prefix:
                out.add(mp[d])
        return out

    @staticmethod
    def _advance(part: _Partial, tgt: str, rel: str) -> _Partial:
        base = EDGE_WEIGHT.get(rel, 0)
        prev_rel = part.rels[-1] if part.rels else None
        bonus = COMBO_BONUS.get((prev_rel, rel), 0) if prev_rel is not None else 0
        return _Partial(
            node=tgt,
            nodes=part.nodes + [tgt],
            rels=part.rels + [rel],
            score=part.score + base + bonus,
        )

    def _gate_frontier(self, pv: PatientView, frontier: list[_Partial]) -> list[_Partial]:
        """Prune an over-large frontier to beam_k2. LLM-judged if llm_gate is
        wired; otherwise deterministic top-k2 by running edge-weight score."""
        if self.llm_gate is not None:
            try:
                kept = self.llm_gate(pv, frontier, self.beam_k2)
                if kept:
                    return list(kept)[: self.beam_k2]
            except Exception as e:  # never let the LLM break the pipeline
                logger.warning(f"llm_gate failed ({e}); falling back to score prune")
        return sorted(frontier, key=lambda p: -p.score)[: self.beam_k2]

    def _group_recipes(self, pv: PatientView, completed: list[Path]) -> list[Recommendation]:
        """Group completed paths by terminal recipe and score each recipe by
        its top diverse paths plus a multi-anchor coverage bonus."""
        from collections import defaultdict
        by_recipe: dict[str, list[Path]] = defaultdict(list)
        for p in completed:
            # The terminal Recipe node, not necessarily p.nodes[-1] — a trailing
            # Price hop (has_price) follows every Recipe (and every FoodCategory
            # anchor) in the materialized path.
            recipe_node = next((n for n in reversed(p.nodes) if n.type == "Recipe"), None)
            if recipe_node:
                by_recipe[recipe_node.id].append(p)

        scored: list[Recommendation] = []
        for rid, paths in by_recipe.items():
            top = self._select_diverse(paths)
            base = sum(p.score for p in top)
            anchors = {p.nodes[1].type for p in top if len(p.nodes) >= 2}
            diversity_bonus = max(0, len(anchors) - 1) * DIVERSITY_BONUS_PER_EXTRA_ANCHOR
            total = base + diversity_bonus
            if total <= 0 and not any(p.score > 0 for p in top):
                continue   # no positive evidence at all
            rnode = pv.node(rid) or {}
            price_node = self._price_node(pv, rid) or {}
            scored.append(Recommendation(
                recipe_id=rid,
                recipe_name=rnode.get("label_es") or rnode.get("label") or rid,
                recipe_index=rnode.get("recipe_index"),
                score=total,
                top_paths=top,
                price_mxn=price_node.get("amount_mxn"),
                price_coverage=price_node.get("coverage"),
                price_includes_estimates=price_node.get("includes_estimates", False),
                price_store_chains=price_node.get("store_chains") or [],
            ))
        scored.sort(key=lambda r: (-r.score, r.recipe_id))
        return scored

    def _final_select(self, pv: PatientView, recs: list[Recommendation]) -> list[Recommendation]:
        """Pick the final top_k_recipes from the deterministic prefilter. LLM-
        judged if llm_select is wired; otherwise the deterministic head."""
        if self.llm_select is not None:
            try:
                chosen = self.llm_select(pv, recs, self.top_k_recipes)
                if chosen:
                    return list(chosen)[: self.top_k_recipes]
            except Exception as e:
                logger.warning(f"llm_select failed ({e}); falling back to score head")
        return recs[: self.top_k_recipes]

    def _select_diverse(self, paths: list[Path]) -> list[Path]:
        """Pick top_k_paths preferring diverse Patient-side anchors.

        The "anchor" is the type of the path's second node (i.e. the first
        non-Patient node) — Symptom, NutritionalRisk, CancerSubgroup, etc.
        Round-robin across anchors so a single high-scoring anchor (e.g.
        NutritionalRisk) can't crowd out other reasoning chains.
        """
        from collections import defaultdict
        by_anchor: dict[str, list[Path]] = defaultdict(list)
        for p in paths:
            anchor = p.nodes[1].type if len(p.nodes) >= 2 else "_other"
            by_anchor[anchor].append(p)
        for lst in by_anchor.values():
            lst.sort(key=lambda p: -p.score)

        # Anchor order: best-scoring anchor first, so symptom-vs-risk ties break by quality.
        anchor_order = sorted(by_anchor.keys(), key=lambda a: -by_anchor[a][0].score)

        selected: list[Path] = []
        while len(selected) < self.top_k_paths:
            progress = False
            for a in anchor_order:
                if by_anchor[a]:
                    selected.append(by_anchor[a].pop(0))
                    progress = True
                    if len(selected) >= self.top_k_paths:
                        break
            if not progress:
                break
        return selected

    def _materialize_path(self, pv: PatientView, node_ids: list[str], rels: list[str]) -> Path:
        nodes = []
        edges = []
        score = 0
        prev_rel: str | None = None
        prev_id: str | None = None
        for i, nid in enumerate(node_ids):
            n = pv.node(nid)
            if n is None:
                # Skip phantom nodes (shouldn't happen but be defensive)
                continue
            nodes.append(PathNode.from_node(n))
            if i > 0 and prev_id is not None:
                rel = rels[i - 1]
                base_w = EDGE_WEIGHT.get(rel, 0)
                bonus = COMBO_BONUS.get((prev_rel, rel), 0) if prev_rel is not None else 0
                w = base_w + bonus
                edges.append(PathEdge(source=prev_id, target=nid, relation=rel, weight=w))
                score += w
                prev_rel = rel
            prev_id = nid
            # Price lives as its own node off FoodCategory/Recipe (has_price),
            # not as descriptor fields, so splice it in as its own hop right
            # where it's attached. Each edge here names its real endpoints, so
            # this renders as a side branch off FoodCategory/Recipe instead of
            # sitting inline between it and whatever real edge comes next —
            # the anchor node keeps its direct edge onward regardless of where
            # this branch lands in the flat `nodes`/`edges` arrays. prev_rel is
            # left untouched so a later real edge's combo-bonus lookup still
            # sees the true preceding relation.
            if n.get("type") in ("FoodCategory", "Recipe"):
                price_node = self._price_node(pv, nid)
                if price_node:
                    nodes.append(PathNode.from_node(price_node))
                    w = EDGE_WEIGHT.get("has_price", 0)
                    edges.append(PathEdge(source=nid, target=price_node["id"], relation="has_price", weight=w))
                    score += w
        return Path(score=score, nodes=nodes, edges=edges)

    @staticmethod
    def _price_node(pv: PatientView, nid: str) -> dict | None:
        """Return the Price node attached to a FoodCategory/Recipe via has_price, if any."""
        for e in pv.outgoing(nid):
            if e.relation == "has_price":
                return pv.node(e.target)
        return None


# ============================================================
# Module-level convenience
# ============================================================

_default_recommender: Recommender | None = None


def get_recommender() -> Recommender:
    global _default_recommender
    if _default_recommender is None:
        _default_recommender = Recommender()
    return _default_recommender


def recommend(profile: dict, intent_symptoms: list[str] | None = None) -> RecommendResult:
    return get_recommender().recommend(profile, intent_symptoms)
