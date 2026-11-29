"""
DoseWeave - Real-Time Clinical Risk Prediction Engine
Executes non-circular ML inference using calibrated model artifacts.
Never fabricates fallback scores, fixed probabilities, or artificial confidence overrides.
"""

import os
import json
import threading
import numpy as np
from typing import Dict, Any, List
from utils.constants import RISK_LEVEL_LOW, RISK_LEVEL_MODERATE, RISK_LEVEL_HIGH
from utils.logging_config import logger

SAVED_DIR = os.path.join(os.path.dirname(__file__), "saved")
MODEL_PATH = os.path.join(SAVED_DIR, "risk_model.pkl")
PREPROCESSOR_PATH = os.path.join(SAVED_DIR, "preprocessor.pkl")
METRICS_PATH = os.path.join(SAVED_DIR, "model_metrics.json")


class RiskPredictor:
    def __init__(self, lazy_load: bool = False):
        self.model = None
        self.preprocessor = None
        self.model_version = "unavailable"
        self.model_name = "unavailable"
        self._load_attempted = False
        self._load_lock = threading.Lock()
        if not lazy_load:
            self.load_artifacts()

    def _ensure_loaded(self) -> None:
        if self._load_attempted:
            return
        with self._load_lock:
            if not self._load_attempted:
                self.load_artifacts()

    def load_artifacts(self) -> bool:
        self._load_attempted = True
        if os.path.exists(MODEL_PATH) and os.path.exists(PREPROCESSOR_PATH):
            try:
                import joblib
                self.model = joblib.load(MODEL_PATH)
                self.preprocessor = joblib.load(PREPROCESSOR_PATH)
                if os.path.exists(METRICS_PATH):
                    with open(METRICS_PATH, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    self.model_version = meta.get("model_version", "2.0.0-noncircular")
                    self.model_name = meta.get("best_model", type(self.model).__name__)
                else:
                    self.model_version = "2.0.0-noncircular"
                    self.model_name = type(self.model).__name__
                logger.info("Successfully loaded Risk Model and Preprocessor artifacts.")
                return True
            except Exception as e:
                logger.error(f"Failed to load model artifacts: {e}")
                self.model = None
                self.preprocessor = None
                return False
        else:
            logger.warning(f"Model artifacts not found in {SAVED_DIR}.")
            return False

    def is_ready(self) -> bool:
        self._ensure_loaded()
        return self.model is not None and self.preprocessor is not None

    def predict_risk(
        self,
        patient: Dict[str, Any] = None,
        medications: List[Dict[str, Any]] = None,
        foods: List[Dict[str, Any]] = None,
        symptoms: List[Dict[str, Any]] = None,
        interaction_data: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """
        Executes non-circular ML inference.
        If model artifacts are unavailable or fail, returns explicit ml_available=False
        without fabricating scores or probabilities.
        """
        patient = patient or {}
        medications = [m for m in (medications or []) if m]
        foods = [f for f in (foods or []) if f]
        symptoms = [s for s in (symptoms or []) if s]
        interaction_data = interaction_data or {}

        from models.feature_engineering import extract_features_from_patient, get_feature_names
        from models.explainability import explainability_service

        features_df = extract_features_from_patient(
            patient, medications, foods, symptoms, interaction_data
        )
        raw_features = features_df.to_dict(orient="records")[0]

        if not self.is_ready():
            return {
                "ml_available": False,
                "error": "ML model artifacts are not loaded.",
                "model_version": self.model_version,
                "model_name": self.model_name,
                "risk_level": "UNAVAILABLE",
                "risk_score": None,
                "model_confidence": None,
                "probabilities": None,
                "top_contributing_factors": [],
                "raw_features": raw_features,
                "experimental_notice": "ML model is experimental (trained on synthetic benchmark data).",
            }

        try:
            X_trans = self.preprocessor.transform(features_df)
            feature_names = get_feature_names(self.preprocessor)

            pred_class = int(self.model.predict(X_trans)[0])
            probs_array = self.model.predict_proba(X_trans)[0]

            class_map = {0: RISK_LEVEL_LOW, 1: RISK_LEVEL_MODERATE, 2: RISK_LEVEL_HIGH}
            risk_level = class_map.get(pred_class, RISK_LEVEL_LOW)

            prob_dict = {
                RISK_LEVEL_LOW: round(float(probs_array[0]), 4),
                RISK_LEVEL_MODERATE: round(float(probs_array[1]), 4),
                RISK_LEVEL_HIGH: round(float(probs_array[2]), 4),
            }

            # Genuine model probability (no artificial override)
            model_confidence = round(float(np.max(probs_array)) * 100.0, 1)
            # Expected severity index derived strictly from model class probabilities
            expected_index = round(
                float((probs_array[0] * 15.0) + (probs_array[1] * 50.0) + (probs_array[2] * 85.0)), 1
            )

            top_factors = explainability_service.explain_patient_prediction(
                raw_features_df=features_df,
                transformed_features=X_trans,
                feature_names=feature_names,
                top_n=6,
            )

            return {
                "ml_available": True,
                "model_version": self.model_version,
                "model_name": self.model_name,
                "risk_level": risk_level,
                "risk_score": expected_index,
                "model_confidence": model_confidence,
                "probabilities": prob_dict,
                "top_contributing_factors": top_factors,
                "raw_features": raw_features,
                "experimental_notice": "Experimental ML output (trained on synthetic benchmark data, not real-world clinical outcomes).",
            }
        except Exception as e:
            logger.error(f"ML inference error: {e}")
            return {
                "ml_available": False,
                "error": f"Model inference failed: {str(e)}",
                "model_version": self.model_version,
                "model_name": self.model_name,
                "risk_level": "UNAVAILABLE",
                "risk_score": None,
                "model_confidence": None,
                "probabilities": None,
                "top_contributing_factors": [],
                "raw_features": raw_features,
                "experimental_notice": "ML model is experimental (trained on synthetic benchmark data).",
            }


# Singleton instance (lazy-loaded on first inference to keep page startup instantaneous)
risk_predictor = RiskPredictor(lazy_load=True)
