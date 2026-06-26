"""
build_kg.py - LEGACY rule-based KG1 draft (superseded by extract_kg.py).

Assembles the hand-written nodes + rule-generated edges into
reasoning/clinical_graph_data.py. Kept for reference; the current KG1 builder is
extract_kg.py (schema-guided extraction from the PAHO guide).
Run: python -m kg_build.kg1_clinical.build_kg
"""
import json
import os
from .kg_nodes import CANCER_GROUPS, CANCER_SUBGROUPS, TREATMENTS, DRUGS
from .kg_nodes_part2 import (SYMPTOMS, NUTRIENT_GOALS, CONSTRAINTS, FOOD_CATEGORIES,
                             SUPPLEMENTS, NUTRITIONAL_RISKS, ASSESSMENT_PARAMS, FEEDING_ROUTES)

def build_all_nodes():
    nodes = []
    for src in [CANCER_GROUPS, CANCER_SUBGROUPS, TREATMENTS, DRUGS, SYMPTOMS,
                NUTRIENT_GOALS, CONSTRAINTS, FOOD_CATEGORIES, SUPPLEMENTS,
                NUTRITIONAL_RISKS, ASSESSMENT_PARAMS, FEEDING_ROUTES]:
        nodes.extend(src)
    return nodes

def edge(src, tgt, rel, **kw):
    e = {"source": src, "target": tgt, "relation": rel}
    e.update(kw)
    return e

