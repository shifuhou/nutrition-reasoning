"""
Reasoning subsystem
===================
Self-contained runtime package for the clinical knowledge graph + meta-path recipe
recommender. Everything about *how a reasoning path is found* lives here:

    clinical_graph_data.py            generated clinical KG data (KG1, CLINICAL_GRAPH)
    unified_graph.py                  clinical KG + recipes (KG2) + per-session Patient overlay
    recommender.py                    META_PATHS beam search + scoring + LLM hooks
    llm.py                            Bedrock Claude recommender hooks

The two graph-build pipelines that PRODUCE the data this engine consumes live in
the separate `kg_build/` package (kg1_clinical/ and kg2_recipes/). Regenerate KG1
with:  python -m kg_build.kg1_clinical.extract_kg

Public API (import from `reasoning` directly):
    from reasoning import get_recommender, recommend, Recommender
    from reasoning import get_graph, classify_nutritional_risk, compute_weight_z
"""

from .recommender import Recommender, get_recommender, recommend
from .unified_graph import (
    Edge,
    PatientView,
    UnifiedGraph,
    PATIENT_ID,
    get_graph,
    reset_graph,
    classify_nutritional_risk,
    compute_weight_z,
)

__all__ = [
    "Recommender",
    "get_recommender",
    "recommend",
    "Edge",
    "PatientView",
    "UnifiedGraph",
    "PATIENT_ID",
    "get_graph",
    "reset_graph",
    "classify_nutritional_risk",
    "compute_weight_z",
]
