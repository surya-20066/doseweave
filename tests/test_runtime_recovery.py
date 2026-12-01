"""
DoseWeave AI - Production Runtime Verification, Artifact Integrity & Fail-Closed Safety Tests
"""

import os
import shutil
import tempfile
import unittest
from unittest.mock import patch


class TestRuntimeVerificationAndSafety(unittest.TestCase):
    def test_01_all_seven_artifacts_sha256_and_diagnostics(self):
        from scripts.setup_runtime import load_manifest, verify_all_artifacts
        from services.runtime_diagnostics import get_runtime_diagnostics

        manifest = load_manifest()
        self.assertEqual(len(manifest.get("artifacts", {})), 7)
        self.assertTrue(verify_all_artifacts(manifest, strict=True))

        diag = get_runtime_diagnostics(verify_checksums=True)
        self.assertTrue(diag["all_artifacts_ok"])
        self.assertTrue(diag["clinical_db"]["available"])
        self.assertGreaterEqual(diag["clinical_db"]["datasets"], 1)
        self.assertTrue(diag["risk_model_ok"])
        self.assertTrue(diag["onnx_inference_ok"])
        self.assertTrue(diag["scheduling_parquet_ok"])

    def test_02_lfs_pointer_detection(self):
        from scripts.setup_runtime import _is_lfs_pointer_or_invalid

        tmp = tempfile.mkdtemp()
        try:
            ptr = os.path.join(tmp, "model.pkl")
            with open(ptr, "wb") as f:
                f.write(b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 5866\n")
            self.assertTrue(_is_lfs_pointer_or_invalid(ptr, 5866))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_03_gemini_api_key_consistency(self):
        from services.gemini_service import GeminiService

        with patch.dict(os.environ, {"GOOGLE_API_KEY": "", "GEMINI_API_KEY": "AIzaSyTestFallbackKey"}, clear=False):
            svc = GeminiService()
            self.assertEqual(svc.api_key, "AIzaSyTestFallbackKey")

    def test_04_fail_closed_when_clinical_db_unavailable(self):
        from services.clinical_knowledge_service import clinical_knowledge_service
        from services.scheduling_engine import scheduling_engine
        from services.recommendation_service import RecommendationService

        patient = {"id": 1, "name": "Test Patient", "wakeup_time": "07:00", "breakfast_time": "08:00", "lunch_time": "13:00", "dinner_time": "20:00", "bedtime": "22:00"}
        meds = [{"id": 1, "medicine_name": "Metformin", "generic_name": "Metformin", "strength": "500 mg", "frequency": "1x daily"}]

        with patch.object(clinical_knowledge_service, "is_available", return_value=False):
            sched = scheduling_engine.generate_schedule(patient, meds, interaction_data={})
            self.assertFalse(sched["auto_activate_allowed"])
            self.assertTrue(any("clinical_knowledge.db" in n for n in sched["unresolved_information"]))

            recs = RecommendationService().generate_recommendations(
                risk_level="Low",
                risk_score=10.0,
                patient=patient,
                medications=meds,
            )
            self.assertTrue(any("Clinical Knowledge Database Unavailable" in r["text"] for r in recs))

    def test_05_synthetic_backup_and_restore(self):
        import scripts.backup_sensitive as bs
        from scripts.restore_sensitive import restore_encrypted_backup

        src_root = tempfile.mkdtemp()
        dst_root = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(src_root, "data"), exist_ok=True)
            os.makedirs(os.path.join(src_root, "maps"), exist_ok=True)
            with open(os.path.join(src_root, "data", "doseweave.db"), "wb") as f:
                f.write(b"SYNTHETIC_SQLITE_PAYLOAD_12345")
            with open(os.path.join(src_root, ".env"), "w", encoding="utf-8") as f:
                f.write("SYNTHETIC_KEY=test_value\n")
            with open(os.path.join(src_root, "maps", ".env"), "w", encoding="utf-8") as f:
                f.write("VITE_SYNTHETIC=1\n")

            enc_path = os.path.join(src_root, "synthetic_backup.enc")
            with patch.object(bs, "ROOT_DIR", src_root):
                count = bs.create_encrypted_backup(enc_path, "SyntheticPass#2026")
            self.assertEqual(count, 3)
            self.assertTrue(os.path.exists(enc_path))

            # Wrong passphrase rejected
            with self.assertRaises(ValueError):
                restore_encrypted_backup(enc_path, "WrongPass#2026", target_root=dst_root)

            # Correct passphrase restores exact bytes
            restored = restore_encrypted_backup(enc_path, "SyntheticPass#2026", target_root=dst_root)
            self.assertEqual(set(restored), {"data/doseweave.db", ".env", "maps/.env"})
            with open(os.path.join(dst_root, "data", "doseweave.db"), "rb") as f:
                self.assertEqual(f.read(), b"SYNTHETIC_SQLITE_PAYLOAD_12345")
        finally:
            shutil.rmtree(src_root, ignore_errors=True)
            shutil.rmtree(dst_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