def build_all_edges():
    edges = []

    # === 1. Cancer hierarchy: CancerGroup -> CancerSubgroup ===
    for sg in CANCER_SUBGROUPS:
        edges.append(edge(sg["parent_group"], sg["id"], "has_subgroup"))

    # === 2. Cancer -> Treatment (treated_by) ===
    # Most childhood cancers use chemo; specific mappings:
    chemo_groups = ["CG_I","CG_II","CG_III","CG_IV","CG_VI","CG_VII","CG_VIII","CG_IX","CG_X"]
    for g in chemo_groups:
        edges.append(edge(g, "Chemotherapy", "treated_by"))
    radio_groups = ["CG_III","CG_II","CG_IV","CG_VIII","CG_IX","CG_X","CG_XI"]
    for g in radio_groups:
        edges.append(edge(g, "Radiotherapy", "treated_by"))
    surgery_groups = ["CG_III","CG_IV","CG_V","CG_VI","CG_VII","CG_VIII","CG_IX","CG_X","CG_XI","CG_XII"]
    for g in surgery_groups:
        edges.append(edge(g, "Surgery", "treated_by"))
    edges.append(edge("CG_I", "HSCT", "treated_by"))
    edges.append(edge("CG_II", "HSCT", "treated_by"))
    edges.append(edge("CG_I", "Corticosteroids", "treated_by"))
    edges.append(edge("CG_II", "Corticosteroids", "treated_by"))
    # ALL specifically
    edges.append(edge("CS_Ia", "Corticosteroids", "treated_by"))
    edges.append(edge("CS_Ia", "Chemotherapy", "treated_by"))
    edges.append(edge("CS_Ib", "Chemotherapy", "treated_by"))
    edges.append(edge("CS_Ib", "HSCT", "treated_by"))

    # === 3. Treatment -> Drug (uses_drug) ===
    chemo_drugs = ["Busulfan","Carboplatin","Cisplatin","Cyclophosphamide","Cytarabine",
                   "Doxorubicin","Etoposide","Ifosfamide","Methotrexate","Vincristine",
                   "Asparaginase","Mercaptopurine","Irinotecan"]
    for d in chemo_drugs:
        edges.append(edge("Chemotherapy", d, "uses_drug"))
    edges.append(edge("Corticosteroids", "Dexamethasone", "uses_drug"))
    edges.append(edge("Corticosteroids", "Prednisone", "uses_drug"))
    edges.append(edge("HSCT", "Busulfan", "uses_drug"))
    edges.append(edge("HSCT", "Cyclophosphamide", "uses_drug"))

    # === 4. Drug/Treatment -> Symptom (causes_symptom) ===
    # From Table 26 side effects
    drug_symptom_map = {
        "Busulfan": ["Nausea","Vomiting","Anorexia","Constipation","Mucositis","DryMouth"],
        "Carboplatin": ["Nausea","Vomiting","Diarrhea","Anorexia"],
        "Cisplatin": ["Nausea","Vomiting"],
        "Cyclophosphamide": ["Nausea","Vomiting","Anorexia","Mucositis"],
        "Cytarabine": ["Nausea","Vomiting","Diarrhea","Mucositis","Anorexia"],
        "Doxorubicin": ["Nausea","Vomiting","Mucositis","Anorexia"],
        "Etoposide": ["Nausea","Vomiting","Anorexia","Mucositis","Diarrhea"],
        "Ifosfamide": ["Nausea","Vomiting"],
        "Methotrexate": ["Mucositis","Nausea","Vomiting","Diarrhea","Hepatotoxicity"],
        "Vincristine": ["Constipation","Anorexia","Pain"],
        "Dexamethasone": ["Anorexia","Hyperglycemia","InsulinResistance","MuscleWasting","FluidRetention"],
        "Prednisone": ["Anorexia","Hyperglycemia","FluidRetention"],
        "Asparaginase": ["Nausea","Vomiting","Pancreatitis","Hyperglycemia"],
        "Mercaptopurine": ["Nausea","Vomiting","Mucositis","Hepatotoxicity"],
        "Irinotecan": ["Diarrhea","Nausea","Vomiting","Anorexia"],
    }
    # Note: Dexamethasone/Prednisone INCREASE appetite, remap Anorexia to special handling
    # Actually Dex causes increased appetite -> weight gain, not anorexia. Fix:
    drug_symptom_map["Dexamethasone"] = ["Hyperglycemia","InsulinResistance","MuscleWasting","FluidRetention"]
    drug_symptom_map["Prednisone"] = ["Hyperglycemia","FluidRetention"]

    for drug_id, symptoms in drug_symptom_map.items():
        for s in symptoms:
            edges.append(edge(drug_id, s, "causes_symptom"))

    # Treatment-level symptom links
    edges.append(edge("Chemotherapy", "Nausea", "causes_symptom"))
    edges.append(edge("Chemotherapy", "Vomiting", "causes_symptom"))
    edges.append(edge("Chemotherapy", "Anorexia", "causes_symptom"))
    edges.append(edge("Chemotherapy", "Anemia", "causes_symptom"))
    edges.append(edge("Chemotherapy", "Neutropenia", "causes_symptom"))
    edges.append(edge("Chemotherapy", "Mucositis", "causes_symptom"))
    edges.append(edge("Chemotherapy", "Fatigue", "causes_symptom"))
    edges.append(edge("Chemotherapy", "WeightLoss", "causes_symptom"))
    edges.append(edge("Radiotherapy", "Nausea", "causes_symptom"))
    edges.append(edge("Radiotherapy", "Anorexia", "causes_symptom"))
    edges.append(edge("Radiotherapy", "Mucositis", "causes_symptom"))
    edges.append(edge("Radiotherapy", "Dysphagia", "causes_symptom"))
    edges.append(edge("Radiotherapy", "DryMouth", "causes_symptom"))
    edges.append(edge("Radiotherapy", "Diarrhea", "causes_symptom"))
    edges.append(edge("Surgery", "Anorexia", "causes_symptom"))
    edges.append(edge("Surgery", "WeightLoss", "causes_symptom"))
    edges.append(edge("HSCT", "Nausea", "causes_symptom"))
    edges.append(edge("HSCT", "Vomiting", "causes_symptom"))
    edges.append(edge("HSCT", "Mucositis", "causes_symptom"))
    edges.append(edge("HSCT", "Diarrhea", "causes_symptom"))
    edges.append(edge("HSCT", "Neutropenia", "causes_symptom"))
    edges.append(edge("HSCT", "Anorexia", "causes_symptom"))
    # Cancer groups with specific nutritional risks
    edges.append(edge("CG_I", "Anemia", "increases_risk_of"))
    edges.append(edge("CG_I", "Neutropenia", "increases_risk_of"))
    edges.append(edge("CG_III", "Risk_Obesity", "increases_risk_of"))  # Brain tumors -> obesity risk

    # === 5. Drug -> Food interactions (drug_interaction / forbids) ===
    edges.append(edge("Busulfan", "grasoso", "forbids", note="Consume 2hr before/after eating"))
    edges.append(edge("Cisplatin", "olores fuertes", "forbids"))
    edges.append(edge("Methotrexate", "remedios caseros", "forbids", note="Avoid folic acid-rich supplements during treatment"))
    edges.append(edge("Irinotecan", "toronja", "forbids", note="Grapefruit interacts with drug"))
    edges.append(edge("Mercaptopurine", "lácteos no pasteurizados", "forbids", note="Take on empty stomach; avoid dairy within 2hr"))
    edges.append(edge("Asparaginase", "grasoso", "forbids", note="Low-fat diet if pancreatitis develops"))
    edges.append(edge("Dexamethasone", "cítricos", "drug_interaction", note="Monitor sugar intake"))
    edges.append(edge("Prednisone", "olores fuertes", "drug_interaction", note="Low-sodium diet recommended"))

    # === 6. Symptom -> NutrientGoal (requires_goal) ===
    sym_goal = {
        "Nausea": [],
        "Vomiting": ["Hydration","Electrolytes"],
        "Anorexia": ["HighCalorie","HighProtein"],
        "Anemia": ["HighIron","HighProtein","VitaminC"],
        "Diarrhea": ["Hydration","Electrolytes"],
        "Constipation": ["HighFiber","Hydration"],
        "WeightLoss": ["HighCalorie","HighProtein","HighLipid","Omega3"],
        "Mucositis": [],
        "Dysphagia": ["HighCalorie"],
        "DryMouth": ["Hydration"],
        "Hyperglycemia": ["LowGlycemic"],
        "Pancreatitis": ["LowFat"],
        "Fatigue": ["HighCalorie","HighProtein","HighIron"],
        "FluidRetention": ["LowSodium"],
        "InsulinResistance": ["LowGlycemic","HighLipid"],
        "MuscleWasting": ["HighProtein","HighCalorie"],
        "Fever": ["Hydration","HighCalorie"],
    }
    for sym, goals in sym_goal.items():
        for g in goals:
            edges.append(edge(sym, g, "requires_goal"))

    # === 7. Symptom -> Constraint (requires_constraint) ===
    sym_constraint = {
        "Nausea": ["Bland","ColdOrRoomTemp","Odorless","SmallPortions"],
        "Vomiting": ["Bland","SmallPortions","LiquidDiet"],
        "Anorexia": ["SmallPortions","HighEnergyDensity"],
        "Mucositis": ["SoftTexture","ColdOrRoomTemp","Bland","NonAcidic"],
        "Dysphagia": ["SoftTexture","LiquidDiet"],
        "DryMouth": ["SoftTexture","LiquidDiet"],
        "Diarrhea": ["LowFiber","Bland"],
        "Constipation": [],
        "Neutropenia": ["CookedOnly","Pasteurized","LowBacterial","SafeWater","NoRawFoods"],
        "Pancreatitis": ["Bland"],
        "Fever": ["CookedOnly","SafeWater"],
    }
    for sym, constraints in sym_constraint.items():
        for c in constraints:
            edges.append(edge(sym, c, "requires_constraint"))

    # === 8. Symptom -> FoodCategory (forbids) ===
    sym_forbids = {
        "Nausea": ["grasoso","picante","olores fuertes"],
        "Mucositis": ["picante","cítricos","pan tostado","galletas"],
        "Neutropenia": ["carne cruda","pescado crudo","huevo crudo","lácteos no pasteurizados","comida callejera","embutidos","remedios caseros"],
        "Diarrhea": ["grasoso","picante","cítricos"],
        "Hyperglycemia": [],  # managed via LowGlycemic constraint
        "Pancreatitis": ["grasoso"],
        "Fever": ["carne cruda","pescado crudo","huevo crudo","comida callejera"],
    }
    for sym, foods in sym_forbids.items():
        for f in foods:
            edges.append(edge(sym, f, "forbids"))

    # === 9. Symptom -> FoodCategory (helped_by) ===
    edges.append(edge("Nausea", "jengibre", "helped_by"))
    edges.append(edge("Nausea", "galletas", "helped_by"))
    edges.append(edge("Nausea", "gelatina", "helped_by"))
    edges.append(edge("Constipation", "papaya", "helped_by"))
    edges.append(edge("Constipation", "avena", "helped_by"))
    edges.append(edge("Diarrhea", "plátano", "helped_by"))
    edges.append(edge("Diarrhea", "arroz", "helped_by"))
    edges.append(edge("DryMouth", "gelatina", "helped_by"))
    edges.append(edge("Anorexia", "aguacate", "helped_by"))  # high energy density

    # === 10. NutrientGoal -> FoodCategory (found_in) ===
    goal_food = {
        "HighIron": ["carne magra","lentejas","espinaca","frijol"],
        "HighProtein": ["pollo","huevo","carne magra","pescado","lentejas","tofu"],
        "HighCalorie": ["aceite vegetal","aguacate","leche","papa","arroz","pasta"],
        "Hydration": ["gelatina","caldo","agua de fruta"],
        "Electrolytes": ["plátano","caldo","papa"],
        "HighFiber": ["avena","frijol","lentejas","papaya","pera"],
        "HighLipid": ["aceite vegetal","aguacate","yogurt"],
        "Omega3": ["pescado"],
        "VitaminC": ["papaya","manzana"],
        "VitaminD": ["huevo","pescado","leche"],
        "Calcium": ["leche","yogurt","queso pasteurizado","tortilla"],
        "FolicAcid": ["espinaca","lentejas","frijol"],
        "Zinc": ["carne magra","pollo","frijol"],
        "LowGlycemic": ["lentejas","frijol","avena","zanahoria"],
        "LowFat": ["pollo","pescado","zanahoria","calabaza","arroz"],
        "LowSodium": ["papa","arroz","manzana","plátano"],
    }
    for goal, foods in goal_food.items():
        for f in foods:
            edges.append(edge(goal, f, "found_in"))

    # === 11. Constraint -> FoodCategory (compatible_with) ===
    constraint_food = {
        "Bland": ["arroz","papa","pan tostado","galletas","gelatina","pollo","avena","plátano","pasta"],
        "SoftTexture": ["gelatina","yogurt","papa","plátano","manzana","caldo","avena","calabaza","aguacate"],
        "ColdOrRoomTemp": ["gelatina","yogurt","plátano","agua de fruta"],
        "LowFiber": ["arroz","papa","pollo","pescado","pan tostado","huevo","pasta","galletas"],
        "CookedOnly": ["pollo","huevo","carne magra","pescado","arroz","papa","zanahoria","espinaca","frijol","lentejas"],
        "SmallPortions": [],  # applies to all, no specific food compat needed
        "HighEnergyDensity": ["aceite vegetal","aguacate","leche","yogurt","queso pasteurizado"],
        "LiquidDiet": ["caldo","gelatina","agua de fruta","leche","yogurt"],
        "NonAcidic": ["arroz","papa","pollo","plátano","gelatina","avena","galletas"],
        "LowBacterial": ["pollo","huevo","arroz","papa","pan tostado","pasta","leche"],
    }
    for c, foods in constraint_food.items():
        for f in foods:
            edges.append(edge(c, f, "compatible_with"))

    # === 12. Supplement edges ===
    edges.append(edge("Supp_Glutamine", "Mucositis", "supplement_for"))
    edges.append(edge("Supp_Omega3", "WeightLoss", "supplement_for"))
    edges.append(edge("Supp_Omega3", "Omega3", "supplement_for"))
    edges.append(edge("Supp_Multivitamin", "Risk_SevereUndernutrition", "supplement_for"))
    edges.append(edge("Supp_HighProtein", "HighProtein", "supplement_for"))
    edges.append(edge("Supp_Polymeric", "HighCalorie", "supplement_for"))
    edges.append(edge("Supp_Polymeric", "HighProtein", "supplement_for"))
    edges.append(edge("Supp_Hydrolyzed", "Diarrhea", "supplement_for"))
    edges.append(edge("Supp_Prebiotics", "Diarrhea", "supplement_for"))
    edges.append(edge("Supp_Probiotics", "Diarrhea", "supplement_for"))
    # Contraindications
    edges.append(edge("Supp_Probiotics", "Neutropenia", "contraindicated_in"))

    # === 13. NutritionalRisk edges ===
    for ap in ["Assess_BMI_A","Assess_W_H","Assess_MUAC","Assess_WeightChange","Assess_IdealWeight"]:
        edges.append(edge(ap, "Risk_SevereUndernutrition", "indicates_risk"))
        edges.append(edge(ap, "Risk_ModerateUndernutrition", "indicates_risk"))
        edges.append(edge(ap, "Risk_Overweight", "indicates_risk"))
        edges.append(edge(ap, "Risk_Obesity", "indicates_risk"))

    edges.append(edge("Risk_SevereUndernutrition", "Route_Enteral", "risk_requires_route"))
    edges.append(edge("Risk_SevereUndernutrition", "Route_Parenteral", "risk_requires_route"))
    edges.append(edge("Risk_ModerateUndernutrition", "Route_OralSupp", "risk_requires_route"))
    edges.append(edge("Risk_ModerateUndernutrition", "Route_Enteral", "risk_requires_route"))
    edges.append(edge("Risk_LowWeight", "Route_OralSupp", "risk_requires_route"))
    edges.append(edge("Risk_Normal", "Route_Oral", "risk_requires_route"))
    edges.append(edge("Risk_SevereUndernutrition", "HighCalorie", "risk_requires_goal"))
    edges.append(edge("Risk_SevereUndernutrition", "HighProtein", "risk_requires_goal"))
    edges.append(edge("Risk_ModerateUndernutrition", "HighCalorie", "risk_requires_goal"))
    edges.append(edge("Risk_ModerateUndernutrition", "HighProtein", "risk_requires_goal"))
    edges.append(edge("Risk_Overweight", "LowGlycemic", "risk_requires_goal"))
    edges.append(edge("Risk_Obesity", "LowGlycemic", "risk_requires_goal"))
    edges.append(edge("Risk_Obesity", "LowFat", "risk_requires_goal"))

    # === 14. Treatment -> Constraint (phase_modifies) ===
    edges.append(edge("Chemotherapy", "CookedOnly", "phase_modifies"))
    edges.append(edge("Chemotherapy", "SafeWater", "phase_modifies"))
    edges.append(edge("Chemotherapy", "LowBacterial", "phase_modifies"))
    edges.append(edge("HSCT", "CookedOnly", "phase_modifies"))
    edges.append(edge("HSCT", "Pasteurized", "phase_modifies"))
    edges.append(edge("HSCT", "LowBacterial", "phase_modifies"))
    edges.append(edge("HSCT", "SafeWater", "phase_modifies"))
    edges.append(edge("HSCT", "NoRawFoods", "phase_modifies"))
    edges.append(edge("Radiotherapy", "SmallPortions", "phase_modifies"))
    edges.append(edge("Surgery", "SmallPortions", "phase_modifies"))
    edges.append(edge("Surgery", "LiquidDiet", "phase_modifies"))

    return edges


