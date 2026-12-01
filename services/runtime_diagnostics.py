"""
DoseWeave AI - Safe Startup & Runtime Diagnostics
Reports artifact availability, SHA-256 integrity, model loading, clinical database connectivity,
and non-secret environment readiness without exposing secrets or patient data.
"""

import hashlib
import json
import os
from typing import Any, Dict

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST_PATH = os.path.join(ROOT_DIR, "artifacts", "manifest.json")


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_lfs_pointer(path: str) -> bool:
    if not os.path.exists(path) or os.path.getsize(path) >= 1024:
        return False
    try:
        with open(path, "rb") as f:
            return f.read(64).startswith(b"version https://git-lfs.github.com/spec/v1")
    except Exception:
        return False


def get_runtime_diagnostics(verify_checksums: bool = False) -> Dict[str, Any]:
    """Collects safe, non-secret runtime diagnostics for startup logs and Admin Health."""
    manifest = {}
    if os.path.exists(MANIFEST_PATH):
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    artifacts_status: Dict[str, Dict[str, Any]] = {}
    all_artifacts_ok = True
    for rel_path, meta in manifest.get("artifacts", {}).items():
        full_path = os.path.join(ROOT_DIR, rel_path.replace("/", os.sep))
        exists = os.path.exists(full_path)
        size = os.path.getsize(full_path) if exists else 0
        expected = int(meta.get("bytes", 0))
        pointer = _is_lfs_pointer(full_path) if exists else False
        size_ok = exists and not pointer and (size == expected)
        sha_ok = None
        if verify_checksums and size_ok:
            sha_ok = (_sha256_file(full_path) == meta.get("sha256"))
        ok = size_ok and (sha_ok is not False)
        if not ok:
            all_artifacts_ok = False
        artifacts_status[rel_path] = {
            "exists": exists,
            "bytes": size,
            "expected_bytes": expected,
            "is_lfs_pointer": pointer,
            "sha256_ok": sha_ok,
            "ok": ok,
        }

    # Clinical DB connectivity
    clinical_db = {"available": False, "datasets": 0}
    try:
        from services.clinical_knowledge_service import clinical_knowledge_service
        meta = clinical_knowledge_service.get_dataset_metadata()
        clinical_db = {
            "available": bool(meta.get("available")),
            "datasets": len(meta.get("datasets") or {}),
        }
    except Exception as exc:
        clinical_db["error"] = str(exc)

    # Risk model & preprocessor loading
    risk_model_ok = False
    try:
        import joblib
        rm_path = os.path.join(ROOT_DIR, "models", "saved", "risk_model.pkl")
        pp_path = os.path.join(ROOT_DIR, "models", "saved", "preprocessor.pkl")
        if os.path.exists(rm_path) and os.path.exists(pp_path) and not _is_lfs_pointer(rm_path):
            joblib.load(rm_path)
            joblib.load(pp_path)
            risk_model_ok = True
    except Exception:
        risk_model_ok = False

    # ONNX runtime & pill embedder availability
    onnx_ok = False
    try:
        import onnxruntime as ort
        onnx_path = os.path.join(ROOT_DIR, "models", "saved", "pill_embedder.onnx")
        if os.path.exists(onnx_path) and not _is_lfs_pointer(onnx_path):
            ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
            onnx_ok = True
    except Exception:
        onnx_ok = False

    # Scheduling parquet readability
    sched_parquet_ok = False
    try:
        import pandas as pd
        pq_path = os.path.join(ROOT_DIR, "data", "scheduling_knowledge.parquet")
        if os.path.exists(pq_path):
            df_pq = pd.read_parquet(pq_path)
            sched_parquet_ok = len(df_pq) > 0
    except Exception:
        sched_parquet_ok = False

    # Non-secret environment readiness booleans
    from services.email_service import email_service
    email_ok, email_desc = email_service.is_configured()
    env_readiness = {
        "supabase_configured": bool(os.getenv("SUPABASE_URL", "").strip() and (os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip() or os.getenv("SUPABASE_ANON_KEY", "").strip())),
        "gemini_configured": bool(os.getenv("GOOGLE_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").strip()),
        "email_provider_configured": email_ok,
        "email_provider_summary": email_desc,
        "app_base_url": (os.getenv("APP_BASE_URL", "").strip() or os.getenv("RENDER_EXTERNAL_URL", "").strip() or "http://localhost:8501"),
    }

    return {
        "all_artifacts_ok": all_artifacts_ok,
        "artifacts": artifacts_status,
        "clinical_db": clinical_db,
        "risk_model_ok": risk_model_ok,
        "onnx_inference_ok": onnx_ok,
        "scheduling_parquet_ok": sched_parquet_ok,
        "env_readiness": env_readiness,
    }
