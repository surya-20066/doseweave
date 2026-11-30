"""
Tests for DoseWeave AI disaster recovery, SHA-256 verification, and encrypted sensitive backup.
"""

import os
import tempfile
import unittest

from scripts.backup_sensitive import create_encrypted_backup
from scripts.restore_sensitive import restore_encrypted_backup
from scripts.setup_runtime import load_manifest, verify_all_artifacts


class TestRecoveryAndPortability(unittest.TestCase):
    def test_01_manifest_and_runtime_artifacts_verify(self):
        manifest = load_manifest()
        self.assertIn("artifacts", manifest)
        self.assertGreaterEqual(len(manifest["artifacts"]), 7)
        self.assertTrue(verify_all_artifacts(manifest, strict=True))

    def test_02_corrupted_or_missing_artifact_fails_explicitly(self):
        fake_manifest = {
            "artifacts": {
                "models/saved/nonexistent_model.onnx": {
                    "bytes": 123,
                    "sha256": "0" * 64,
                }
            }
        }
        with self.assertRaises(RuntimeError):
            verify_all_artifacts(fake_manifest, strict=True)

    def test_03_encrypted_sensitive_backup_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            enc_path = os.path.join(tmp, "test_backup.enc")
            count = create_encrypted_backup(enc_path, "StrongTestPassphrase!2026")
            self.assertGreaterEqual(count, 1)
            self.assertTrue(os.path.exists(enc_path))

            # Wrong passphrase must fail explicitly
            with self.assertRaises(ValueError):
                restore_encrypted_backup(enc_path, "WrongPassphrase!", target_root=tmp)

            # Correct passphrase restores into isolated target directory
            restored = restore_encrypted_backup(enc_path, "StrongTestPassphrase!2026", target_root=tmp)
            self.assertIn("data/doseweave.db", restored)
            self.assertTrue(os.path.exists(os.path.join(tmp, "data", "doseweave.db")))


if __name__ == "__main__":
    unittest.main()
