"""
Knowledge Graph Schema for Pediatric Cancer Nutrition
=====================================================
Defines node types, relationship types, and validation logic.

Sources:
- ICCC-3 (Steliarova-Foucher et al., Cancer 2005)
- Nutritional Care Guide for Pediatric Cancer (PAHO, 2022)
"""

# ============================================================
# Node Type Definitions
# ============================================================

NODE_TYPES = {
    "CancerGroup": {
        "description": "ICCC-3 Level 1 main diagnostic groups (I–XII)",
        "required_fields": ["id", "label", "type", "iccc_code"],
        "optional_fields": ["label_es", "description"],
    },
    "CancerSubgroup": {
        "description": "ICCC-3 Level 2 diagnostic subgroups (Ia, Ib, ...)",
        "required_fields": ["id", "label", "type", "iccc_code", "parent_group"],
        "optional_fields": ["label_es", "icd_o3_morphology", "description"],
    },
    "Treatment": {
        "description": "Medical interventions (Chemotherapy, Radiotherapy, Surgery, HSCT)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "description"],
    },
    "Drug": {
        "description": "Specific chemotherapy or treatment drugs",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "side_effects_text", "food_interaction_text"],
    },
    "Symptom": {
        "description": "Treatment side effects or disease symptoms affecting nutrition",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "description", "severity_levels"],
    },
    "NutrientGoal": {
        "description": "Nutritional objectives (e.g., High Protein, High Iron)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "target_range", "unit"],
    },
    "Constraint": {
        "description": "Dietary modifications (e.g., Soft Texture, Low Fiber)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "description"],
    },
    "FoodCategory": {
        "description": "General food categories or specific food items",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "food_group", "safety_notes"],
    },
    "Supplement": {
        "description": "Oral/enteral nutritional supplements and special products",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "description", "dosage", "indications"],
    },
    "NutritionalRisk": {
        "description": "Nutritional risk categories based on assessment",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "z_score_range", "description"],
    },
    "AssessmentParam": {
        "description": "Anthropometric and biochemical assessment parameters",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "normal_range", "unit", "interpretation"],
    },
    "FeedingRoute": {
        "description": "Feeding methods (Oral, Enteral, Parenteral)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "description", "indications"],
    },
    "Patient": {
        "description": "Per-session runtime-injected patient node (the chat user / their child)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "age", "sex", "summary"],
    },
    "Recipe": {
        "description": "Concrete recipe from the Mexican nutrition table (new_foods.pkl)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "tipo_es", "main_ingredients", "cooking_methods", "seasonings", "recipe_index"],
    },
    "ClinicalRationale": {
        "description": "Clinical mechanism node that explains WHY a symptom requires a particular constraint or food category. Sits between Symptom and Constraint/FoodCategory to surface the medical reasoning.",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "description"],
    },
    "Price": {
        "description": "Grocery price data for a FoodCategory ingredient or aggregate price for a Recipe (kg_build/kg2_recipes/enrich_prices.py)",
        "required_fields": ["id", "label", "type"],
        "optional_fields": ["label_es", "amount_mxn", "currency", "source",
                             "brands", "store_chains", "coverage", "includes_estimates"],
    },
}

# ============================================================
# Relationship Type Definitions
# ============================================================

