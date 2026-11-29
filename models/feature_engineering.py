"""
DoseWeave - Feature Engineering & Preprocessing Pipeline
Defines non-circular feature schema, transformation pipelines (ColumnTransformer, StandardScaler, OneHotEncoder),
and real-time patient feature extraction.

Audit fix: Removed circular score-component features (age_risk_score, health_condition_risk_score,
dosage_risk_score, interaction_risk_score, food_interaction_risk_score, symptom_risk_score)
that previously leaked the synthetic label formula into model inputs.
"""

import os
import joblib
import numpy as np
import pandas as pd
from typing import Dict, Any, Tuple, List
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.model_selection import train_test_split
from utils.logging_config import logger

PREPROCESSOR_PATH = os.path.join(os.path.dirname(__file__), "saved", "preprocessor.pkl")

# Non-circular numerical features to standardize
NUMERICAL_FEATURES = [
    "age",
    "weight",
    "number_of_health_conditions",
    "number_of_known_allergies",
    "number_of_medicines",
    "medicine_class_count",
    "known_drug_drug_interaction_count",
    "interaction_severity_score",
    "drug_food_interaction_count",
    "symptom_count",
    "severe_symptom_count",
]

# Categorical features to one-hot encode
CATEGORICAL_FEATURES = [
    "gender",
    "age_group",
]

# Binary / flag features to pass through
BINARY_FEATURES = [
    "kidney_disease",
    "liver_disease",
    "heart_disease",
    "diabetes",
    "duplicate_active_ingredient_flag",
    "dosage_deviation_flag",
    "unknown_dosage_flag",
    "frequency_risk_flag",
    "multiple_medicines_taken_together",
    "drug_alcohol_interaction_flag",
    "supplement_interaction_flag",
    "food_consumed_with_medicine",
    "grapefruit_flag",
    "alcohol_flag",
    "milk_flag",
    "caffeine_flag",
    "herbal_supplement_flag",
    "vitamin_k_food_flag",
    "nausea",
    "vomiting",
    "dizziness",
    "drowsiness",
    "confusion",
    "abdominal_pain",
    "difficulty_breathing",
    "chest_pain",
    "loss_of_consciousness",
    "seizure",
]

ALL_FEATURE_COLUMNS = NUMERICAL_FEATURES + CATEGORICAL_FEATURES + BINARY_FEATURES


def create_preprocessor() -> ColumnTransformer:
    """Builds a scikit-learn ColumnTransformer for numerical, categorical, and binary inputs."""
    return ColumnTransformer(
        transformers=[
            ("num", StandardScaler(), NUMERICAL_FEATURES),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL_FEATURES),
            ("bin", "passthrough", BINARY_FEATURES),
        ],
        remainder="drop",
    )


def prepare_train_test_data(
    df: pd.DataFrame,
    test_size: float = 0.20,
    random_state: int = 42,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, ColumnTransformer]:
    """Prepares and transforms training and testing splits without circular score features."""
    X = df[ALL_FEATURE_COLUMNS].copy()
    y = df["risk_level"].values

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=random_state, stratify=y
    )

    preprocessor = create_preprocessor()
    X_train_transformed = preprocessor.fit_transform(X_train)
    X_test_transformed = preprocessor.transform(X_test)

    os.makedirs(os.path.dirname(PREPROCESSOR_PATH), exist_ok=True)
    joblib.dump(preprocessor, PREPROCESSOR_PATH)
    logger.info(f"Non-circular Preprocessor saved to {PREPROCESSOR_PATH}")

    return X_train_transformed, X_test_transformed, y_train, y_test, preprocessor


def get_feature_names(preprocessor: ColumnTransformer) -> List[str]:
    """Extracts human-readable transformed feature names."""
    try:
        return list(preprocessor.get_feature_names_out())
    except Exception:
        cat_encoder = preprocessor.named_transformers_["cat"]
        cat_names = list(cat_encoder.get_feature_names_out(CATEGORICAL_FEATURES))
        return NUMERICAL_FEATURES + cat_names + BINARY_FEATURES


