"""KG Nodes - Part 2: Symptoms, NutrientGoals, Constraints, Foods, Supplements, Risk, Assessment"""

SYMPTOMS = [
    {"id": "Nausea", "type": "Symptom", "label": "Nausea", "label_es": "Náuseas"},
    {"id": "Vomiting", "type": "Symptom", "label": "Vomiting", "label_es": "Vómitos"},
    {"id": "Anorexia", "type": "Symptom", "label": "Loss of Appetite", "label_es": "Pérdida de Apetito"},
    {"id": "Anemia", "type": "Symptom", "label": "Anemia", "label_es": "Anemia"},
    {"id": "Neutropenia", "type": "Symptom", "label": "Neutropenia", "label_es": "Neutropenia (Defensas bajas)"},
    {"id": "Mucositis", "type": "Symptom", "label": "Mucositis", "label_es": "Mucositis (Dolor en boca)"},
    {"id": "Constipation", "type": "Symptom", "label": "Constipation", "label_es": "Estreñimiento"},
    {"id": "Diarrhea", "type": "Symptom", "label": "Diarrhea", "label_es": "Diarrea"},
    {"id": "Dysphagia", "type": "Symptom", "label": "Dysphagia", "label_es": "Disfagia (Dificultad al tragar)"},
    {"id": "DryMouth", "type": "Symptom", "label": "Dry Mouth (Xerostomia)", "label_es": "Boca Seca (Xerostomía)"},
    {"id": "WeightLoss", "type": "Symptom", "label": "Unintentional Weight Loss", "label_es": "Pérdida de Peso Involuntaria"},
    {"id": "Hyperglycemia", "type": "Symptom", "label": "Hyperglycemia", "label_es": "Hiperglucemia"},
    {"id": "Pancreatitis", "type": "Symptom", "label": "Pancreatitis", "label_es": "Pancreatitis"},
    {"id": "Fatigue", "type": "Symptom", "label": "Fatigue", "label_es": "Fatiga"},
    {"id": "FluidRetention", "type": "Symptom", "label": "Fluid Retention / Edema", "label_es": "Retención de Líquidos / Edema"},
    {"id": "InsulinResistance", "type": "Symptom", "label": "Insulin Resistance", "label_es": "Resistencia a la Insulina"},
    {"id": "Hepatotoxicity", "type": "Symptom", "label": "Hepatotoxicity", "label_es": "Hepatotoxicidad"},
    {"id": "MuscleWasting", "type": "Symptom", "label": "Muscle Wasting / Sarcopenia", "label_es": "Desgaste Muscular / Sarcopenia"},
    {"id": "Pain", "type": "Symptom", "label": "Pain", "label_es": "Dolor"},
    {"id": "Fever", "type": "Symptom", "label": "Fever / Infection", "label_es": "Fiebre / Infección"},
]

NUTRIENT_GOALS = [
    {"id": "HighProtein", "type": "NutrientGoal", "label": "High Protein", "label_es": "Alto en Proteína", "target_range": ">1 g/kg/day"},
    {"id": "HighCalorie", "type": "NutrientGoal", "label": "High Calorie Density", "label_es": "Alta Densidad Calórica"},
    {"id": "HighIron", "type": "NutrientGoal", "label": "High Iron", "label_es": "Alto en Hierro"},
    {"id": "Hydration", "type": "NutrientGoal", "label": "Hydration", "label_es": "Hidratación"},
    {"id": "Electrolytes", "type": "NutrientGoal", "label": "Electrolyte Balance", "label_es": "Electrolitos"},
    {"id": "HighFiber", "type": "NutrientGoal", "label": "High Fiber", "label_es": "Alta Fibra"},
    {"id": "LowGlycemic", "type": "NutrientGoal", "label": "Low Glycemic Load", "label_es": "Bajo Índice Glucémico"},
    {"id": "HighLipid", "type": "NutrientGoal", "label": "High Lipid / Energy from Fats", "label_es": "Alta en Lípidos"},
    {"id": "Omega3", "type": "NutrientGoal", "label": "Omega-3 Fatty Acids", "label_es": "Ácidos Grasos Omega-3"},
    {"id": "VitaminD", "type": "NutrientGoal", "label": "Vitamin D", "label_es": "Vitamina D"},
    {"id": "Calcium", "type": "NutrientGoal", "label": "Calcium", "label_es": "Calcio"},
    {"id": "VitaminC", "type": "NutrientGoal", "label": "Vitamin C", "label_es": "Vitamina C"},
    {"id": "FolicAcid", "type": "NutrientGoal", "label": "Folic Acid", "label_es": "Ácido Fólico"},
    {"id": "Zinc", "type": "NutrientGoal", "label": "Zinc", "label_es": "Zinc"},
    {"id": "LowFat", "type": "NutrientGoal", "label": "Low Fat", "label_es": "Bajo en Grasas"},
    {"id": "LowSodium", "type": "NutrientGoal", "label": "Low Sodium", "label_es": "Bajo en Sodio"},
]

