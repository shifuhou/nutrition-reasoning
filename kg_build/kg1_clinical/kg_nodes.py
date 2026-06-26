"""KG Nodes - Part 1: Cancer Groups, Treatments, Drugs"""

CANCER_GROUPS = [
    {"id": "CG_I", "type": "CancerGroup", "iccc_code": "I", "label": "Leukemias, myeloproliferative diseases, and myelodysplastic diseases", "label_es": "Leucemias y enfermedades mieloproliferativas"},
    {"id": "CG_II", "type": "CancerGroup", "iccc_code": "II", "label": "Lymphomas and reticuloendothelial neoplasms", "label_es": "Linfomas y neoplasias reticuloendoteliales"},
    {"id": "CG_III", "type": "CancerGroup", "iccc_code": "III", "label": "CNS and miscellaneous intracranial and intraspinal neoplasms", "label_es": "Tumores del SNC"},
    {"id": "CG_IV", "type": "CancerGroup", "iccc_code": "IV", "label": "Neuroblastoma and other peripheral nervous cell tumors", "label_es": "Neuroblastoma"},
    {"id": "CG_V", "type": "CancerGroup", "iccc_code": "V", "label": "Retinoblastoma", "label_es": "Retinoblastoma"},
    {"id": "CG_VI", "type": "CancerGroup", "iccc_code": "VI", "label": "Renal tumors", "label_es": "Tumores renales"},
    {"id": "CG_VII", "type": "CancerGroup", "iccc_code": "VII", "label": "Hepatic tumors", "label_es": "Tumores hepáticos"},
    {"id": "CG_VIII", "type": "CancerGroup", "iccc_code": "VIII", "label": "Malignant bone tumors", "label_es": "Tumores óseos malignos"},
    {"id": "CG_IX", "type": "CancerGroup", "iccc_code": "IX", "label": "Soft tissue and other extraosseous sarcomas", "label_es": "Sarcomas de tejidos blandos"},
    {"id": "CG_X", "type": "CancerGroup", "iccc_code": "X", "label": "Germ cell tumors, trophoblastic tumors, and neoplasms of gonads", "label_es": "Tumores de células germinales"},
    {"id": "CG_XI", "type": "CancerGroup", "iccc_code": "XI", "label": "Other malignant epithelial neoplasms and malignant melanomas", "label_es": "Otras neoplasias epiteliales malignas y melanomas"},
    {"id": "CG_XII", "type": "CancerGroup", "iccc_code": "XII", "label": "Other and unspecified malignant neoplasms", "label_es": "Otras neoplasias malignas"},
]