RELATIONSHIP_TYPES = {
    "has_subgroup": {
        "description": "Cancer group contains a subgroup",
        "valid_source": ["CancerGroup"],
        "valid_target": ["CancerSubgroup"],
    },
    "treated_by": {
        "description": "Cancer type is treated by a treatment modality",
        "valid_source": ["CancerGroup", "CancerSubgroup"],
        "valid_target": ["Treatment"],
    },
    "uses_drug": {
        "description": "Treatment protocol includes this drug",
        "valid_source": ["Treatment"],
        "valid_target": ["Drug"],
    },
    "causes_symptom": {
        "description": "Treatment or drug causes this side effect",
        "valid_source": ["Treatment", "Drug"],
        "valid_target": ["Symptom"],
    },
    "drug_interaction": {
        "description": "Drug has interaction with this food (avoid or timing)",
        "valid_source": ["Drug"],
        "valid_target": ["FoodCategory"],
    },
    "requires_goal": {
        "description": "Symptom or risk requires this nutritional goal",
        "valid_source": ["Symptom", "NutritionalRisk"],
        "valid_target": ["NutrientGoal"],
    },
    "requires_constraint": {
        "description": "Symptom requires this dietary modification",
        "valid_source": ["Symptom"],
        "valid_target": ["Constraint"],
    },
    "forbids": {
        "description": "Symptom or constraint forbids this food category",
        "valid_source": ["Symptom", "Constraint", "Drug"],
        "valid_target": ["FoodCategory"],
    },
    "helped_by": {
        "description": "Symptom is helped by this food or supplement",
        "valid_source": ["Symptom"],
        "valid_target": ["FoodCategory", "Supplement"],
    },
    "found_in": {
        "description": "Nutrient goal is found in this food category",
        "valid_source": ["NutrientGoal"],
        "valid_target": ["FoodCategory"],
    },
    "compatible_with": {
        "description": "Constraint is compatible with this food category",
        "valid_source": ["Constraint"],
        "valid_target": ["FoodCategory"],
    },
    "indicates_risk": {
        "description": "Assessment parameter indicates this nutritional risk level",
        "valid_source": ["AssessmentParam"],
        "valid_target": ["NutritionalRisk"],
    },
    "risk_requires_route": {
        "description": "Nutritional risk level requires this feeding route",
        "valid_source": ["NutritionalRisk"],
        "valid_target": ["FeedingRoute"],
    },
    "risk_requires_goal": {
        "description": "Nutritional risk level requires this nutrient goal",
        "valid_source": ["NutritionalRisk"],
        "valid_target": ["NutrientGoal"],
    },
    "supplement_for": {
        "description": "Supplement is indicated for this symptom or goal",
        "valid_source": ["Supplement"],
        "valid_target": ["Symptom", "NutrientGoal", "NutritionalRisk"],
    },
    "contraindicated_in": {
        "description": "Supplement is contraindicated in this condition",
        "valid_source": ["Supplement"],
        "valid_target": ["Symptom", "Constraint"],
    },
    "increases_risk_of": {
        "description": "Cancer group or treatment increases risk of this nutritional issue",
        "valid_source": ["CancerGroup", "CancerSubgroup", "Treatment"],
        "valid_target": ["NutritionalRisk", "Symptom"],
    },
    "phase_modifies": {
        "description": "Treatment phase imposes this dietary constraint",
        "valid_source": ["Treatment"],
        "valid_target": ["Constraint"],
    },
    # ------------------------------------------------------------
    # Patient-attached relations (runtime-injected per session)
    # ------------------------------------------------------------
    "has_diagnosis": {
        "description": "Patient has been diagnosed with this cancer subgroup/group",
        "valid_source": ["Patient"],
        "valid_target": ["CancerSubgroup", "CancerGroup"],
    },
    "experiences_symptom": {
        "description": "Patient is currently experiencing this symptom",
        "valid_source": ["Patient"],
        "valid_target": ["Symptom"],
    },
    "on_treatment": {
        "description": "Patient is currently on this treatment / treatment phase",
        "valid_source": ["Patient"],
        "valid_target": ["Treatment"],
    },
    "allergic_to": {
        "description": "Patient is allergic to this food (hard block)",
        "valid_source": ["Patient"],
        "valid_target": ["FoodCategory"],
    },
    "likes": {
        "description": "Patient prefers this food (soft positive score)",
        "valid_source": ["Patient"],
        "valid_target": ["FoodCategory"],
    },
    "dislikes": {
        "description": "Patient avoids this food (soft negative score)",
        "valid_source": ["Patient"],
        "valid_target": ["FoodCategory"],
    },
    # ------------------------------------------------------------
    # Recipe-attached relation
    # ------------------------------------------------------------
    "contains": {
        "description": "Recipe contains this food category / ingredient",
        "valid_source": ["Recipe"],
        "valid_target": ["FoodCategory"],
    },
    # ------------------------------------------------------------
    # ClinicalRationale linking relations
    # ------------------------------------------------------------
    "manifests_as": {
        "description": "Symptom manifests as / triggers this underlying clinical mechanism",
        "valid_source": ["Symptom"],
        "valid_target": ["ClinicalRationale"],
    },
    "addressed_by": {
        "description": "Clinical mechanism is addressed by adopting this dietary constraint or food strategy",
        "valid_source": ["ClinicalRationale"],
        "valid_target": ["Constraint", "FoodCategory", "NutrientGoal"],
    },
    # ------------------------------------------------------------
    # Price linking relation
    # ------------------------------------------------------------
    "has_price": {
        "description": "Food category or recipe has this price data node",
        "valid_source": ["FoodCategory", "Recipe"],
        "valid_target": ["Price"],
    },
}