CONSTRAINTS = [
    {"id": "Bland", "type": "Constraint", "label": "Bland / Mild Flavor", "label_es": "Sabor Suave"},
    {"id": "ColdOrRoomTemp", "type": "Constraint", "label": "Cold or Room Temperature", "label_es": "Frío o Temperatura Ambiente"},
    {"id": "SoftTexture", "type": "Constraint", "label": "Soft Texture / Puree", "label_es": "Textura Suave/Puré"},
    {"id": "LowFiber", "type": "Constraint", "label": "Low Fiber", "label_es": "Baja Fibra"},
    {"id": "CookedOnly", "type": "Constraint", "label": "Cooked Only (Well Cooked)", "label_es": "Solo Cocido (Bien cocido)"},
    {"id": "Pasteurized", "type": "Constraint", "label": "Pasteurized Only", "label_es": "Pasteurizado"},
    {"id": "Odorless", "type": "Constraint", "label": "No Strong Odors", "label_es": "Sin Olores Fuertes"},
    {"id": "SmallPortions", "type": "Constraint", "label": "Small Frequent Portions", "label_es": "Porciones Pequeñas y Frecuentes"},
    {"id": "LowBacterial", "type": "Constraint", "label": "Low Bacterial Load Diet", "label_es": "Dieta con Baja Carga Bacteriana"},
    {"id": "HighEnergyDensity", "type": "Constraint", "label": "High Energy Density Foods", "label_es": "Alimentos de Alta Densidad Energética"},
    {"id": "LiquidDiet", "type": "Constraint", "label": "Liquid or Semi-liquid Diet", "label_es": "Dieta Líquida o Semilíquida"},
    {"id": "NonAcidic", "type": "Constraint", "label": "Non-Acidic Foods", "label_es": "Alimentos No Ácidos"},
    {"id": "SafeWater", "type": "Constraint", "label": "Bottled/Boiled Water Only", "label_es": "Solo Agua Embotellada/Hervida"},
    {"id": "NoRawFoods", "type": "Constraint", "label": "No Raw Foods", "label_es": "Sin Alimentos Crudos"},
    {"id": "LowLactose", "type": "Constraint", "label": "Low Lactose", "label_es": "Bajo en Lactosa"},
]

