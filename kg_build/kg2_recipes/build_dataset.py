"""
build_dataset.py — Build the KG2 food/recipe source from TABLAS_ALIMENTOS.pdf.

`TABLAS_ALIMENTOS.pdf` is the Mexican food-composition database (~600 pages). This
script parses it with pdfplumber, reconstructs each food's table block into a flat
record (Spanish + English descriptions + the full nutrient columns), and writes:

  - tables.pkl  the RAW pdfplumber tables (list[list[list]]), before reconstruction
  - foods.pkl   the reconstructed rows — a list of 1672 single-element lists
                [ {record}, ] (this is the exact format the notebook produced)

A 100-row subset of `foods.pkl` is later enriched with `main_ingredients` /
`cooking_methods` / `seasonings` to produce `new_foods.pkl` (== `data.pkl`'s
`new_recipes`), which is what `reasoning/unified_graph.py` loads. That enrichment
step is NOT part of this script.

This is a faithful port of build_dataset.ipynb. **Build-time only** — it is not
imported by the reasoning engine and needs pdfplumber + pandas.

Run from the repo root (re-extraction is slow — only needed if the PDF changes):
    python -m kg_build.kg2_recipes.build_dataset             # -> foods.pkl (+ tables.pkl)
    python -m kg_build.kg2_recipes.build_dataset --pages 30-629 --out foods.pkl
"""
import argparse
import pickle
import re
from typing import Any, Dict, List

# Source-header (Spanish) -> snake_case column name.
RENAME_MAP = {
    "Porción comestible": "edible_portion_percent",
    "Energía_kJ": "energy_kj",
    "Energía_kcal": "energy_kcal",
    "Humedad": "water_g",
    "Cenizas": "ashes_g",
    "Extracto etéreo": "ether_extract_g",
    "Á. G. S.": "saturated_fat_g",
    "A.G.M.I.": "monounsaturated_fat_g",
    "A.G.P.I.": "polyunsaturated_fat_g",
    "Colesterol": "cholesterol_mg",
    "Proteína bruta": "protein_g",
    "Hidratos de carbono": "carbohydrates_g",
    "Azúcares": "sugars_g",
    "Fibra bruta": "fiber_g",
    "Fibra D.T.": "total_dietary_fiber_g",
    "Fibra D. Insol.": "insoluble_fiber_g",
    "Ca": "calcium_mg",
    "P": "phosphorus_mg",
    "Fe": "iron_mg",
    "Na": "sodium_mg",
    "K": "potassium_mg",
    "Mg": "magnesium_mg",
    "Cu": "copper_mg",
    "Zn": "zinc_mg",
    "Mn": "manganese_mg",
    "Se": "selenium_mg",
    "Li": "lithium_mg",
    "Vit. A (U.I.)": "vitamin_a_UI",
    "Vit. A (mg RAE)": "vitamin_a_rae_mg",
    "Carotenos": "carotene_mg",
    "B-carotenos": "beta_carotene_mg",
    "Vit. B1": "vitamin_b1_mg",
    "Vit. B2": "vitamin_b2_mg",
    "Niacina": "niacin_mg",
    "Ac. Ascórbico": "vitamin_c_mg",
    "Vit. B6": "vitamin_b6_mg",
    "Vit. B12": "vitamin_b12_mcg",
    "Ácido fólico": "folic_acid_mg",
    "Folato": "folate_mcg_dfe",
    "Vit. D": "vitamin_d_mcg",
}


def is_numeric_like(x: str) -> bool:
    """True if a cell looks like a number or the '*' placeholder."""
    if x is None:
        return False
    x = x.strip()
    if not x:
        return False
    if x == "*":
        return True
    return bool(re.fullmatch(r"\d+(?:\.\d+)?", x))