CANCER_SUBGROUPS = [
    # Group I subgroups
    {"id": "CS_Ia", "type": "CancerSubgroup", "iccc_code": "Ia", "parent_group": "CG_I", "label": "Lymphoid leukemias", "label_es": "Leucemia linfoblástica aguda (LLA)"},
    {"id": "CS_Ib", "type": "CancerSubgroup", "iccc_code": "Ib", "parent_group": "CG_I", "label": "Acute myeloid leukemias", "label_es": "Leucemia mieloide aguda (LMA)"},
    {"id": "CS_Ic", "type": "CancerSubgroup", "iccc_code": "Ic", "parent_group": "CG_I", "label": "Chronic myeloproliferative diseases", "label_es": "Enfermedades mieloproliferativas crónicas"},
    {"id": "CS_Id", "type": "CancerSubgroup", "iccc_code": "Id", "parent_group": "CG_I", "label": "Myelodysplastic syndrome and other myeloproliferative diseases", "label_es": "Síndrome mielodisplásico"},
    {"id": "CS_Ie", "type": "CancerSubgroup", "iccc_code": "Ie", "parent_group": "CG_I", "label": "Unspecified and other specified leukemias", "label_es": "Leucemias no especificadas"},
    # Group II subgroups
    {"id": "CS_IIa", "type": "CancerSubgroup", "iccc_code": "IIa", "parent_group": "CG_II", "label": "Hodgkin lymphomas", "label_es": "Linfoma de Hodgkin"},
    {"id": "CS_IIb", "type": "CancerSubgroup", "iccc_code": "IIb", "parent_group": "CG_II", "label": "Non-Hodgkin lymphomas (except Burkitt)", "label_es": "Linfoma no Hodgkin"},
    {"id": "CS_IIc", "type": "CancerSubgroup", "iccc_code": "IIc", "parent_group": "CG_II", "label": "Burkitt lymphoma", "label_es": "Linfoma de Burkitt"},
    {"id": "CS_IId", "type": "CancerSubgroup", "iccc_code": "IId", "parent_group": "CG_II", "label": "Miscellaneous lymphoreticular neoplasms", "label_es": "Neoplasias linforeticulares misceláneas"},
    {"id": "CS_IIe", "type": "CancerSubgroup", "iccc_code": "IIe", "parent_group": "CG_II", "label": "Unspecified lymphomas", "label_es": "Linfomas no especificados"},
    # Group III subgroups
    {"id": "CS_IIIa", "type": "CancerSubgroup", "iccc_code": "IIIa", "parent_group": "CG_III", "label": "Ependymomas and choroid plexus tumor", "label_es": "Ependimomas"},
    {"id": "CS_IIIb", "type": "CancerSubgroup", "iccc_code": "IIIb", "parent_group": "CG_III", "label": "Astrocytomas", "label_es": "Astrocitomas"},
    {"id": "CS_IIIc", "type": "CancerSubgroup", "iccc_code": "IIIc", "parent_group": "CG_III", "label": "Intracranial and intraspinal embryonal tumors", "label_es": "Tumores embrionarios intracraneales"},
    {"id": "CS_IIId", "type": "CancerSubgroup", "iccc_code": "IIId", "parent_group": "CG_III", "label": "Other gliomas", "label_es": "Otros gliomas"},
    {"id": "CS_IIIe", "type": "CancerSubgroup", "iccc_code": "IIIe", "parent_group": "CG_III", "label": "Other specified intracranial and intraspinal neoplasms", "label_es": "Otras neoplasias intracraneales especificadas"},
    {"id": "CS_IIIf", "type": "CancerSubgroup", "iccc_code": "IIIf", "parent_group": "CG_III", "label": "Unspecified intracranial and intraspinal neoplasms", "label_es": "Neoplasias intracraneales no especificadas"},
    # Group IV
    {"id": "CS_IVa", "type": "CancerSubgroup", "iccc_code": "IVa", "parent_group": "CG_IV", "label": "Neuroblastoma and ganglioneuroblastoma", "label_es": "Neuroblastoma y ganglioneuroblastoma"},
    {"id": "CS_IVb", "type": "CancerSubgroup", "iccc_code": "IVb", "parent_group": "CG_IV", "label": "Other peripheral nervous cell tumors", "label_es": "Otros tumores de células nerviosas periféricas"},
    # Group V (no subgroups)
    # Group VI
    {"id": "CS_VIa", "type": "CancerSubgroup", "iccc_code": "VIa", "parent_group": "CG_VI", "label": "Nephroblastoma and other nonepithelial renal tumors", "label_es": "Nefroblastoma (tumor de Wilms)"},
    {"id": "CS_VIb", "type": "CancerSubgroup", "iccc_code": "VIb", "parent_group": "CG_VI", "label": "Renal carcinomas", "label_es": "Carcinomas renales"},
    {"id": "CS_VIc", "type": "CancerSubgroup", "iccc_code": "VIc", "parent_group": "CG_VI", "label": "Unspecified malignant renal tumors", "label_es": "Tumores renales malignos no especificados"},
    # Group VII
    {"id": "CS_VIIa", "type": "CancerSubgroup", "iccc_code": "VIIa", "parent_group": "CG_VII", "label": "Hepatoblastoma", "label_es": "Hepatoblastoma"},
    {"id": "CS_VIIb", "type": "CancerSubgroup", "iccc_code": "VIIb", "parent_group": "CG_VII", "label": "Hepatic carcinomas", "label_es": "Carcinomas hepáticos"},
    {"id": "CS_VIIc", "type": "CancerSubgroup", "iccc_code": "VIIc", "parent_group": "CG_VII", "label": "Unspecified malignant hepatic tumors", "label_es": "Tumores hepáticos malignos no especificados"},
    # Group VIII
    {"id": "CS_VIIIa", "type": "CancerSubgroup", "iccc_code": "VIIIa", "parent_group": "CG_VIII", "label": "Osteosarcomas", "label_es": "Osteosarcomas"},
    {"id": "CS_VIIIb", "type": "CancerSubgroup", "iccc_code": "VIIIb", "parent_group": "CG_VIII", "label": "Chondrosarcomas", "label_es": "Condrosarcomas"},
    {"id": "CS_VIIIc", "type": "CancerSubgroup", "iccc_code": "VIIIc", "parent_group": "CG_VIII", "label": "Ewing tumor and related sarcomas of bone", "label_es": "Tumor de Ewing"},
    {"id": "CS_VIIId", "type": "CancerSubgroup", "iccc_code": "VIIId", "parent_group": "CG_VIII", "label": "Other specified malignant bone tumors", "label_es": "Otros tumores óseos malignos especificados"},
    {"id": "CS_VIIIe", "type": "CancerSubgroup", "iccc_code": "VIIIe", "parent_group": "CG_VIII", "label": "Unspecified malignant bone tumors", "label_es": "Tumores óseos malignos no especificados"},
    # Group IX
    {"id": "CS_IXa", "type": "CancerSubgroup", "iccc_code": "IXa", "parent_group": "CG_IX", "label": "Rhabdomyosarcomas", "label_es": "Rabdomiosarcomas"},
    {"id": "CS_IXb", "type": "CancerSubgroup", "iccc_code": "IXb", "parent_group": "CG_IX", "label": "Fibrosarcomas, peripheral nerve sheath tumors, and other fibrous neoplasms", "label_es": "Fibrosarcomas y tumores de vainas nerviosas"},
    {"id": "CS_IXc", "type": "CancerSubgroup", "iccc_code": "IXc", "parent_group": "CG_IX", "label": "Kaposi sarcoma", "label_es": "Sarcoma de Kaposi"},
    {"id": "CS_IXd", "type": "CancerSubgroup", "iccc_code": "IXd", "parent_group": "CG_IX", "label": "Other specified soft tissue sarcomas", "label_es": "Otros sarcomas de tejidos blandos especificados"},
    {"id": "CS_IXe", "type": "CancerSubgroup", "iccc_code": "IXe", "parent_group": "CG_IX", "label": "Unspecified soft tissue sarcomas", "label_es": "Sarcomas de tejidos blandos no especificados"},
    # Group X
    {"id": "CS_Xa", "type": "CancerSubgroup", "iccc_code": "Xa", "parent_group": "CG_X", "label": "Intracranial and intraspinal germ cell tumors", "label_es": "Tumores germinales intracraneales"},
    {"id": "CS_Xb", "type": "CancerSubgroup", "iccc_code": "Xb", "parent_group": "CG_X", "label": "Malignant extracranial and extragonadal germ cell tumors", "label_es": "Tumores germinales extracraneales y extragonadales"},
    {"id": "CS_Xc", "type": "CancerSubgroup", "iccc_code": "Xc", "parent_group": "CG_X", "label": "Malignant gonadal germ cell tumors", "label_es": "Tumores germinales gonadales"},
    {"id": "CS_Xd", "type": "CancerSubgroup", "iccc_code": "Xd", "parent_group": "CG_X", "label": "Gonadal carcinomas", "label_es": "Carcinomas gonadales"},
    {"id": "CS_Xe", "type": "CancerSubgroup", "iccc_code": "Xe", "parent_group": "CG_X", "label": "Other and unspecified malignant gonadal tumors", "label_es": "Otros tumores gonadales malignos"},
    # Group XI
    {"id": "CS_XIa", "type": "CancerSubgroup", "iccc_code": "XIa", "parent_group": "CG_XI", "label": "Adrenocortical carcinomas", "label_es": "Carcinomas adrenocorticales"},
    {"id": "CS_XIb", "type": "CancerSubgroup", "iccc_code": "XIb", "parent_group": "CG_XI", "label": "Thyroid carcinomas", "label_es": "Carcinomas de tiroides"},
    {"id": "CS_XIc", "type": "CancerSubgroup", "iccc_code": "XIc", "parent_group": "CG_XI", "label": "Nasopharyngeal carcinomas", "label_es": "Carcinomas nasofaríngeos"},
    {"id": "CS_XId", "type": "CancerSubgroup", "iccc_code": "XId", "parent_group": "CG_XI", "label": "Malignant melanomas", "label_es": "Melanomas malignos"},
    {"id": "CS_XIe", "type": "CancerSubgroup", "iccc_code": "XIe", "parent_group": "CG_XI", "label": "Skin carcinomas", "label_es": "Carcinomas de piel"},
    {"id": "CS_XIf", "type": "CancerSubgroup", "iccc_code": "XIf", "parent_group": "CG_XI", "label": "Other and unspecified carcinomas", "label_es": "Otros carcinomas no especificados"},
    # Group XII
    {"id": "CS_XIIa", "type": "CancerSubgroup", "iccc_code": "XIIa", "parent_group": "CG_XII", "label": "Other specified malignant tumors", "label_es": "Otros tumores malignos especificados"},
    {"id": "CS_XIIb", "type": "CancerSubgroup", "iccc_code": "XIIb", "parent_group": "CG_XII", "label": "Other unspecified malignant tumors", "label_es": "Otros tumores malignos no especificados"},
]