def build_graph():
    nodes = build_all_nodes()
    edges = build_all_edges()
    return {"nodes": nodes, "edges": edges}


def write_clinical_graph_data(graph, output_path=None):
    """Write graph to Python file as CLINICAL_GRAPH dict.

    Defaults to clinical_graph_data.py *inside this package* regardless of CWD,
    so `python -m reasoning.build_kg` regenerates the file in the right place.
    """
    if output_path is None:
        # repo_root/reasoning/clinical_graph_data.py (the file the engine loads)
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        output_path = os.path.join(repo_root, "reasoning", "clinical_graph_data.py")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write('# Clinical Knowledge Graph (Auto-generated by build_kg.py)\n')
        f.write('# Sources:\n')
        f.write('#   - ICCC-3: Steliarova-Foucher et al., Cancer 2005;103(7):1457-67\n')
        f.write('#   - Nutritional Care Guide for Pediatric Cancer, PAHO 2022\n')
        f.write('#\n')
        f.write('# Node Types: CancerGroup, CancerSubgroup, Treatment, Drug, Symptom,\n')
        f.write('#   NutrientGoal, Constraint, FoodCategory, Supplement,\n')
        f.write('#   NutritionalRisk, AssessmentParam, FeedingRoute\n')
        f.write('#\n')
        f.write('# Relationship Types: has_subgroup, treated_by, uses_drug, causes_symptom,\n')
        f.write('#   drug_interaction, requires_goal, requires_constraint, forbids,\n')
        f.write('#   helped_by, found_in, compatible_with, indicates_risk,\n')
        f.write('#   risk_requires_route, risk_requires_goal, supplement_for,\n')
        f.write('#   contraindicated_in, increases_risk_of, phase_modifies\n')
        f.write('\n')
        f.write('CLINICAL_GRAPH = ')
        f.write(json.dumps(graph, indent=2, ensure_ascii=False))
        f.write('\n\nif __name__ == "__main__":\n')
        f.write('    import json\n')
        f.write('    print(json.dumps(CLINICAL_GRAPH, indent=2, ensure_ascii=False))\n')