FOOD_CATEGORIES = [
    # Proteins
    {"id": "pollo", "type": "FoodCategory", "label": "Poultry (Chicken/Turkey)", "label_es": "Pollo/Pavo", "food_group": "Protein"},
    {"id": "carne magra", "type": "FoodCategory", "label": "Lean Meat", "label_es": "Carne Magra", "food_group": "Protein"},
    {"id": "huevo", "type": "FoodCategory", "label": "Eggs (Well Cooked)", "label_es": "Huevos (Bien cocidos)", "food_group": "Protein"},
    {"id": "pescado", "type": "FoodCategory", "label": "White Fish", "label_es": "Pescado Blanco", "food_group": "Protein"},
    {"id": "lentejas", "type": "FoodCategory", "label": "Lentils", "label_es": "Lentejas", "food_group": "Legume"},
    {"id": "frijol", "type": "FoodCategory", "label": "Beans", "label_es": "Frijoles", "food_group": "Legume"},
    {"id": "tofu", "type": "FoodCategory", "label": "Tofu / Soy Protein", "label_es": "Tofu / Proteína de Soya", "food_group": "Protein"},
    # Vegetables
    {"id": "espinaca", "type": "FoodCategory", "label": "Spinach (Cooked)", "label_es": "Espinacas (Cocidas)", "food_group": "Vegetable"},
    {"id": "zanahoria", "type": "FoodCategory", "label": "Carrots (Cooked)", "label_es": "Zanahorias (Cocidas)", "food_group": "Vegetable"},
    {"id": "papa", "type": "FoodCategory", "label": "Potato", "label_es": "Papa", "food_group": "Starch"},
    {"id": "calabaza", "type": "FoodCategory", "label": "Squash / Pumpkin", "label_es": "Calabaza", "food_group": "Vegetable"},
    {"id": "chayote", "type": "FoodCategory", "label": "Chayote", "label_es": "Chayote", "food_group": "Vegetable"},
    # Grains
    {"id": "arroz", "type": "FoodCategory", "label": "Rice", "label_es": "Arroz", "food_group": "Grain"},
    {"id": "avena", "type": "FoodCategory", "label": "Oatmeal", "label_es": "Avena", "food_group": "Grain"},
    {"id": "pan tostado", "type": "FoodCategory", "label": "Toast", "label_es": "Pan Tostado", "food_group": "Grain"},
    {"id": "pasta", "type": "FoodCategory", "label": "Pasta", "label_es": "Pasta", "food_group": "Grain"},
    {"id": "tortilla", "type": "FoodCategory", "label": "Tortilla (Cooked)", "label_es": "Tortilla", "food_group": "Grain"},
    # Fruits
    {"id": "plátano", "type": "FoodCategory", "label": "Banana", "label_es": "Plátano", "food_group": "Fruit"},
    {"id": "manzana", "type": "FoodCategory", "label": "Apple (Cooked/Puree)", "label_es": "Manzana (Cocida/Puré)", "food_group": "Fruit"},
    {"id": "papaya", "type": "FoodCategory", "label": "Papaya", "label_es": "Papaya", "food_group": "Fruit"},
    {"id": "pera", "type": "FoodCategory", "label": "Pear", "label_es": "Pera", "food_group": "Fruit"},
    # Dairy
    {"id": "yogurt", "type": "FoodCategory", "label": "Yogurt (Pasteurized)", "label_es": "Yogurt (Pasteurizado)", "food_group": "Dairy"},
    {"id": "queso pasteurizado", "type": "FoodCategory", "label": "Pasteurized Cheese", "label_es": "Queso Pasteurizado", "food_group": "Dairy"},
    {"id": "leche", "type": "FoodCategory", "label": "Milk (Pasteurized, Whole)", "label_es": "Leche (Pasteurizada, Entera)", "food_group": "Dairy"},
    # Fats/Oils
    {"id": "aceite vegetal", "type": "FoodCategory", "label": "Vegetable Oil", "label_es": "Aceite Vegetal", "food_group": "Fat"},
    {"id": "aguacate", "type": "FoodCategory", "label": "Avocado", "label_es": "Aguacate", "food_group": "Fat"},
    # Liquids/Soups
    {"id": "caldo", "type": "FoodCategory", "label": "Broth/Soup", "label_es": "Caldo", "food_group": "Liquid"},
    {"id": "gelatina", "type": "FoodCategory", "label": "Gelatin", "label_es": "Gelatina", "food_group": "Liquid"},
    {"id": "agua de fruta", "type": "FoodCategory", "label": "Fruit Water (Cooked)", "label_es": "Agua de Fruta (Cocida)", "food_group": "Liquid"},
    # Snacks
    {"id": "galletas", "type": "FoodCategory", "label": "Saltine Crackers", "label_es": "Galletas Saladas", "food_group": "Snack"},
    # Herbs/condiments
    {"id": "jengibre", "type": "FoodCategory", "label": "Ginger", "label_es": "Jengibre", "food_group": "Herb"},
    # AVOID categories
    {"id": "picante", "type": "FoodCategory", "label": "Spicy Food (Chile)", "label_es": "Picante (Chile)", "food_group": "Avoid", "safety_notes": "Irritates mucosa"},
    {"id": "grasoso", "type": "FoodCategory", "label": "Greasy/Fried Food", "label_es": "Grasoso/Frito", "food_group": "Avoid", "safety_notes": "Worsens nausea"},
    {"id": "carne cruda", "type": "FoodCategory", "label": "Raw Meat", "label_es": "Carne Cruda", "food_group": "Avoid", "safety_notes": "Infection risk"},
    {"id": "pescado crudo", "type": "FoodCategory", "label": "Raw Fish (Sushi)", "label_es": "Pescado Crudo (Sushi)", "food_group": "Avoid", "safety_notes": "Infection risk"},
    {"id": "huevo crudo", "type": "FoodCategory", "label": "Raw Egg", "label_es": "Huevo Crudo", "food_group": "Avoid", "safety_notes": "Salmonella risk"},
    {"id": "lácteos no pasteurizados", "type": "FoodCategory", "label": "Unpasteurized Dairy", "label_es": "Lácteos No Pasteurizados", "food_group": "Avoid", "safety_notes": "Infection risk"},
    {"id": "cítricos", "type": "FoodCategory", "label": "Citrus (Acidic)", "label_es": "Cítricos (Ácidos)", "food_group": "Avoid_conditional", "safety_notes": "Worsens mucositis"},
    {"id": "olores fuertes", "type": "FoodCategory", "label": "Strong Odors (Garlic/Onion)", "label_es": "Olores Fuertes (Ajo/Cebolla)", "food_group": "Avoid_conditional"},
    {"id": "toronja", "type": "FoodCategory", "label": "Grapefruit", "label_es": "Toronja", "food_group": "Avoid", "safety_notes": "Interacts with many chemo drugs"},
    {"id": "comida callejera", "type": "FoodCategory", "label": "Street Food", "label_es": "Comida Callejera", "food_group": "Avoid", "safety_notes": "Contamination risk"},
    {"id": "embutidos", "type": "FoodCategory", "label": "Deli Meats (unless reheated)", "label_es": "Embutidos (salvo recalentados)", "food_group": "Avoid_conditional"},
    {"id": "remedios caseros", "type": "FoodCategory", "label": "Herbal Remedies / Teas", "label_es": "Remedios Caseros / Infusiones", "food_group": "Avoid", "safety_notes": "May interact with treatment or carry fungal risks"},
]