TREATMENTS = [
    {"id": "Chemotherapy", "type": "Treatment", "label": "Chemotherapy", "label_es": "Quimioterapia"},
    {"id": "Radiotherapy", "type": "Treatment", "label": "Radiotherapy", "label_es": "Radioterapia"},
    {"id": "Surgery", "type": "Treatment", "label": "Surgery", "label_es": "Cirugía"},
    {"id": "HSCT", "type": "Treatment", "label": "Hematopoietic Stem Cell Transplant", "label_es": "Trasplante de células madre hematopoyéticas"},
    {"id": "Immunotherapy", "type": "Treatment", "label": "Immunotherapy", "label_es": "Inmunoterapia"},
    {"id": "Corticosteroids", "type": "Treatment", "label": "Corticosteroid Therapy", "label_es": "Terapia con corticosteroides"},
]

# Drug nodes from PAHO Nutrition Guide Table 26 + common pediatric oncology drugs
DRUGS = [
    {"id": "Busulfan", "type": "Drug", "label": "Busulfan", "side_effects_text": "Nausea, vomiting, loss of appetite, constipation, mucositis, dry mouth", "food_interaction_text": "Consume two hours before or after eating"},
    {"id": "Carboplatin", "type": "Drug", "label": "Carboplatin", "side_effects_text": "Nausea, vomiting, diarrhea, loss of appetite", "food_interaction_text": "No specific foods excluded"},
    {"id": "Cisplatin", "type": "Drug", "label": "Cisplatin", "side_effects_text": "Severe nausea, vomiting, nephrotoxicity, electrolyte imbalance", "food_interaction_text": "Ensure adequate hydration; avoid high-sodium foods"},
    {"id": "Cyclophosphamide", "type": "Drug", "label": "Cyclophosphamide", "side_effects_text": "Nausea, vomiting, loss of appetite, mucositis", "food_interaction_text": "Take with food to reduce GI upset; increase fluid intake"},
    {"id": "Cytarabine", "type": "Drug", "label": "Cytarabine", "side_effects_text": "Nausea, vomiting, diarrhea, mucositis, loss of appetite", "food_interaction_text": "No specific food restrictions"},
    {"id": "Doxorubicin", "type": "Drug", "label": "Doxorubicin", "side_effects_text": "Nausea, vomiting, mucositis, loss of appetite", "food_interaction_text": "No specific food restrictions"},
    {"id": "Etoposide", "type": "Drug", "label": "Etoposide", "side_effects_text": "Nausea, vomiting, loss of appetite, mucositis, diarrhea", "food_interaction_text": "May be taken with food"},
    {"id": "Ifosfamide", "type": "Drug", "label": "Ifosfamide", "side_effects_text": "Nausea, vomiting, nephrotoxicity", "food_interaction_text": "Increase fluid intake"},
    {"id": "Methotrexate", "type": "Drug", "label": "Methotrexate", "side_effects_text": "Mucositis, nausea, vomiting, diarrhea, hepatotoxicity", "food_interaction_text": "Avoid folic acid-rich foods during treatment; avoid alcohol"},
    {"id": "Vincristine", "type": "Drug", "label": "Vincristine", "side_effects_text": "Constipation, neuropathy, jaw pain, loss of appetite", "food_interaction_text": "High-fiber diet may help with constipation"},
    {"id": "Dexamethasone", "type": "Drug", "label": "Dexamethasone", "side_effects_text": "Increased appetite, weight gain, hyperglycemia, muscle atrophy, insulin resistance", "food_interaction_text": "Monitor sugar intake; take with food"},
    {"id": "Prednisone", "type": "Drug", "label": "Prednisone", "side_effects_text": "Increased appetite, weight gain, hyperglycemia, fluid retention", "food_interaction_text": "Low-sodium diet recommended; monitor sugar intake"},
    {"id": "Asparaginase", "type": "Drug", "label": "Asparaginase", "side_effects_text": "Nausea, vomiting, pancreatitis, hyperglycemia, coagulation disorders", "food_interaction_text": "Low-fat diet if pancreatitis develops"},
    {"id": "Mercaptopurine", "type": "Drug", "label": "6-Mercaptopurine", "side_effects_text": "Nausea, vomiting, mucositis, hepatotoxicity", "food_interaction_text": "Take on empty stomach; avoid dairy products within 2 hours"},
    {"id": "Irinotecan", "type": "Drug", "label": "Irinotecan", "side_effects_text": "Severe diarrhea, nausea, vomiting, loss of appetite", "food_interaction_text": "Avoid grapefruit; ensure hydration"},
]
