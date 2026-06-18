"""Minimal end-to-end example for the nutrition reasoning engine.

Run from the repo root:  python example.py
"""

from reasoning import Recommender


def main():
    rec = Recommender()  # LLM hooks unset -> deterministic fallbacks

    profile = {
        "basic_info": {"age": "6", "sex": "female", "weight": "16"},
        "medical_info": {
            "diagnosis": "Leucemia",
            "current_symptoms": ["náuseas", "mucositis"],
            "treatment_type": "Quimioterapia",
        },
        "dietary_info": {"allergies": [], "likes": ["arroz"], "dislikes": []},
    }

    result = rec.recommend(profile, intent_symptoms=["náuseas", "mucositis"])

    print(f"Patient: {result.patient_summary}")
    print(f"{len(result.recommendations)} recommendations, "
          f"{len(result.blocked)} blocked\n")

    for r in result.recommendations:
        print(f"[{r.score}] {r.recipe_name}")
        for p in r.top_paths:
            chain = " -> ".join(f"{n.label}({n.type})" for n in p.nodes)
            print(f"    [{p.score}] {chain}")
        print()


if __name__ == "__main__":
    main()