if __name__ == "__main__":
    graph = build_graph()

    # Stats
    nodes = graph["nodes"]
    edges = graph["edges"]
    type_counts = {}
    for n in nodes:
        t = n["type"]
        type_counts[t] = type_counts.get(t, 0) + 1
    rel_counts = {}
    for e in edges:
        r = e["relation"]
        rel_counts[r] = rel_counts.get(r, 0) + 1

    print(f"✅ KG Built Successfully!")
    print(f"   Total Nodes: {len(nodes)}")
    print(f"   Total Edges: {len(edges)}")
    print(f"\n   Node Types:")
    for t, c in sorted(type_counts.items()):
        print(f"     {t}: {c}")
    print(f"\n   Edge Types:")
    for r, c in sorted(rel_counts.items()):
        print(f"     {r}: {c}")

    # Validate
    from .kg_schema import validate_graph
    result = validate_graph(graph)
    print(f"\n   Schema Validation: {'✅ PASS' if result['valid'] else '❌ FAIL'}")
    if result["errors"]:
        print(f"   Errors ({len(result['errors'])}):")
        for e in result["errors"][:10]:
            print(f"     ❌ {e}")
    if result["warnings"]:
        print(f"   Warnings ({len(result['warnings'])}):")
        for w in result["warnings"][:10]:
            print(f"     ⚠️ {w}")

    # Write output
    write_clinical_graph_data(graph)
    print(f"\n✅ Written to clinical_graph_data.py")

    # Backward compatibility test
    print(f"\n🔍 Backward Compatibility Test...")
    from collections import defaultdict
    adj = defaultdict(list)
    for e in edges:
        adj[e["source"]].append(e)

    # Test: Leukemia -> ... -> food recommendations
    node_map = {n["id"]: n for n in nodes}
    visited = set()
    queue = [("CG_I", 0)]
    visited.add("CG_I")
    trace = []
    while queue:
        nid, depth = queue.pop(0)
        if depth > 4:
            continue
        for e in adj[nid]:
            tgt = e["target"]
            if tgt not in visited:
                visited.add(tgt)
                trace.append(f"  {'  '*depth}{nid} --[{e['relation']}]--> {tgt} ({node_map.get(tgt,{}).get('label','')})")
                queue.append((tgt, depth+1))

    print(f"   Leukemia traversal reached {len(visited)} nodes:")
    for t in trace[:30]:
        print(t)
    if len(trace) > 30:
        print(f"   ... and {len(trace)-30} more")