def reconstruct_food_from_table(table: List[List[Any]]) -> Dict[str, Any]:
    """Turn one pdfplumber table (list[list]) into a flat food record dict.

    Row 0 is the big table header, row 1 holds the meta info (tipo / description /
    type / food description / scientific name); from row 2 on, (header, values)
    pairs carry the nutrient columns.
    """
    if not table or len(table) < 3:
        return {}

    meta_row = table[1]
    header_row = table[0]

    def find_col(name_part: str) -> int:
        for i, v in enumerate(header_row):
            if isinstance(v, str) and name_part.lower() in v.lower():
                return i
        return -1

    idx_tipo = find_col("Tipo")
    idx_desc_es = find_col("Descripción alimento")
    idx_type_en = find_col("Type")
    idx_desc_en = find_col("Food description")
    idx_scientific = find_col("Nombre Científico")

    def first_line(cell):
        if not isinstance(cell, str):
            return None
        return cell.split("\n", 1)[0].strip()

    result: Dict[str, Any] = {}
    result["tipo_es"] = first_line(meta_row[idx_tipo]) if idx_tipo != -1 else None
    result["desc_es"] = first_line(meta_row[idx_desc_es]) if idx_desc_es != -1 else None
    result["type_en"] = first_line(meta_row[idx_type_en]) if idx_type_en != -1 else None
    result["desc_en"] = first_line(meta_row[idx_desc_en]) if idx_desc_en != -1 else None
    result["scientific_name"] = (first_line(meta_row[idx_scientific])
                                 if idx_scientific != -1 else None)

    # From row 2 on, find (header, values) pairs where the values row is numeric.
    r = 2
    while r < len(table) - 1:
        header = table[r]
        values = table[r + 1]

        num_count = sum(is_numeric_like(c) for c in values)
        nonempty_values = sum(1 for c in values if c not in (None, "", " "))
        # A values row needs >=half non-empty cells numeric (and >=2) to count.
        if nonempty_values > 0 and num_count >= max(2, nonempty_values * 0.5):
            for col_idx, head_cell in enumerate(header):
                if not isinstance(head_cell, str):
                    continue
                head_cell = head_cell.strip()
                if not head_cell:
                    continue
                col_name = head_cell.split("\n", 1)[0].strip()
                val_cell = values[col_idx]
                # Keep the first occurrence of a column (ES/EN headers may repeat).
                if col_name and col_name not in result:
                    result[col_name] = (val_cell.strip()
                                        if isinstance(val_cell, str) else val_cell)
            r += 2  # skip the values row
        else:
            # Section title (NUTRIMENTOS / VITAMINAS ...) — skip one row.
            r += 1

    return result


def extract_raw_tables(pdf_path: str, lo: int, hi: int) -> List[List[List[Any]]]:
    """Run pdfplumber over pages [lo, hi); each page is cropped into three bands
    (one food table per band) and the first table of each band is collected."""
    import pdfplumber

    tables: List[List[List[Any]]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i in range(lo, hi):
            page = pdf.pages[i]
            h = page.height
            crops = [
                page.crop((0, 0, page.width, h * 410 / 1022)),
                page.crop((0, h * 410 / 1022, page.width, h * 675 / 1022)),
                page.crop((0, h * 675 / 1022, page.width, h)),
            ]
            for c in crops:
                t = c.extract_tables()
                if t:
                    tables.append(t[0])
    return tables


def reconstruct_rows(tables: List[List[List[Any]]]) -> List[List[Dict[str, Any]]]:
    """Reconstruct + rename each raw table into a record. Matches the notebook's
    foods.pkl shape exactly: a list of single-element [record] lists."""
    import pandas as pd

    rows = []
    for table in tables:
        food = reconstruct_food_from_table(table)
        df = pd.DataFrame([food]).rename(columns=RENAME_MAP)
        rows.append(df.to_dict(orient="records"))   # -> [ {record} ]
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", default="TABLAS_ALIMENTOS.pdf")
    ap.add_argument("--pages", default="30-629", help="0-indexed half-open page range")
    ap.add_argument("--out", default="foods.pkl")
    ap.add_argument("--raw-out", default="tables.pkl", help="where to dump the raw tables")
    args = ap.parse_args()

    lo, hi = (int(x) for x in args.pages.split("-"))
    print(f"Extracting raw tables from {args.pdf} pages {lo}-{hi} ...")
    tables = extract_raw_tables(args.pdf, lo, hi)
    print(f"  {len(tables)} raw tables")
    if args.raw_out:
        with open(args.raw_out, "wb") as f:
            pickle.dump(tables, f)
        print(f"  wrote {args.raw_out}")

    rows = reconstruct_rows(tables)
    with open(args.out, "wb") as f:
        pickle.dump(rows, f)
    print(f"Wrote {args.out} ({len(rows)} food rows)")


if __name__ == "__main__":
    main()
