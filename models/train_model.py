"""
DoseWeave - Machine Learning Model Training & Evaluation Pipeline
Trains and benchmarks Logistic Regression, Random Forest, Gradient Boosting, XGBoost, and MLP
on non-circular clinical input features.

Note: Trained on synthetic benchmark data (medication_risk_dataset.csv) because real-world
patient adverse-event outcome labels are not available in the handover datasets.
Results are explicitly marked as experimental synthetic benchmarks.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import joblib
import pandas as pd
import numpy as np
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score, f1_score,
    confusion_matrix, classification_report, roc_auc_score, average_precision_score,
    brier_score_loss
)
from sklearn.preprocessing import label_binarize
from sklearn.model_selection import StratifiedKFold, cross_val_score
from models.feature_engineering import prepare_train_test_data, get_feature_names
from models.risk_model import get_candidate_models
from utils.logging_config import logger

SAVED_DIR = os.path.join(os.path.dirname(__file__), "saved")
DATASET_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "processed", "medication_risk_dataset.csv")
MODEL_VERSION = "2.0.0-noncircular"


def train_and_evaluate():
    logger.info("Starting DoseWeave Non-Circular Model Training Pipeline...")

    if not os.path.exists(DATASET_PATH):
        raise FileNotFoundError(f"Dataset not found at {DATASET_PATH}.")

    df = pd.read_csv(DATASET_PATH)
    logger.info(f"Loaded dataset with shape: {df.shape}")

    X_train, X_test, y_train, y_test, preprocessor = prepare_train_test_data(df)
    feature_names = get_feature_names(preprocessor)
    y_test_bin = label_binarize(y_test, classes=[0, 1, 2])

    candidates = get_candidate_models(random_state=42)
    results = {}
    best_model_name = None
    best_f1 = -1.0
    best_model_obj = None

    print("\n" + "=" * 65)
    print("   DOSEWEAVE - NON-CIRCULAR MODEL BENCHMARK & EVALUATION")
    print("=" * 65)

    for name, model in candidates.items():
        print(f"\nEvaluating {name}...")
        cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
        cv_scores = cross_val_score(model, X_train, y_train, cv=cv, scoring="f1_macro", n_jobs=-1)

        model.fit(X_train, y_train)
        y_pred = model.predict(X_test)
        y_prob = model.predict_proba(X_test) if hasattr(model, "predict_proba") else None

        acc = float(accuracy_score(y_test, y_pred))
        prec = float(precision_score(y_test, y_pred, average="macro", zero_division=0))
        rec = float(recall_score(y_test, y_pred, average="macro", zero_division=0))
        f1 = float(f1_score(y_test, y_pred, average="macro", zero_division=0))
        cm = confusion_matrix(y_test, y_pred).tolist()
        report = classification_report(
            y_test, y_pred, target_names=["LOW RISK", "MODERATE RISK", "HIGH RISK"], output_dict=True, zero_division=0
        )

        # High-risk (class 2) FPR and FNR
        cm_arr = np.array(cm)
        tp_high = cm_arr[2, 2]
        fn_high = cm_arr[2, 0] + cm_arr[2, 1]
        fp_high = cm_arr[0, 2] + cm_arr[1, 2]
        tn_high = cm_arr.sum() - tp_high - fn_high - fp_high
        fnr_high = float(fn_high / (tp_high + fn_high)) if (tp_high + fn_high) > 0 else 0.0
        fpr_high = float(fp_high / (fp_high + tn_high)) if (fp_high + tn_high) > 0 else 0.0

        roc_auc = None
        pr_auc = None
        brier_high = None
        if y_prob is not None:
            try:
                roc_auc = float(roc_auc_score(y_test_bin, y_prob, multi_class="ovr", average="macro"))
                pr_auc = float(average_precision_score(y_test_bin, y_prob, average="macro"))
                brier_high = float(brier_score_loss(y_test_bin[:, 2], y_prob[:, 2]))
            except Exception:
                pass

        results[name] = {
            "cv_f1_macro_mean": float(np.mean(cv_scores)),
            "cv_f1_macro_std": float(np.std(cv_scores)),
            "test_accuracy": acc,
            "test_precision_macro": prec,
            "test_recall_macro": rec,
            "test_f1_macro": f1,
            "roc_auc_macro": roc_auc,
            "pr_auc_macro": pr_auc,
            "high_risk_fnr": fnr_high,
            "high_risk_fpr": fpr_high,
            "high_risk_brier_score": brier_high,
            "confusion_matrix": cm,
            "classification_report": report,
        }

        print(f"-> Accuracy: {acc:.4f} | Macro F1: {f1:.4f} | ROC-AUC: {roc_auc or 0:.4f} | PR-AUC: {pr_auc or 0:.4f}")
        print(f"-> High-Risk FNR: {fnr_high:.4f} | High-Risk FPR: {fpr_high:.4f} | Brier: {brier_high or 0:.4f}")

        if f1 > best_f1:
            best_f1 = f1
            best_model_name = name
            best_model_obj = model

    os.makedirs(SAVED_DIR, exist_ok=True)
    model_save_path = os.path.join(SAVED_DIR, "risk_model.pkl")
    metrics_save_path = os.path.join(SAVED_DIR, "model_metrics.json")

    joblib.dump(best_model_obj, model_save_path)
    logger.info(f"Saved best model ({best_model_name}) to {model_save_path}")

    feature_importances = {}
    if hasattr(best_model_obj, "feature_importances_"):
        for f_name, imp in zip(feature_names, best_model_obj.feature_importances_):
            feature_importances[f_name] = float(imp)
    elif hasattr(best_model_obj, "coef_"):
        coef_abs = np.mean(np.abs(best_model_obj.coef_), axis=0)
        for f_name, imp in zip(feature_names, coef_abs):
            feature_importances[f_name] = float(imp)

    sorted_importances = dict(sorted(feature_importances.items(), key=lambda item: item[1], reverse=True))

    payload = {
        "model_version": MODEL_VERSION,
        "best_model": best_model_name,
        "best_f1_macro": best_f1,
        "clinical_validation_status": "EXPERIMENTAL_SYNTHETIC_BENCHMARK_ONLY",
        "disclaimer": "Metrics reflect performance on synthetic benchmark data only, not real-world clinical accuracy.",
        "candidates": results,
        "feature_names": feature_names,
        "top_feature_importances": sorted_importances,
        "target_classes": {"0": "LOW RISK", "1": "MODERATE RISK", "2": "HIGH RISK"},
        "dataset_metadata": {
            "samples": len(df),
            "circular_features_removed": True,
            "source": "Synthetic controlled scenarios (medication_risk_dataset.csv)",
        },
    }

    with open(metrics_save_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    logger.info(f"Saved evaluation metrics to {metrics_save_path}")
    return payload


if __name__ == "__main__":
    train_and_evaluate()
