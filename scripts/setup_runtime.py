"""
DoseWeave AI - Portable Runtime Setup & Database Initialization Script
Initializes the application database, builds clinical_knowledge.db if the handover
datasets are present, or unpacks a redistributable runtime artifact archive if provided.
"""

import os
import sys
import zipfile
import urllib.request

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from database.database import init_db
from services.build_clinical_knowledge_index import KNOWLEDGE_DB_PATH, HANDOVER_DATA_DIR, build_knowledge_index
from models.predict import MODEL_PATH, PREPROCESSOR_PATH


def setup_runtime(artifact_url: str = None):
    print("=== DoseWeave AI Runtime Setup ===")
    os.makedirs(os.path.join(ROOT_DIR, "data"), exist_ok=True)
    os.makedirs(os.path.join(ROOT_DIR, "models", "saved"), exist_ok=True)

    # 1. Initialize SQLite application database
    init_db(force=True)
    print("[OK] Application database initialized (data/doseweave.db)")

    # 2. Optional redistributable runtime bundle download (only if URL explicitly supplied)
    url = artifact_url or os.getenv("DOSEWEAVE_ARTIFACT_URL", "").strip()
    if url and (not os.path.exists(KNOWLEDGE_DB_PATH) or not os.path.exists(MODEL_PATH)):
        zip_path = os.path.join(ROOT_DIR, "data", "runtime_bundle.zip")
        print(f"Downloading runtime artifacts from {url}...")
        urllib.request.urlretrieve(url, zip_path)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(ROOT_DIR)
        os.remove(zip_path)
        print("[OK] Runtime artifacts extracted.")

    # 3. Build clinical_knowledge.db from handover package if available and DB missing
    if not os.path.exists(KNOWLEDGE_DB_PATH):
        if os.path.exists(HANDOVER_DATA_DIR):
            print("Building clinical_knowledge.db from DoseWeave_COMPLETE_HANDOVER...")
            build_knowledge_index(force=True)
        else:
            print("[WARN] DoseWeave_COMPLETE_HANDOVER not present and no DOSEWEAVE_ARTIFACT_URL supplied.")
            print("       App will start in degraded mode (curated rules only; knowledge index unavailable).")
    else:
        print(f"[OK] Clinical knowledge DB ready ({os.path.getsize(KNOWLEDGE_DB_PATH):,} bytes)")

    # 4. Check ML artifacts
    if os.path.exists(MODEL_PATH) and os.path.exists(PREPROCESSOR_PATH):
        print(f"[OK] ML artifacts ready (model={os.path.getsize(MODEL_PATH):,} bytes, preprocessor={os.path.getsize(PREPROCESSOR_PATH):,} bytes)")
    else:
        print("[WARN] ML model artifacts not found in models/saved/. Experimental ML predictions will be marked Unavailable.")

    # 5. Check ONNX pill recognition artifacts
    pill_onnx = os.path.join(ROOT_DIR, "models", "saved", "pill_embedder.onnx")
    pill_index = os.path.join(ROOT_DIR, "models", "saved", "pill_reference_index.npz")
    pill_meta = os.path.join(ROOT_DIR, "models", "saved", "pill_reference_meta.parquet")
    pill_manifest = os.path.join(ROOT_DIR, "models", "saved", "pill_recognition_manifest.json")
    if all(os.path.exists(p) for p in (pill_onnx, pill_index, pill_meta, pill_manifest)):
        print(
            f"[OK] Pill ONNX recognition artifacts ready "
            f"(onnx={os.path.getsize(pill_onnx):,} bytes, index={os.path.getsize(pill_index):,} bytes)"
        )
    else:
        print("[WARN] Pill ONNX recognition artifacts not found in models/saved/. Local visual pill retrieval will be unavailable.")

    # 6. Check SMTP Email Configuration (never prints credentials)
    from services.email_service import email_service
    smtp_ok, smtp_msg = email_service.is_configured()
    print(f"[{'OK' if smtp_ok else 'INFO'}] Email delivery: {smtp_msg}")


if __name__ == "__main__":
    setup_runtime()