SUPPLEMENTS = [
    {"id": "Supp_Polymeric", "type": "Supplement", "label": "Polymeric Formula", "label_es": "Fórmula Polimérica", "description": "Milk-based, intact macronutrients, 1-2 kcal/ml", "indications": "First choice for any patient without allergies to soy or cow's milk"},
    {"id": "Supp_Hydrolyzed", "type": "Supplement", "label": "Hydrolyzed Protein Formula", "label_es": "Fórmula de Proteína Hidrolizada", "description": "Free peptides and amino acids, medium-chain triglycerides", "indications": "IgE-modulated allergy to soy protein and cow's milk"},
    {"id": "Supp_PartialHydrolyzed", "type": "Supplement", "label": "Partially Hydrolyzed Formula", "label_es": "Fórmula Parcialmente Hidrolizada", "description": "100% partially hydrolyzed protein concentrate", "indications": "Malabsorption, intolerance, food allergy"},
    {"id": "Supp_SoyBased", "type": "Supplement", "label": "Soy-Based Formula", "label_es": "Fórmula a Base de Soya", "description": "Contains soy protein isolate", "indications": "Cow's milk protein allergy, vegetarianism"},
    {"id": "Supp_Multivitamin", "type": "Supplement", "label": "Multivitamins", "label_es": "Multivitamínicos", "description": "Water-soluble and fat-soluble vitamins, trace elements", "indications": "Low intake for extended period, severe undernutrition"},
    {"id": "Supp_Glutamine", "type": "Supplement", "label": "Glutamine", "label_es": "Glutamina", "description": "Essential amino acid, precursor of glutathione", "dosage": "2 g/m2 twice daily", "indications": "Used in mucositis patients, evidence still lacking for pediatric cancer"},
    {"id": "Supp_Omega3", "type": "Supplement", "label": "Omega-3 Fatty Acids", "label_es": "Ácidos Grasos Omega-3", "description": "Fish oil supplements rich in DHA and EPA", "dosage": "2-3 g per day", "indications": "May help stabilize weight in cancer patients with progressive weight loss"},
    {"id": "Supp_Prebiotics", "type": "Supplement", "label": "Prebiotics", "label_es": "Prebióticos", "description": "Plant fibers that stimulate healthy gut bacteria", "indications": "Safe to use"},
    {"id": "Supp_Probiotics", "type": "Supplement", "label": "Probiotics", "label_es": "Probióticos", "description": "Live micro-organisms beneficial to health", "indications": "Use with caution in neutropenia grade 2+, immunosuppressed, or critically ill"},
    {"id": "Supp_HighProtein", "type": "Supplement", "label": "High-Protein Formula", "label_es": "Fórmula Alta en Proteína", "description": "11-20g protein in 30-250ml volumes", "indications": "Protein supplementation"},
    {"id": "Supp_Modular", "type": "Supplement", "label": "Modular Supplement", "label_es": "Suplemento Modular", "description": "One or two macronutrients only", "indications": "Modifies macronutrient intake of foods or formulas"},
]