# ============================================================
# Validation
# ============================================================

def validate_graph(graph_data):
    """
    Validate a CLINICAL_GRAPH dict for schema compliance.
    
    Args:
        graph_data: dict with "nodes" and "edges" lists
    
    Returns:
        dict with "valid" (bool), "errors" (list), "warnings" (list), "stats" (dict)
    """
    errors = []
    warnings = []
    node_ids = set()
    node_type_counts = {}
    edge_type_counts = {}

    # Validate nodes
    for node in graph_data.get("nodes", []):
        nid = node.get("id")
        ntype = node.get("type")

        if not nid:
            errors.append(f"Node missing 'id': {node}")
            continue
        if nid in node_ids:
            errors.append(f"Duplicate node ID: {nid}")
        node_ids.add(nid)

        if ntype not in NODE_TYPES:
            warnings.append(f"Node '{nid}' has unknown type '{ntype}'")
        else:
            schema = NODE_TYPES[ntype]
            for field in schema["required_fields"]:
                if field not in node:
                    errors.append(f"Node '{nid}' (type={ntype}) missing required field '{field}'")

        node_type_counts[ntype] = node_type_counts.get(ntype, 0) + 1

    # Validate edges
    for edge in graph_data.get("edges", []):
        src = edge.get("source")
        tgt = edge.get("target")
        rel = edge.get("relation")

        if src not in node_ids:
            errors.append(f"Edge references unknown source '{src}'")
        if tgt not in node_ids:
            errors.append(f"Edge references unknown target '{tgt}'")

        if rel not in RELATIONSHIP_TYPES:
            warnings.append(f"Edge '{src}' -> '{tgt}' has unknown relation '{rel}'")
        else:
            rschema = RELATIONSHIP_TYPES[rel]
            # Check source type
            src_node = next((n for n in graph_data["nodes"] if n["id"] == src), None)
            tgt_node = next((n for n in graph_data["nodes"] if n["id"] == tgt), None)
            if src_node and src_node["type"] not in rschema["valid_source"]:
                warnings.append(
                    f"Edge '{src}'-[{rel}]->'{tgt}': source type '{src_node['type']}' "
                    f"not in valid sources {rschema['valid_source']}"
                )
            if tgt_node and tgt_node["type"] not in rschema["valid_target"]:
                warnings.append(
                    f"Edge '{src}'-[{rel}]->'{tgt}': target type '{tgt_node['type']}' "
                    f"not in valid targets {rschema['valid_target']}"
                )

        edge_type_counts[rel] = edge_type_counts.get(rel, 0) + 1

    stats = {
        "total_nodes": len(node_ids),
        "total_edges": len(graph_data.get("edges", [])),
        "node_types": node_type_counts,
        "edge_types": edge_type_counts,
    }

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
    }


if __name__ == "__main__":
    import json
    from reasoning.clinical_graph_data import CLINICAL_GRAPH

    result = validate_graph(CLINICAL_GRAPH)
    print(f"Valid: {result['valid']}")
    print(f"Errors: {len(result['errors'])}")
    print(f"Warnings: {len(result['warnings'])}")
    print(f"\nStats:")
    print(json.dumps(result["stats"], indent=2))

    if result["errors"]:
        print("\n--- ERRORS ---")
        for e in result["errors"][:20]:
            print(f"  ❌ {e}")
    if result["warnings"]:
        print("\n--- WARNINGS ---")
        for w in result["warnings"][:20]:
            print(f"  ⚠️ {w}")
