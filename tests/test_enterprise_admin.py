"""
DoseWeave - Admin & Security Test Suite
Tests:
1. Argon2id cryptographic hashing, verification, and legacy hash migration.
2. Two-role system ('patient' and 'admin') enforcement.
3. Unmasked patient directory retrieval for authorized admin.
4. Patient record access audit logging.
5. User account suspension and activation.
6. Administrative random password reset.
7. Real-time telemetry database aggregation and PRAGMA integrity check.
"""

import unittest

from database.database import (
    get_db_connection, hash_password, verify_password_with_migration,
    verify_user, get_audit_logs, init_db, get_table_data_paginated
)
from services.admin_service import admin_service, ADMIN_ROLES


class TestAdminDashboard(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def test_01_argon2id_hashing_and_legacy_migration(self):
        """Verify Argon2id hash generation, verification, and legacy SHA-256 migration detection."""
        raw_pw = "EnterpriseSecurePass#2026"
        argon_hash = hash_password(raw_pw)
        self.assertTrue(argon_hash.startswith("$argon2id$") or argon_hash.startswith("$pbkdf2$"))

        is_valid, needs_rehash = verify_password_with_migration(raw_pw, argon_hash)
        self.assertTrue(is_valid)
        self.assertFalse(needs_rehash)

        wrong_valid, _ = verify_password_with_migration("WrongPassword123", argon_hash)
        self.assertFalse(wrong_valid)

        import hashlib
        salt = "medisafe_ai_secure_salt_2026"
        legacy_sha = hashlib.sha256((raw_pw + salt).encode("utf-8")).hexdigest()
        leg_valid, leg_needs_rehash = verify_password_with_migration(raw_pw, legacy_sha)
        self.assertTrue(leg_valid)
        self.assertTrue(leg_needs_rehash)

    def test_02_two_role_system(self):
        """Verify only 'patient' and 'admin' roles exist in the database and ADMIN_ROLES."""
        self.assertEqual(ADMIN_ROLES, {"admin"})
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT role FROM users")
        roles = {r["role"] for r in cur.fetchall()}
        conn.close()
        self.assertTrue(roles.issubset({"patient", "admin"}), f"Unexpected roles: {roles}")

    def test_03_patient_directory_unmasked(self):
        """Verify patient directory returns unmasked names and emails."""
        patients, total = admin_service.get_patients_directory(limit=5)
        self.assertGreater(total, 0)
        for p in patients:
            if p["patient_name"]:
                self.assertNotIn("***", p["patient_name"])
            if p["email"]:
                self.assertNotIn("***", p["email"])

    def test_04_dossier_access_audit_logging(self):
        """Verify viewing a patient dossier records an audit entry."""
        patients, _ = admin_service.get_patients_directory(limit=1)
        target_pid = int(patients[0]["patient_id"]) if patients else 1
        initial_logs = get_audit_logs(limit=5, action="PATIENT_RECORD_ACCESSED")
        count_before = len(initial_logs)

        dossier = admin_service.get_patient_dossier(patient_id=target_pid, admin_user_id=18)
        self.assertIsNotNone(dossier)
        self.assertNotIn("password_hash", dossier["user_account"])

        updated_logs = get_audit_logs(limit=10, action="PATIENT_RECORD_ACCESSED")
        self.assertGreater(len(updated_logs), count_before)
        self.assertEqual(updated_logs[0]["entity_id"], target_pid)

    def test_05_account_status_and_suspension_enforcement(self):
        """Verify account suspension blocks login and reactivation restores access."""
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE email = 'test_suspension@example.com'")
        row = cur.fetchone()
        if not row:
            pw_hash = hash_password("Testing#123456")
            cur.execute("""
                INSERT INTO users (full_name, email, password_hash, role, status)
                VALUES ('Suspension Test User', 'test_suspension@example.com', ?, 'patient', 'active')
            """, (pw_hash,))
            conn.commit()
            uid = cur.lastrowid
        else:
            uid = row["user_id"]
        conn.close()

        ok, _ = admin_service.set_user_account_status(uid, "suspended", admin_user_id=18, reason="Suspicious activity")
        self.assertTrue(ok)

        res = verify_user("test_suspension@example.com", "Testing#123456")
        self.assertIsInstance(res, dict)
        self.assertEqual(res.get("error"), "ACCOUNT_SUSPENDED")

        ok_re, _ = admin_service.set_user_account_status(uid, "active", admin_user_id=18, reason="Cleared")
        self.assertTrue(ok_re)

        res_ok = verify_user("test_suspension@example.com", "Testing#123456")
        self.assertIsNotNone(res_ok)
        self.assertEqual(res_ok.get("email"), "test_suspension@example.com")

    def test_06_admin_random_password_reset(self):
        """Verify admin password reset generates a random temporary password."""
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE email = 'test_suspension@example.com'")
        row = cur.fetchone()
        conn.close()
        uid = row["user_id"]

        ok, msg = admin_service.admin_reset_password(uid, admin_user_id=18, reason="User requested reset")
        self.assertTrue(ok)
        self.assertIn("Temporary password:", msg)

        # Restore original test password
        conn = get_db_connection()
        conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (hash_password("Testing#123456"), uid))
        conn.commit()
        conn.close()

    def test_07_users_table_excludes_password_hash(self):
        """Verify get_table_data_paginated('users') does not expose password_hash."""
        rows, _ = get_table_data_paginated("users", limit=5, offset=0)
        self.assertGreater(len(rows), 0)
        self.assertNotIn("password_hash", rows[0])

    def test_08_database_integrity_and_real_telemetry(self):
        """Verify PRAGMA integrity check and dynamic telemetry retrieval."""
        integ = admin_service.run_database_integrity_check()
        self.assertTrue(integ["integrity_ok"])
        self.assertEqual(len(integ["foreign_key_violations"]), 0)

        telem = admin_service.get_executive_telemetry()
        self.assertGreater(telem["users"]["total"], 0)
        self.assertGreater(telem["clinical"]["total_patients"], 0)
        self.assertIn(telem["system"]["ai_status"], ["ONLINE", "OFFLINE"])

    def test_09_admin_delete_patient_profile(self):
        """Verify admin can permanently delete a patient profile with audit trail."""
        import time
        from database.database import create_user, create_patient
        ok, _, uid = create_user("Delete Target", f"del_target_{int(time.time() * 1000)}@example.com", "Pass#123456")
        self.assertTrue(ok)
        pid = create_patient(uid, "Temp Patient", 30, "Male", 70.0, 175.0, "O+")
        ok_del, msg = admin_service.delete_patient_profile(pid, admin_user_id=18)
        self.assertTrue(ok_del, msg)
        self.assertIsNone(admin_service.get_patient_dossier(pid, admin_user_id=18))


if __name__ == "__main__":
    unittest.main()