def extract_features_from_patient(
    patient: Dict[str, Any],
    medications: List[Dict[str, Any]],
    foods: List[Dict[str, Any]],
    symptoms: List[Dict[str, Any]],
    interaction_data: Dict[str, Any],
) -> pd.DataFrame:
    """
    Constructs a 1-row non-circular feature DataFrame from actual patient data,
    active medications, foods consumed, current symptoms, and verified interaction results.
    """
    patient = patient or {}
    medications = medications or []
    foods = foods or []
    symptoms = symptoms or []
    interaction_data = interaction_data or {}

    raw_age = patient.get("age")
    age = int(raw_age) if raw_age is not None and str(raw_age).strip() != "" else 35
    raw_weight = patient.get("weight")
    weight = float(raw_weight) if raw_weight is not None and str(raw_weight).strip() != "" else 70.0
    gender = patient.get("gender", "Male") or "Male"
    if gender not in ["Male", "Female"]:
        gender = "Male"

    if age < 18:
        age_group = "Pediatric (<18)"
    elif age <= 45:
        age_group = "Young Adult (18-45)"
    elif age <= 65:
        age_group = "Middle-aged (46-65)"
    else:
        age_group = "Geriatric (65+)"

    cond_list = [str(c).lower() for c in (patient.get("conditions") or []) if c]
    kidney = 1 if (patient.get("kidney_condition") and str(patient.get("kidney_condition")).lower() not in ("none", "no", "unknown", "")) or any("kidney" in c or "renal" in c for c in cond_list) else 0
    liver = 1 if (patient.get("liver_condition") and str(patient.get("liver_condition")).lower() not in ("none", "no", "unknown", "")) or any("liver" in c or "hepatic" in c or "cirrhosis" in c for c in cond_list) else 0
    heart = 1 if any("heart" in c or "cardiac" in c or "cad" in c for c in cond_list) else 0
    diabetes = 1 if any("diabet" in c for c in cond_list) else 0
    num_conditions = len(cond_list)

    allergies = patient.get("allergies") or []
    num_allergies = len(allergies)

    num_meds = len(medications)
    med_classes = set(
        (m.get("generic_name") or m.get("medicine_name") or "").strip().lower()
        for m in medications if isinstance(m, dict) and (m.get("generic_name") or m.get("medicine_name"))
    )
    class_count = len(med_classes)

    duplicate_flag = 1 if len(interaction_data.get("duplicates", [])) > 0 else 0

    dosage_dev = 0
    unknown_dose = 0
    freq_risk = 0
    for m in medications:
        p_dose = (m.get("prescribed_dosage") or "").strip().lower()
        a_dose = (m.get("actual_dosage") or "").strip().lower()
        if not p_dose or not a_dose or "unknown" in a_dose or "not sure" in a_dose:
            unknown_dose = 1
        elif p_dose != a_dose:
            dosage_dev = 1
        freq = (m.get("frequency") or "").lower()
        if "as needed" in freq or "prn" in freq or "irregular" in freq:
            freq_risk = 1

    multiple_together = 1 if num_meds > 1 else 0

    known_dd_count = len(interaction_data.get("drug_drug", []))
    df_count = len(interaction_data.get("drug_food", []))
    severity_score = float(interaction_data.get("interaction_severity_score", 0.0))

    food_cats = [(f.get("category") or "").lower() for f in foods]
    food_names = [(f.get("food_name") or "").lower() for f in foods]
    alcohol_flag_patient = 1 if str(patient.get("alcohol_use", "")).lower() in ("regular", "heavy", "moderate", "yes", "occasional") else 0
    all_food_text = " ".join(food_cats + food_names)

    alcohol_flag = 1 if (alcohol_flag_patient or "alcohol" in all_food_text or "beer" in all_food_text or "wine" in all_food_text) else 0
    grapefruit_flag = 1 if "grapefruit" in all_food_text or "citrus" in all_food_text else 0
    milk_flag = 1 if "milk" in all_food_text or "dairy" in all_food_text or "calcium" in all_food_text else 0
    caffeine_flag = 1 if "coffee" in all_food_text or "tea" in all_food_text or "caffeine" in all_food_text else 0
    herbal_flag = 1 if "herbal" in all_food_text or "wort" in all_food_text or "ginkgo" in all_food_text or bool((patient.get("supplements") or "").strip()) else 0
    vitamin_k_flag = 1 if "spinach" in all_food_text or "kale" in all_food_text or "vitamin k" in all_food_text else 0
    food_consumed_with_med = 1 if any("with" in (f.get("relationship_to_med") or "").lower() for f in foods) else 0

    drug_alcohol_flag = 1 if alcohol_flag and num_meds > 0 else 0
    supp_flag = 1 if herbal_flag and num_meds > 0 else 0

    sym_dict = {(s.get("symptom_name") or "").lower(): s.get("severity", "Mild") for s in symptoms}
    nausea = 1 if "nausea" in sym_dict else 0
    vomiting = 1 if "vomiting" in sym_dict else 0
    dizziness = 1 if "dizziness" in sym_dict else 0
    drowsiness = 1 if "drowsiness" in sym_dict else 0
    confusion = 1 if "confusion" in sym_dict else 0
    abdominal_pain = 1 if "abdominal pain" in sym_dict or "stomach" in sym_dict else 0
    difficulty_breathing = 1 if "difficulty breathing" in sym_dict or "shortness of breath" in sym_dict else 0
    chest_pain = 1 if "chest pain" in sym_dict else 0
    loss_of_consciousness = 1 if "loss of consciousness" in sym_dict or "fainting" in sym_dict else 0
    seizure = 1 if "seizure" in sym_dict or "seizures" in sym_dict else 0

    symptom_count = len(symptoms)
    severe_symptom_count = sum(
        1 for s in symptoms
        if s.get("severity") == "Severe" or s.get("symptom_name") in [
            "Difficulty Breathing", "Chest Pain", "Loss of Consciousness", "Seizures"
        ]
    )

    row_data = {
        "age": age,
        "age_group": age_group,
        "weight": weight,
        "gender": gender,
        "kidney_disease": kidney,
        "liver_disease": liver,
        "heart_disease": heart,
        "diabetes": diabetes,
        "number_of_health_conditions": num_conditions,
        "number_of_known_allergies": num_allergies,
        "number_of_medicines": num_meds,
        "medicine_class_count": class_count,
        "duplicate_active_ingredient_flag": duplicate_flag,
        "dosage_deviation_flag": dosage_dev,
        "unknown_dosage_flag": unknown_dose,
        "frequency_risk_flag": freq_risk,
        "multiple_medicines_taken_together": multiple_together,
        "known_drug_drug_interaction_count": known_dd_count,
        "interaction_severity_score": severity_score,
        "drug_food_interaction_count": df_count,
        "drug_alcohol_interaction_flag": drug_alcohol_flag,
        "supplement_interaction_flag": supp_flag,
        "food_consumed_with_medicine": food_consumed_with_med,
        "grapefruit_flag": grapefruit_flag,
        "alcohol_flag": alcohol_flag,
        "milk_flag": milk_flag,
        "caffeine_flag": caffeine_flag,
        "herbal_supplement_flag": herbal_flag,
        "vitamin_k_food_flag": vitamin_k_flag,
        "symptom_count": symptom_count,
        "nausea": nausea,
        "vomiting": vomiting,
        "dizziness": dizziness,
        "drowsiness": drowsiness,
        "confusion": confusion,
        "abdominal_pain": abdominal_pain,
        "difficulty_breathing": difficulty_breathing,
        "chest_pain": chest_pain,
        "loss_of_consciousness": loss_of_consciousness,
        "seizure": seizure,
        "severe_symptom_count": severe_symptom_count,
    }

    return pd.DataFrame([row_data])