NUTRITIONAL_RISKS = [
    {"id": "Risk_SevereUndernutrition", "type": "NutritionalRisk", "label": "Severe Undernutrition", "label_es": "Desnutrición Severa", "z_score_range": "Below -3 SD"},
    {"id": "Risk_ModerateUndernutrition", "type": "NutritionalRisk", "label": "Moderate Undernutrition", "label_es": "Desnutrición Moderada", "z_score_range": "Below -2 SD"},
    {"id": "Risk_LowWeight", "type": "NutritionalRisk", "label": "Low Weight / Risk", "label_es": "Bajo Peso / Riesgo", "z_score_range": "Below -1 SD"},
    {"id": "Risk_Normal", "type": "NutritionalRisk", "label": "Normal / Adequate", "label_es": "Normal / Adecuado", "z_score_range": "-1 to +1 SD"},
    {"id": "Risk_Overweight", "type": "NutritionalRisk", "label": "Overweight", "label_es": "Sobrepeso", "z_score_range": "Above +2 SD"},
    {"id": "Risk_Obesity", "type": "NutritionalRisk", "label": "Obesity", "label_es": "Obesidad", "z_score_range": "Above +3 SD"},
]

ASSESSMENT_PARAMS = [
    {"id": "Assess_BMI_A", "type": "AssessmentParam", "label": "BMI-for-Age", "label_es": "IMC/Edad"},
    {"id": "Assess_W_H", "type": "AssessmentParam", "label": "Weight-for-Height", "label_es": "Peso/Talla"},
    {"id": "Assess_H_A", "type": "AssessmentParam", "label": "Height-for-Age", "label_es": "Talla/Edad"},
    {"id": "Assess_MUAC", "type": "AssessmentParam", "label": "Mid Upper Arm Circumference", "label_es": "Circunferencia Media del Brazo"},
    {"id": "Assess_Albumin", "type": "AssessmentParam", "label": "Serum Albumin", "label_es": "Albúmina Sérica", "normal_range": "3.5-5.0 g/dL"},
    {"id": "Assess_Glucose", "type": "AssessmentParam", "label": "Blood Glucose", "label_es": "Glucosa en Sangre", "normal_range": "70-100 mg/dL (>2yr)"},
    {"id": "Assess_WeightChange", "type": "AssessmentParam", "label": "% Weight Change", "label_es": "% Cambio de Peso"},
    {"id": "Assess_IdealWeight", "type": "AssessmentParam", "label": "Ideal Body Weight %", "label_es": "% Peso Ideal"},
]

FEEDING_ROUTES = [
    {"id": "Route_Oral", "type": "FeedingRoute", "label": "Oral Nutrition", "label_es": "Nutrición Oral", "description": "Regular diet with modifications as needed"},
    {"id": "Route_OralSupp", "type": "FeedingRoute", "label": "Oral + Supplements", "label_es": "Oral + Suplementos", "description": "Diet with oral nutritional supplements"},
    {"id": "Route_Enteral", "type": "FeedingRoute", "label": "Enteral Nutrition", "label_es": "Nutrición Enteral", "description": "Tube feeding when oral intake insufficient"},
    {"id": "Route_Parenteral", "type": "FeedingRoute", "label": "Parenteral Nutrition", "label_es": "Nutrición Parenteral", "description": "IV nutrition when enteral not feasible"},
]
