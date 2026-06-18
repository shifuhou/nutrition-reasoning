"""
Reasoning subsystem
===================
Self-contained package for the clinical knowledge graph + meta-path recipe
recommender. Everything about *how a reasoning path is found* lives here:

    kg_nodes.py / kg_nodes_part2.py   node definitions (source of truth)
    build_kg.py                       assembles nodes + edges -> clinical_graph_data.py
    kg_schema.py                      graph validation
    clinical_graph_data.py            generated clinical KG data (CLINICAL_GRAPH)
    unified_graph.py                  clinical KG + recipes + per-session Patient overlay
    recommender.py                    META_PATHS beam search + scoring + LLM hooks

Regenerate the KG data with:  python -m reasoning.build_kg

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
