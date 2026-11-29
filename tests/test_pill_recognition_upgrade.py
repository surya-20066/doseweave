"""
DoseWeave AI - Deep Learning Pill Recognition, Local OCR & Hybrid Fusion Tests
"""

import io
import os
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from PIL import Image

from database.database import init_db
from services.pill_recognition_service import pill_recognition_service
from services.local_ocr_service import local_ocr_service
from services.medicine_service import medicine_service
from services.gemini_service import gemini_service


class TestPillRecognitionUpgrade(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def test_01_known_and_heldout_pill_retrieval(self):
        test_pq = os.path.join("data", "ml_partitions", "test_known.parquet")
        if not pill_recognition_service.is_available() or not os.path.exists(test_pq):
            self.skipTest("ONNX pill model or partitions not built yet")
        df = pd.read_parquet(test_pq).head(5)
        for _, row in df.iterrows():
            img = Image.open(row["abs_path"]).convert("RGB")
            res = pill_recognition_service.retrieve_candidates(img, top_k=5)
            self.assertTrue(res["available"])
            self.assertEqual(len(res["candidates"]), 5)
            self.assertIn("disclaimer", res)

    def test_02_non_medicine_noise_rejected(self):
        if not pill_recognition_service.is_available():
            self.skipTest("ONNX pill model not built yet")
        rng = np.random.default_rng(123)
        noise = Image.fromarray(rng.integers(0, 255, (256, 256, 3), dtype=np.uint8))
        res = pill_recognition_service.retrieve_candidates(noise, top_k=3)
        self.assertTrue(res["available"])
        self.assertFalse(res["accepted"])
        self.assertEqual(res["status"], "UNKNOWN_REJECTED")

    def test_03_missing_local_model_graceful(self):
        with patch.object(pill_recognition_service, "is_available", return_value=False):
            img = Image.new("RGB", (224, 224), (100, 100, 100))
            res = pill_recognition_service.retrieve_candidates(img)
            self.assertFalse(res["available"])
            self.assertEqual(res["status"], "MODEL_UNAVAILABLE")

    def test_04_missing_ocr_and_gemini_failure_graceful(self):
        img = Image.new("RGB", (300, 300), (180, 180, 180))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        with patch.object(local_ocr_service, "extract_text", return_value={"available": False, "raw_text": "", "lines": []}), \
             patch.object(pill_recognition_service, "retrieve_candidates", return_value={"available": False, "status": "MODEL_UNAVAILABLE", "candidates": []}), \
             patch.object(gemini_service, "model", None):
            out = medicine_service.recognize_medicine_image(buf.getvalue(), "blank.png", user_id=1, user_consented_ai=False)
            self.assertEqual(out["status"], "INVALID_IMAGE")  # uniform image rejected by blur check


if __name__ == "__main__":
    unittest.main()
