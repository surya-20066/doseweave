"""
DoseWeave - Local ONNX Visual Embedding Retrieval Service
Runs CPU inference with the exported ONNX backbone (models/saved/pill_embedder.onnx)
and performs cosine-similarity nearest-neighbor retrieval against the reference gallery
with RxCUI-level max-similarity aggregation and open-set unknown rejection.

Never displays raw cosine similarity as a calibrated probability.
"""

import os
import json
import time
from typing import Dict, Any, List, Optional
import numpy as np
from utils.logging_config import logger

HAS_ORT: Optional[bool] = None
ort = None


def _get_ort():
    global HAS_ORT, ort
    if HAS_ORT is False:
        return None
    if ort is not None:
        return ort
    try:
        import onnxruntime as _ort
        ort = _ort
        HAS_ORT = True
        return ort
    except ImportError:
        ort = None
        HAS_ORT = False
        return None

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAVED_DIR = os.path.join(ROOT_DIR, "models", "saved")
ONNX_PATH = os.path.join(SAVED_DIR, "pill_embedder.onnx")
INDEX_PATH = os.path.join(SAVED_DIR, "pill_reference_index.npz")
META_PATH = os.path.join(SAVED_DIR, "pill_reference_meta.parquet")
MANIFEST_PATH = os.path.join(SAVED_DIR, "pill_recognition_manifest.json")

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 3, 1, 1)


class PillRecognitionService:
    def __init__(self):
        self._session = None
        self._gal_embs: Optional[np.ndarray] = None
        self._meta_df: Any = None
        self._manifest: Dict[str, Any] = {}
        self._unique_rxcuis: Optional[np.ndarray] = None
        self._rxcui_to_indices: Dict[str, np.ndarray] = {}
        self._rxcui_to_name: Dict[str, str] = {}

    def is_available(self) -> bool:
        return (
            _get_ort() is not None
            and os.path.exists(ONNX_PATH)
            and os.path.exists(INDEX_PATH)
            and os.path.exists(META_PATH)
        )

    def _ensure_loaded(self) -> bool:
        if not self.is_available():
            return False
        if self._session is not None and self._gal_embs is not None:
            return True
        try:
            import pandas as pd
            ort_mod = _get_ort()
            self._session = ort_mod.InferenceSession(ONNX_PATH, providers=["CPUExecutionProvider"])
            npz = np.load(INDEX_PATH)
            self._gal_embs = npz["embeddings"].astype(np.float32)
            self._meta_df = pd.read_parquet(META_PATH)
            if os.path.exists(MANIFEST_PATH):
                with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                    self._manifest = json.load(f)

            rxcuis = self._meta_df["rxcui"].astype(str).values
            self._unique_rxcuis = np.unique(rxcuis)
            self._rxcui_to_indices = {r: np.where(rxcuis == r)[0] for r in self._unique_rxcuis}
            self._rxcui_to_name = (
                self._meta_df.drop_duplicates("rxcui")
                .set_index("rxcui")["medicine_name"]
                .to_dict()
            )
            return True
        except Exception as e:
            logger.error(f"Failed to load ONNX pill recognition artifacts: {e}")
            return False

    def preprocess_pil(self, image: Any) -> np.ndarray:
        from PIL import Image
        img = image.convert("RGB").resize((224, 224), Image.BILINEAR)
        arr = np.asarray(img, dtype=np.float32) / 255.0
        arr = np.transpose(arr, (2, 0, 1))[None, ...]  # (1, 3, 224, 224)
        return (arr - IMAGENET_MEAN) / IMAGENET_STD

    def retrieve_candidates(self, image: Any, top_k: int = 5) -> Dict[str, Any]:
        """
        Extracts normalized visual embedding and retrieves Top-K RxCUI candidates.
        Returns explicit rejection if max cosine similarity < validation-derived threshold.
        """
        if not self._ensure_loaded():
            return {
                "available": False,
                "status": "MODEL_UNAVAILABLE",
                "error": "Local ONNX pill recognition model or reference index is not available.",
                "candidates": [],
                "model_version": "unavailable",
            }

        t0 = time.perf_counter()
        x = self.preprocess_pil(image)
        raw_emb = self._session.run(["embedding"], {"input": x})[0]
        norm = np.linalg.norm(raw_emb, axis=1, keepdims=True) + 1e-12
        q_emb = (raw_emb / norm).astype(np.float32)  # (1, D)

        # Cosine similarity against all gallery images, then max per RxCUI
        sims = (q_emb @ self._gal_embs.T)[0]
        rxcui_scores = np.array(
            [sims[self._rxcui_to_indices[r]].max() for r in self._unique_rxcuis],
            dtype=np.float32,
        )
        top_idx = np.argsort(-rxcui_scores)[:top_k]

        thr = float(self._manifest.get("rejection_threshold", 0.72))
        candidates = []
        for idx in top_idx:
            rx = str(self._unique_rxcuis[idx])
            sim_val = float(rxcui_scores[idx])
            candidates.append({
                "rxcui": rx,
                "medicine_name": str(self._rxcui_to_name.get(rx, rx)),
                "cosine_similarity": round(sim_val, 4),
            })

        top_sim = candidates[0]["cosine_similarity"] if candidates else 0.0
        accepted = top_sim >= thr
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        return {
            "available": True,
            "status": "CANDIDATES_FOUND" if accepted else "UNKNOWN_REJECTED",
            "accepted": accepted,
            "rejection_threshold": thr,
            "top_similarity": top_sim,
            "candidates": candidates,
            "latency_ms": latency_ms,
            "model_version": self._manifest.get("model_version", "1.0.0-frozen-embedder"),
            "backbone": self._manifest.get("selected_backbone", "unknown"),
            "disclaimer": "Cosine similarity reflects visual embedding proximity on reference pill photos, not a probability of clinical identity.",
        }


pill_recognition_service = PillRecognitionService()
