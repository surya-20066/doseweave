"""
DoseWeave - SQLite Database Interface
Provides connection management, user authentication, and high-performance CRUD operations for
users, patient profiles, medications, foods, symptoms, and risk assessment records.
"""

import sqlite3
import os
import sys
import json
import hashlib
import shutil
from typing import Dict, Any, List, Optional, Tuple
from database.schema import SCHEMA_SQL
from utils.logging_config import logger

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
_DEFAULT_DB = os.path.join(DATA_DIR, "doseweave_test.db") if "unittest" in sys.modules else os.path.join(DATA_DIR, "doseweave.db")
DB_PATH = os.getenv("DOSEWEAVE_DB_PATH") or _DEFAULT_DB
LEGACY_DB_PATH = os.path.join(DATA_DIR, "medisafe.db")

# Automatically mirror legacy db only for the main application DB
if "unittest" not in sys.modules and not os.path.exists(DB_PATH) and os.path.exists(LEGACY_DB_PATH):
    try:
        shutil.copy2(LEGACY_DB_PATH, DB_PATH)
    except Exception:
        pass

SALT = "medisafe_ai_secure_salt_2026"
DOSEWEAVE_SALT = "doseweave_secure_salt_2026"

import hmac

try:
    from argon2 import PasswordHasher, exceptions as argon_exceptions
    _ARGON2_HASHER = PasswordHasher(
        time_cost=3,
        memory_cost=65536,
        parallelism=4,
        hash_len=32,
        salt_len=16
    )
    HAS_ARGON2 = True
except Exception:
    HAS_ARGON2 = False
    _ARGON2_HASHER = None

_DB_INITIALIZED = False

def hash_password(password: str) -> str:
    """Hash password using Argon2id with unique cryptographically secure salt."""
    if HAS_ARGON2 and _ARGON2_HASHER:
        return _ARGON2_HASHER.hash(password)
    # Secure fallback if argon2 unavailable
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), 100000)
    return f"$pbkdf2$100000${salt}${dk.hex()}"

def verify_password_with_migration(password: str, password_hash: str) -> Tuple[bool, bool]:
    """
    Verify input password against stored hash with backward compatibility.
    Supports Argon2id, PBKDF2-HMAC-SHA256, and legacy salted SHA-256.
    Returns (is_valid, needs_rehash).
    """
    if not password or not password_hash:
        return False, False

    # 1. Argon2id Verification
    if password_hash.startswith("$argon2"):
        if HAS_ARGON2 and _ARGON2_HASHER:
            try:
                is_valid = _ARGON2_HASHER.verify(password_hash, password)
                needs_rehash = _ARGON2_HASHER.check_needs_rehash(password_hash)
                return is_valid, needs_rehash
            except Exception:
                return False, False
        return False, False

    # 2. PBKDF2 Verification
    if password_hash.startswith("$pbkdf2$"):
        try:
            parts = password_hash.split("$")
            rounds = int(parts[2])
            salt = parts[3]
            expected = parts[4]
            dk = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), rounds)
            if hmac.compare_digest(dk.hex(), expected):
                return True, True  # Valid, rehash to Argon2id
            return False, False
        except Exception:
            return False, False

    # 3. Legacy SHA-256 salted hashes
    legacy_1 = hashlib.sha256((password + SALT).encode("utf-8")).hexdigest()
    legacy_2 = hashlib.sha256((password + DOSEWEAVE_SALT).encode("utf-8")).hexdigest()
    if hmac.compare_digest(legacy_1, password_hash) or hmac.compare_digest(legacy_2, password_hash):
        return True, True  # Valid, needs immediate migration to Argon2id

    return False, False

def verify_password(password: str, password_hash: str) -> bool:
    """Verify input password against stored hash."""
    valid, _ = verify_password_with_migration(password, password_hash)
    return valid

_WAL_CONFIGURED_PATHS = set()

def get_db_connection():
    """Create and return an optimized database connection with cached WAL setup."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if DB_PATH not in _WAL_CONFIGURED_PATHS:
        conn.execute("PRAGMA journal_mode = WAL")
        _WAL_CONFIGURED_PATHS.add(DB_PATH)
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -16000")
    return conn

def _run_migrations(conn):
    """Executes safe, non-destructive schema migrations for existing SQLite databases."""
    cursor = conn.cursor()
    # 1. Users table migrations
    cursor.execute("PRAGMA table_info(users)")
    u_cols = [row["name"] for row in cursor.fetchall()]
    if "role" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'patient'")
    if "status" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'active'")
    if "is_verified" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN is_verified INTEGER DEFAULT 1")
    if "last_login" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN last_login TIMESTAMP")
    if "failed_login_attempts" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN failed_login_attempts INTEGER DEFAULT 0")
    if "session_revoked_at" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN session_revoked_at TIMESTAMP")
    if "password_algo" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN password_algo TEXT DEFAULT 'argon2id'")
    if "timezone" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN timezone TEXT DEFAULT 'UTC'")
    if "email_verified" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER DEFAULT 0")
    if "email_verified_at" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN email_verified_at TIMESTAMP")
    if "email_verification_token_hash" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN email_verification_token_hash TEXT")
    if "email_verification_expires_at" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN email_verification_expires_at TIMESTAMP")
    if "supabase_user_id" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN supabase_user_id TEXT")
    if "auth_provider" not in u_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN auth_provider TEXT DEFAULT 'local'")
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_supabase_uid ON users(supabase_user_id) WHERE supabase_user_id IS NOT NULL"
    )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS oauth_pkce_states (
            state TEXT PRIMARY KEY,
            code_verifier TEXT NOT NULL,
            flow TEXT DEFAULT 'oauth',
            created_at REAL NOT NULL
        )
    """)

    # 2. Patients table migrations
    cursor.execute("PRAGMA table_info(patients)")
    p_cols = [row["name"] for row in cursor.fetchall()]
    if "user_id" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN user_id INTEGER DEFAULT 1")
    if "wakeup_time" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN wakeup_time TEXT DEFAULT '07:00'")
    if "bedtime" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN bedtime TEXT DEFAULT '22:00'")
    if "breakfast_time" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN breakfast_time TEXT DEFAULT '08:00'")
    if "lunch_time" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN lunch_time TEXT DEFAULT '13:00'")
    if "dinner_time" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN dinner_time TEXT DEFAULT '20:00'")
    if "timezone" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN timezone TEXT DEFAULT 'UTC'")
    if "kidney_condition" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN kidney_condition TEXT DEFAULT 'Unknown'")
    if "liver_condition" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN liver_condition TEXT DEFAULT 'Unknown'")
    if "pregnancy_status" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN pregnancy_status TEXT DEFAULT 'Not applicable'")
    if "lab_notes" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN lab_notes TEXT")
    if "alcohol_use" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN alcohol_use TEXT DEFAULT 'Unknown'")
    if "smoking_status" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN smoking_status TEXT DEFAULT 'Unknown'")
    if "supplements" not in p_cols:
        cursor.execute("ALTER TABLE patients ADD COLUMN supplements TEXT")

    # 3. Medications table migrations
    cursor.execute("PRAGMA table_info(medications)")
    m_cols = [row["name"] for row in cursor.fetchall()]
    if "dosage_unit" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN dosage_unit TEXT DEFAULT 'mg'")
    if "route" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN route TEXT DEFAULT 'Oral'")
    if "start_date" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN start_date TEXT")
    if "end_date" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN end_date TEXT")
    if "food_timing" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN food_timing TEXT DEFAULT 'Independent'")
    if "is_prn" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN is_prn INTEGER DEFAULT 0")
    if "instructions" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN instructions TEXT")
    if "source_type" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN source_type TEXT DEFAULT 'Manual'")
    if "brand_name" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN brand_name TEXT")
    if "active_ingredient" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN active_ingredient TEXT")
    if "rxcui" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN rxcui TEXT")
    if "verification_status" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN verification_status TEXT DEFAULT 'Unverified'")
    if "intake_method" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN intake_method TEXT DEFAULT 'Manual'")
    if "original_input" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN original_input TEXT")
    if "recognition_model_version" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN recognition_model_version TEXT")
    if "verification_evidence" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN verification_evidence TEXT")
    if "med_status" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN med_status TEXT DEFAULT 'confirmed'")
    if "updated_at" not in m_cols:
        cursor.execute("ALTER TABLE medications ADD COLUMN updated_at TIMESTAMP")

    # 3b. Symptoms table migrations
    cursor.execute("PRAGMA table_info(symptoms)")
    s_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("duration", "TEXT"),
        ("frequency", "TEXT"),
        ("onset", "TEXT"),
        ("progression", "TEXT"),
        ("associated_symptoms", "TEXT"),
        ("notes", "TEXT"),
    ]:
        if col_name not in s_cols:
            cursor.execute(f"ALTER TABLE symptoms ADD COLUMN {col_name} {col_def}")

    # 3c. Risk assessments table migrations
    cursor.execute("PRAGMA table_info(risk_assessments)")
    r_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("status", "TEXT DEFAULT 'current'"),
        ("model_version", "TEXT"),
        ("dataset_versions_json", "TEXT"),
        ("clinical_analysis_json", "TEXT"),
        ("patient_snapshot_json", "TEXT"),
        ("evidence_json", "TEXT"),
        ("unresolved_json", "TEXT"),
        ("overall_concern", "TEXT"),
        ("completeness_pct", "REAL"),
    ]:
        if col_name not in r_cols:
            cursor.execute(f"ALTER TABLE risk_assessments ADD COLUMN {col_name} {col_def}")

    # 4. Audit logs migrations
    cursor.execute("PRAGMA table_info(audit_logs)")
    a_cols = [row["name"] for row in cursor.fetchall()]
    if "severity" not in a_cols:
        cursor.execute("ALTER TABLE audit_logs ADD COLUMN severity TEXT DEFAULT 'INFO'")

    # 4b. Medication schedules, doses, preferences, and reminder notifications migrations
    cursor.execute("PRAGMA table_info(medication_schedules)")
    ms_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("version", "INTEGER DEFAULT 1"),
        ("needs_reassessment", "INTEGER DEFAULT 0"),
        ("updated_at", "TIMESTAMP"),
    ]:
        if col_name not in ms_cols:
            cursor.execute(f"ALTER TABLE medication_schedules ADD COLUMN {col_name} {col_def}")

    cursor.execute("PRAGMA table_info(scheduled_doses)")
    sd_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("schedule_version", "INTEGER DEFAULT 1"),
        ("scheduled_timestamp_utc", "TEXT"),
        ("timezone", "TEXT DEFAULT 'UTC'"),
        ("taken_at", "TIMESTAMP"),
        ("created_at", "TIMESTAMP"),
    ]:
        if col_name not in sd_cols:
            cursor.execute(f"ALTER TABLE scheduled_doses ADD COLUMN {col_name} {col_def}")

    cursor.execute("PRAGMA table_info(reminder_preferences)")
    rp_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("timezone", "TEXT DEFAULT 'UTC'"),
        ("preferred_language", "TEXT DEFAULT 'en'"),
        ("quiet_hours_enabled", "INTEGER DEFAULT 0"),
        ("quiet_hours_start", "TEXT DEFAULT '22:00'"),
        ("quiet_hours_end", "TEXT DEFAULT '07:00'"),
        ("reminder_frequency", "TEXT DEFAULT 'standard'"),
        ("missed_dose_followup_enabled", "INTEGER DEFAULT 1"),
        ("daily_summary_enabled", "INTEGER DEFAULT 0"),
        ("default_snooze_minutes", "INTEGER DEFAULT 15"),
        ("email_privacy_mode", "TEXT DEFAULT 'private'"),
        ("cat_medication_reminders", "INTEGER DEFAULT 1"),
        ("cat_clinical_alerts", "INTEGER DEFAULT 1"),
        ("cat_schedule_updates", "INTEGER DEFAULT 1"),
        ("cat_health_assessments", "INTEGER DEFAULT 1"),
        ("cat_refill_reminders", "INTEGER DEFAULT 1"),
        ("cat_account_notifications", "INTEGER DEFAULT 1"),
    ]:
        if col_name not in rp_cols:
            cursor.execute(f"ALTER TABLE reminder_preferences ADD COLUMN {col_name} {col_def}")

    cursor.execute("PRAGMA table_info(reminder_notifications)")
    rn_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("custom_reminder_id", "INTEGER"),
        ("schedule_id", "INTEGER"),
        ("schedule_version", "INTEGER DEFAULT 1"),
        ("event_type", "TEXT DEFAULT 'dose_due'"),
        ("idempotency_key", "TEXT"),
        ("attempt_count", "INTEGER DEFAULT 0"),
        ("max_attempts", "INTEGER DEFAULT 3"),
        ("next_retry_at", "TIMESTAMP"),
        ("claimed_by", "TEXT"),
        ("claimed_at", "TIMESTAMP"),
        ("snoozed_until", "TIMESTAMP"),
    ]:
        if col_name not in rn_cols:
            cursor.execute(f"ALTER TABLE reminder_notifications ADD COLUMN {col_name} {col_def}")

    cursor.execute("PRAGMA table_info(oauth_pkce_states)")
    pkce_cols = [row["name"] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("browser_hash", "TEXT DEFAULT ''"),
        ("fallback_bid_hash", "TEXT DEFAULT ''"),
        ("used_at", "REAL"),
    ]:
        if col_name not in pkce_cols:
            cursor.execute(f"ALTER TABLE oauth_pkce_states ADD COLUMN {col_name} {col_def}")

    cursor.execute("PRAGMA table_info(custom_reminders)")
    cr_cols = [row["name"] for row in cursor.fetchall()]
    if "include_message_in_email" not in cr_cols:
        cursor.execute("ALTER TABLE custom_reminders ADD COLUMN include_message_in_email INTEGER DEFAULT 1")

    # Unique indexes and query performance indexes
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_reminder_idempotency ON reminder_notifications(idempotency_key) WHERE idempotency_key IS NOT NULL")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_dedupe ON notifications(user_id, dedupe_key) WHERE dedupe_key IS NOT NULL")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications(user_id, is_archived, is_read, created_at DESC)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_doses_patient_date ON scheduled_doses(patient_id, scheduled_date, scheduled_time)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminder_due ON reminder_notifications(delivery_status, scheduled_for)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_patients_user ON patients(user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_conditions_patient ON medical_conditions(patient_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_allergies_patient ON allergies(patient_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC)")

    # 5. Clinical corrections table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS clinical_corrections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL,
            authorized_by_user_id INTEGER NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id INTEGER,
            reason TEXT NOT NULL,
            previous_value TEXT,
            new_value TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE,
            FOREIGN KEY(authorized_by_user_id) REFERENCES users(user_id)
        )
    """)

    # 6. Administrative role provisioning (with secure Argon2id hashes, no plaintext in logs)
    cursor.execute("SELECT user_id, role, password_hash FROM users WHERE LOWER(email) = 'admin@doseweave.ai'")
    admin_row = cursor.fetchone()
    if not admin_row:
        initial_pw = os.getenv("DOSEWEAVE_INITIAL_ADMIN_PASSWORD", "admin123")
        admin_hash = hash_password(initial_pw)
        cursor.execute("""
            INSERT INTO users (full_name, email, password_hash, role, status, is_verified, password_algo)
            VALUES ('System Administrator', 'admin@doseweave.ai', ?, 'admin', 'active', 1, 'argon2id')
        """, (admin_hash,))
    else:
        if admin_row["role"] != "admin":
            cursor.execute("UPDATE users SET role = 'admin' WHERE user_id = ?", (admin_row["user_id"],))

    # Ensure no legacy evaluator/support/super_admin roles remain
    cursor.execute("UPDATE users SET role = 'admin' WHERE role = 'super_admin'")
    cursor.execute("UPDATE users SET role = 'patient' WHERE role IN ('evaluator', 'support')")

    conn.commit()

def init_db(force: bool = False):
    """Initializes database schema and ensures default demo user & patient exist (cached for performance)."""
    global _DB_INITIALIZED
    if _DB_INITIALIZED and not force:
        return

    conn = get_db_connection()
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        _run_migrations(conn)

        cursor = conn.cursor()
        # Seed initial demo user if empty
        cursor.execute("SELECT COUNT(*) FROM users")
        if cursor.fetchone()[0] == 0:
            demo_hash = hash_password("password123")
            cursor.execute("""
                INSERT INTO users (full_name, email, password_hash, role)
                VALUES ('Dr. Alex Morgan', 'demo@doseweave.ai', ?, 'patient')
            """, (demo_hash,))
            user_id = cursor.lastrowid

            # Also add legacy demo alias for convenience
            cursor.execute("""
                INSERT INTO users (full_name, email, password_hash)
                VALUES ('Dr. Alex Morgan', 'demo@medisafe.ai', ?)
            """, (demo_hash,))


            # Seed default patient for demo user
            cursor.execute("""
                INSERT INTO patients (user_id, name, age, gender, weight, height, blood_group)
                VALUES (?, 'Alex Morgan (Sample Profile)', 58, 'Male', 78.5, 175.0, 'O+')
            """, (user_id,))
            patient_id = cursor.lastrowid

            # Sample conditions
            cursor.execute("INSERT INTO medical_conditions (patient_id, condition_name) VALUES (?, ?)", (patient_id, "Hypertension"))
            cursor.execute("INSERT INTO medical_conditions (patient_id, condition_name) VALUES (?, ?)", (patient_id, "Diabetes Mellitus"))

            # Sample allergies
            cursor.execute("INSERT INTO allergies (patient_id, allergen_name, allergen_type, severity) VALUES (?, ?, ?, ?)",
                           (patient_id, "Penicillin", "Medicine", "Severe"))

            # Sample medications
            cursor.execute("""
                INSERT INTO medications (patient_id, medicine_name, generic_name, strength, prescribed_dosage, actual_dosage, number_of_tablets, frequency, duration, reason, relationship)
                VALUES (?, 'Metformin', 'Metformin HCl', '500 mg', '500 mg twice daily', '500 mg twice daily', 1, 'Twice a day', 'Ongoing', 'Type 2 Diabetes', 'Prescribed')
            """, (patient_id,))
            cursor.execute("""
                INSERT INTO medications (patient_id, medicine_name, generic_name, strength, prescribed_dosage, actual_dosage, number_of_tablets, frequency, duration, reason, relationship)
                VALUES (?, 'Lisinopril', 'Lisinopril', '10 mg', '10 mg once daily', '10 mg once daily', 1, 'Once a day', 'Ongoing', 'Hypertension', 'Prescribed')
            """, (patient_id,))

            conn.commit()
            _DB_INITIALIZED = True
            logger.info("Initialized database with default demo user and patient profile.")
        else:
            _DB_INITIALIZED = True
    except Exception as e:
        logger.error(f"Error initializing database: {e}")
        conn.rollback()
    finally:
        conn.close()

# ----------------- User Authentication ----------------- #

def create_user(full_name: str, email: str, password: str) -> Tuple[bool, str, Optional[int]]:
    """Registers a new user with hashed password."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),))
        if cur.fetchone():
            return False, "An account with this email already exists.", None

        pw_hash = hash_password(password)
        cur.execute("""
            INSERT INTO users (full_name, email, password_hash)
            VALUES (?, ?, ?)
        """, (full_name.strip(), email.strip().lower(), pw_hash))
        user_id = cur.lastrowid
        conn.commit()
        logger.info(f"Created new user account: {email}")
        return True, "Account created successfully.", user_id
    except Exception as e:
        logger.error(f"Error creating user: {e}")
        return False, f"Registration failed: {str(e)}", None
    finally:
        conn.close()

def verify_user(email: str, password: str, client_ip: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Authenticates user, verifies password with Argon2id / legacy migration,
    checks account status, updates security metadata, and returns user dict.
    """
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),))
        row = cur.fetchone()
        if not row:
            log_audit_event(None, "AUTH_FAILURE", "users", None, f"Login failed: Unknown email {email.strip()}", client_ip, severity="WARNING")
            return None
        user = dict(row)

        # Check account suspension
        if user.get("status") == "suspended":
            log_audit_event(user["user_id"], "AUTH_BLOCKED", "users", user["user_id"], "Login blocked: Account is suspended", client_ip, severity="CRITICAL")
            return {"error": "ACCOUNT_SUSPENDED", "message": "This account is suspended. Contact an administrator."}

        is_valid, needs_rehash = verify_password_with_migration(password, user["password_hash"])
        if is_valid:
            # Migration to Argon2id if legacy hash
            if needs_rehash:
                new_hash = hash_password(password)
                cur.execute(
                    "UPDATE users SET password_hash = ?, password_algo = 'argon2id', failed_login_attempts = 0, last_login = CURRENT_TIMESTAMP WHERE user_id = ?",
                    (new_hash, user["user_id"])
                )
                logger.info(f"Transparently migrated user {user['user_id']} password to Argon2id.")
            else:
                cur.execute(
                    "UPDATE users SET failed_login_attempts = 0, last_login = CURRENT_TIMESTAMP WHERE user_id = ?",
                    (user["user_id"],)
                )
            conn.commit()

            log_audit_event(user["user_id"], "AUTH_SUCCESS", "users", user["user_id"], f"Successful login for {user['email']}", client_ip, severity="INFO")
            del user["password_hash"]
            return user
        else:
            cur.execute(
                "UPDATE users SET failed_login_attempts = COALESCE(failed_login_attempts, 0) + 1 WHERE user_id = ?",
                (user["user_id"],)
            )
            conn.commit()
            log_audit_event(user["user_id"], "AUTH_FAILURE", "users", user["user_id"], f"Failed login attempt for {user['email']}", client_ip, severity="WARNING")
            return None
    finally:
        conn.close()

def get_user_by_id(user_id: int) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id, full_name, email, role, timezone, created_at FROM users WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def update_user_profile(user_id: int, full_name: str, email: str) -> Tuple[bool, str]:
    """Updates user full name and email in the SQLite database."""
    full_name = full_name.strip()
    email = email.strip().lower()

    if not full_name:
        return False, "Full name cannot be empty."
    if not email or "@" not in email:
        return False, "Please enter a valid email address."

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        # Check if email is used by another user
        cur.execute("SELECT user_id FROM users WHERE LOWER(email) = ? AND user_id != ?", (email, user_id))
        if cur.fetchone():
            return False, "This email address is already associated with another account."

        cur.execute("""
            UPDATE users
            SET full_name = ?, email = ?
            WHERE user_id = ?
        """, (full_name, email, user_id))
        conn.commit()
        logger.info(f"Updated profile for user {user_id}: {full_name} ({email})")
        return True, "Profile updated successfully."
    except Exception as e:
        logger.error(f"Error updating user profile: {e}")
        return False, f"Failed to update profile: {str(e)}"
    finally:
        conn.close()

def change_user_password(user_id: int, current_password: str, new_password: str) -> Tuple[bool, str]:
    """Verifies current password and updates to new password using salted SHA-256."""
    if not current_password:
        return False, "Please provide your current password."
    if not new_password or len(new_password) < 6:
        return False, "New password must be at least 6 characters long."

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT password_hash FROM users WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        if not row:
            return False, "User account not found."

        stored_hash = row["password_hash"]
        if not verify_password(current_password, stored_hash):
            return False, "Current password is incorrect."

        new_hash = hash_password(new_password)
        cur.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (new_hash, user_id))
        conn.commit()
        logger.info(f"Password updated successfully for user {user_id}.")
        return True, "Password updated successfully."
    except Exception as e:
        logger.error(f"Error changing password: {e}")
        return False, f"Failed to change password: {str(e)}"
    finally:
        conn.close()


def get_active_pkce_verifier_for_browser(
    browser_token: str,
    max_age_seconds: int = 1800,
) -> Optional[str]:
    """
    Returns the browser's currently active, unconsumed, unexpired PKCE code_verifier
    so switching tabs or opening multiple login tabs within the same browser cannot
    overwrite the code_verifier and cause a PKCE challenge mismatch.
    """
    import time
    if not browser_token:
        return None
    target_hash = hashlib.sha256(browser_token.encode("utf-8")).hexdigest()
    cutoff = time.time() - max_age_seconds
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT code_verifier FROM oauth_pkce_states
            WHERE fallback_bid_hash = ? AND used_at IS NULL AND created_at >= ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (target_hash, cutoff),
        )
        row = cur.fetchone()
        return row["code_verifier"] if row else None
    finally:
        conn.close()


def touch_active_pkce_flow_for_browser(browser_token: str, flow: str) -> None:
    """Marks the active unused PKCE state for this browser with the currently viewed tab flow."""
    import time
    if not browser_token or not flow:
        return
    target_hash = hashlib.sha256(browser_token.encode("utf-8")).hexdigest()
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE oauth_pkce_states
            SET flow = ?, created_at = ?
            WHERE state = (
                SELECT state FROM oauth_pkce_states
                WHERE fallback_bid_hash = ? AND used_at IS NULL
                ORDER BY created_at DESC LIMIT 1
            )
            """,
            (flow, time.time(), target_hash),
        )
        conn.commit()
    finally:
        conn.close()


def store_pkce_state(
    state: str,
    code_verifier: str,
    flow: str = "oauth",
    browser_token: str = "",
    fallback_browser_token: str = "",
) -> None:
    """Stores a short-lived, single-use, optionally browser-bound PKCE code_verifier keyed by state."""
    import time
    browser_hash = hashlib.sha256(browser_token.encode("utf-8")).hexdigest() if browser_token else ""
    fb_src = browser_token or fallback_browser_token
    fallback_bid_hash = hashlib.sha256(fb_src.encode("utf-8")).hexdigest() if fb_src else ""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cutoff = time.time() - 86400.0
        cur.execute("DELETE FROM oauth_pkce_states WHERE created_at < ?", (cutoff,))
        cur.execute(
            """
            INSERT OR REPLACE INTO oauth_pkce_states
                (state, code_verifier, flow, browser_hash, fallback_bid_hash, used_at, created_at)
            VALUES (?, ?, ?, ?, ?, NULL, ?)
            """,
            (state, code_verifier, flow, browser_hash, fallback_bid_hash, time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def consume_latest_pkce_state_for_browser(
    browser_token: str,
    max_age_seconds: int = 1800,
) -> Optional[Tuple[str, str, str]]:
    """
    Retrieves the latest unused, unexpired PKCE state matching the initiating browser's
    SameSite cookie and invalidates all active states for that browser (strict single-use).
    Returns (state, code_verifier, flow) or None.
    """
    import time
    if not browser_token:
        return None
    target_hash = hashlib.sha256(browser_token.encode("utf-8")).hexdigest()
    now = time.time()
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT state, code_verifier, flow, created_at
            FROM oauth_pkce_states
            WHERE fallback_bid_hash = ? AND used_at IS NULL
            ORDER BY created_at DESC LIMIT 1
            """,
            (target_hash,),
        )
        row = cur.fetchone()
        if not row:
            return None
        if (now - float(row["created_at"])) > max_age_seconds:
            cur.execute("UPDATE oauth_pkce_states SET used_at = ? WHERE fallback_bid_hash = ? AND used_at IS NULL", (now, target_hash))
            conn.commit()
            return None
        cur.execute("UPDATE oauth_pkce_states SET used_at = ? WHERE state = ? AND used_at IS NULL", (now, row["state"]))
        if cur.rowcount != 1:
            conn.commit()
            return None
        # Invalidate any sibling unconsumed states for this browser so code_verifier rotates after login
        cur.execute("UPDATE oauth_pkce_states SET used_at = ? WHERE fallback_bid_hash = ? AND used_at IS NULL", (now, target_hash))
        conn.commit()
        return row["state"], row["code_verifier"], row["flow"]
    finally:
        conn.close()


def consume_pkce_state(
    state: str,
    max_age_seconds: int = 1800,
    browser_token: str = "",
) -> Optional[Tuple[str, str]]:
    """
    Atomically validates and consumes a single-use, time-limited, browser-bound PKCE state.
    Returns (code_verifier, flow) if valid, or None if missing, expired, replayed, or wrong browser.
    """
    import time
    if not state:
        return None
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT code_verifier, flow, COALESCE(browser_hash, '') AS browser_hash, used_at, created_at FROM oauth_pkce_states WHERE state = ?",
            (state,),
        )
        row = cur.fetchone()
        if not row:
            return None
        if row["used_at"] is not None:
            return None
        now = time.time()
        if (now - float(row["created_at"])) > max_age_seconds:
            cur.execute("UPDATE oauth_pkce_states SET used_at = ? WHERE state = ? AND used_at IS NULL", (now, state))
            conn.commit()
            return None

        expected_browser_hash = row["browser_hash"] or ""
        if expected_browser_hash:
            if not browser_token:
                return None
            actual_hash = hashlib.sha256(browser_token.encode("utf-8")).hexdigest()
            if not hmac.compare_digest(actual_hash, expected_browser_hash):
                return None

        cur.execute("UPDATE oauth_pkce_states SET used_at = ? WHERE state = ? AND used_at IS NULL", (now, state))
        if cur.rowcount != 1:
            conn.commit()
            return None
        if expected_browser_hash:
            cur.execute("UPDATE oauth_pkce_states SET used_at = ? WHERE fallback_bid_hash = ? AND used_at IS NULL", (now, expected_browser_hash))
        conn.commit()
        return row["code_verifier"], row["flow"]
    finally:
        conn.close()


def user_has_supabase_id(email: str) -> bool:
    """Returns True if the local user record is already bound to a Supabase user ID."""
    norm_email = (email or "").strip().lower()
    if not norm_email:
        return False
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT supabase_user_id FROM users WHERE LOWER(email) = LOWER(?)", (norm_email,))
        row = cur.fetchone()
        return bool(row and row["supabase_user_id"])
    finally:
        conn.close()


def link_or_create_supabase_user(
    supabase_user_id: str,
    email: str,
    full_name: str = "",
    email_verified: bool = False,
    auth_provider: str = "google",
    client_ip: Optional[str] = None,
    allow_create: bool = True,
    record_login: bool = True,
) -> Dict[str, Any]:
    """
    Safely resolves a Supabase-authenticated regular user to a local SQLite user record.
    - Blocks admin accounts from OAuth/Supabase linking (admins must use Admin Portal).
    - Prevents duplicate accounts and unsafe linking on unverified emails or conflicting IDs.
    - Preserves all existing SQLite patient records, medications, schedules, and assessments.
    """
    sub = (supabase_user_id or "").strip()
    norm_email = (email or "").strip().lower()
    clean_name = (full_name or "").strip() or (norm_email.split("@")[0] if "@" in norm_email else "Patient User")
    if not sub or not norm_email or "@" not in norm_email:
        return {"error": "INVALID_IDENTITY", "message": "Invalid Supabase identity payload."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        # 1. Primary lookup by linked supabase_user_id
        cur.execute("SELECT * FROM users WHERE supabase_user_id = ?", (sub,))
        row = cur.fetchone()
        if row:
            user = dict(row)
            if user.get("role") == "admin":
                log_audit_event(user["user_id"], "AUTH_BLOCKED", "users", user["user_id"], "Blocked Supabase login on admin account", client_ip, severity="CRITICAL")
                return {"error": "ADMIN_OAUTH_BLOCKED", "message": "Administrator accounts must sign in via the dedicated Admin Portal."}
            if user.get("status") == "suspended":
                log_audit_event(user["user_id"], "AUTH_BLOCKED", "users", user["user_id"], "Login blocked: Account is suspended", client_ip, severity="CRITICAL")
                return {"error": "ACCOUNT_SUSPENDED", "message": "This account is suspended. Contact an administrator."}
            cur.execute(
                """
                UPDATE users
                SET last_login = CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE last_login END,
                    failed_login_attempts = 0,
                    email_verified = CASE WHEN ? THEN 1 ELSE email_verified END,
                    auth_provider = COALESCE(NULLIF(auth_provider, ''), ?)
                WHERE user_id = ?
                """,
                (1 if record_login else 0, 1 if email_verified else 0, auth_provider, user["user_id"]),
            )
            conn.commit()
            cur.execute("SELECT * FROM users WHERE user_id = ?", (user["user_id"],))
            refreshed = dict(cur.fetchone())
            refreshed.pop("password_hash", None)
            if record_login:
                log_audit_event(refreshed["user_id"], "AUTH_SUCCESS", "users", refreshed["user_id"], f"Supabase ({auth_provider}) login for {refreshed['email']}", client_ip, severity="INFO")
            return refreshed

        # 2. Safe email-based linking (only when email is verified and not already bound to another Supabase ID)
        cur.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (norm_email,))
        email_row = cur.fetchone()
        if email_row:
            existing = dict(email_row)
            if existing.get("role") == "admin":
                log_audit_event(existing["user_id"], "AUTH_BLOCKED", "users", existing["user_id"], "Blocked OAuth linking to admin account", client_ip, severity="CRITICAL")
                return {"error": "ADMIN_OAUTH_BLOCKED", "message": "Administrator accounts cannot be accessed via Google or Supabase OAuth."}
            if existing.get("status") == "suspended":
                return {"error": "ACCOUNT_SUSPENDED", "message": "This account is suspended. Contact an administrator."}
            if not email_verified:
                if existing.get("supabase_user_id") and existing["supabase_user_id"] != sub:
                    log_audit_event(existing["user_id"], "AUTH_CONFLICT", "users", existing["user_id"], "Conflicting unverified supabase_user_id rejected", client_ip, severity="WARNING")
                    return {"error": "LINK_CONFLICT", "message": "This email is already linked to a different external identity."}
                return {"error": "UNVERIFIED_EMAIL_LINK_BLOCKED", "message": "Email must be verified before linking to an existing DoseWeave account."}

            old_sub = existing.get("supabase_user_id")
            cur.execute(
                """
                UPDATE users
                SET supabase_user_id = ?,
                    auth_provider = ?,
                    email_verified = 1,
                    last_login = CURRENT_TIMESTAMP,
                    failed_login_attempts = 0
                WHERE user_id = ?
                """,
                (sub, auth_provider, existing["user_id"]),
            )
            conn.commit()
            cur.execute("SELECT * FROM users WHERE user_id = ?", (existing["user_id"],))
            linked = dict(cur.fetchone())
            linked.pop("password_hash", None)
            audit_act = "AUTH_RELINKED" if (old_sub and old_sub != sub) else "AUTH_LINKED"
            log_audit_event(linked["user_id"], audit_act, "users", linked["user_id"], f"Linked Supabase ({auth_provider}) ID to existing account {norm_email}", client_ip, severity="INFO")
            return linked

        # 3. Create new regular patient user (never admin) only when sign-up is permitted
        if not allow_create:
            log_audit_event(None, "AUTH_FAILURE", "users", None, f"Google Sign-In rejected for unregistered email: {norm_email}", client_ip, severity="WARNING")
            return {
                "error": "ACCOUNT_NOT_FOUND",
                "message": "No account found. Please sign up with Google before signing in.",
            }

        placeholder_hash = hash_password(os.urandom(32).hex())
        cur.execute(
            """
            INSERT INTO users (full_name, email, password_hash, role, status, is_verified, password_algo, email_verified, supabase_user_id, auth_provider, last_login)
            VALUES (?, ?, ?, 'patient', 'active', 1, ?, ?, ?, ?, CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END)
            """,
            (
                clean_name,
                norm_email,
                placeholder_hash,
                f"supabase_{auth_provider}",
                1 if email_verified else 0,
                sub,
                auth_provider,
                1 if record_login else 0,
            ),
        )
        new_uid = cur.lastrowid
        conn.commit()
        cur.execute("SELECT * FROM users WHERE user_id = ?", (new_uid,))
        created = dict(cur.fetchone())
        created.pop("password_hash", None)
        log_audit_event(new_uid, "USER_REGISTERED", "users", new_uid, f"Registered new patient via Supabase ({auth_provider}): {norm_email}", client_ip, severity="INFO")
        return created
    except Exception as exc:
        logger.error(f"SQLite user synchronization failed for {norm_email}: {exc}")
        return {"error": "DB_SYNC_FAILED", "message": "Unable to synchronize account record. Please try again."}
    finally:
        conn.close()


def validate_active_user_session(user_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """Verifies at backend level that a session user exists in SQLite and is active."""
    if not user_id:
        return None
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT user_id, full_name, email, role, status, auth_provider, email_verified, timezone, last_login, created_at FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        u = dict(row)
        if u.get("status") != "active":
            return None
        return u
    finally:
        conn.close()


def sync_local_password_after_recovery(
    email: str,
    new_password: str,
    supabase_user_id: Optional[str] = None,
) -> Tuple[bool, str]:
    """Updates local Argon2id hash after verified Supabase password recovery for non-admin accounts."""
    norm_email = (email or "").strip().lower()
    if not norm_email:
        return False, "Email is required."
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id, role, supabase_user_id FROM users WHERE LOWER(email) = LOWER(?)", (norm_email,))
        row = cur.fetchone()
        if not row:
            return True, "No local record to update."
        if row["role"] == "admin":
            return False, "Administrator password cannot be modified through patient recovery."
        new_hash = hash_password(new_password)
        sub_to_set = supabase_user_id or row["supabase_user_id"]
        cur.execute(
            """
            UPDATE users
            SET password_hash = ?, password_algo = 'argon2id', failed_login_attempts = 0,
                supabase_user_id = COALESCE(supabase_user_id, ?)
            WHERE user_id = ?
            """,
            (new_hash, sub_to_set, row["user_id"]),
        )
        conn.commit()
        log_audit_event(row["user_id"], "PASSWORD_RESET_COMPLETED", "users", row["user_id"], f"Password reset synced for {norm_email}", severity="INFO")
        return True, "Local credentials synchronized."
    finally:
        conn.close()

# ----------------- User-Scoped Patient CRUD ----------------- #

def get_patient_by_user(user_id: int) -> Optional[Dict[str, Any]]:
    """Fetches the primary patient profile associated with a specific user."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM patients WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,))
        row = cur.fetchone()
        if not row:
            return None
        patient = dict(row)
        patient_id = patient["id"]
        cur.execute("SELECT condition_name FROM medical_conditions WHERE patient_id = ?", (patient_id,))
        patient["conditions"] = [r["condition_name"] for r in cur.fetchall()]
        cur.execute("SELECT allergen_name, allergen_type, severity FROM allergies WHERE patient_id = ?", (patient_id,))
        patient["allergies"] = [dict(r) for r in cur.fetchall()]
        return patient
    finally:
        conn.close()

def get_patient(patient_id: int) -> Optional[Dict[str, Any]]:
    """Fetches patient by primary key id."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM patients WHERE id = ?", (patient_id,))
        row = cur.fetchone()
        if not row:
            return None
        patient = dict(row)
        cur.execute("SELECT condition_name FROM medical_conditions WHERE patient_id = ?", (patient_id,))
        patient["conditions"] = [r["condition_name"] for r in cur.fetchall()]
        cur.execute("SELECT allergen_name, allergen_type, severity FROM allergies WHERE patient_id = ?", (patient_id,))
        patient["allergies"] = [dict(r) for r in cur.fetchall()]
        return patient
    finally:
        conn.close()

def _next_available_patient_id(cur) -> int:
    """Returns the smallest positive integer id >= 1 not currently in patients."""
    cur.execute("SELECT id FROM patients ORDER BY id ASC")
    expected = 1
    for row in cur.fetchall():
        pid = int(row[0])
        if pid > expected:
            return expected
        if pid == expected:
            expected += 1
    return expected


def save_complete_patient_data(
    user_id: int,
    patient_info: Dict[str, Any],
    conditions: List[str],
    allergies: List[Dict[str, str]],
    medications: List[Dict[str, Any]],
    foods: List[Dict[str, Any]],
    symptoms: List[Dict[str, Any]]
) -> int:
    """
    Saves complete patient data linked to user_id:
    Creates or updates patient profile, medical conditions, allergies,
    active medications, food tracking, and symptoms in a single transaction.
    """
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        # Check if patient exists for user
        cur.execute("SELECT id FROM patients WHERE user_id = ? LIMIT 1", (user_id,))
        row = cur.fetchone()

        if row:
            patient_id = row["id"]
            cur.execute("""
                UPDATE patients
                SET name = ?, age = ?, gender = ?, weight = ?, height = ?, blood_group = ?,
                    kidney_condition = ?, liver_condition = ?, pregnancy_status = ?, lab_notes = ?,
                    alcohol_use = ?, smoking_status = ?, supplements = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                patient_info.get("name", "Patient"),
                patient_info.get("age", 30),
                patient_info.get("gender", "Male"),
                patient_info.get("weight", 70.0),
                patient_info.get("height", 170.0),
                patient_info.get("blood_group", "Unknown"),
                patient_info.get("kidney_condition", "Unknown"),
                patient_info.get("liver_condition", "Unknown"),
                patient_info.get("pregnancy_status", "Not applicable"),
                patient_info.get("lab_notes", ""),
                patient_info.get("alcohol_use", "Unknown"),
                patient_info.get("smoking_status", "Unknown"),
                patient_info.get("supplements", ""),
                patient_id
            ))
        else:
            next_pid = _next_available_patient_id(cur)
            cur.execute("""
                INSERT INTO patients (
                    id, user_id, name, age, gender, weight, height, blood_group,
                    kidney_condition, liver_condition, pregnancy_status, lab_notes,
                    alcohol_use, smoking_status, supplements
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                next_pid,
                user_id,
                patient_info.get("name", "Patient"),
                patient_info.get("age", 30),
                patient_info.get("gender", "Male"),
                patient_info.get("weight", 70.0),
                patient_info.get("height", 170.0),
                patient_info.get("blood_group", "Unknown"),
                patient_info.get("kidney_condition", "Unknown"),
                patient_info.get("liver_condition", "Unknown"),
                patient_info.get("pregnancy_status", "Not applicable"),
                patient_info.get("lab_notes", ""),
                patient_info.get("alcohol_use", "Unknown"),
                patient_info.get("smoking_status", "Unknown"),
                patient_info.get("supplements", ""),
            ))
            patient_id = cur.lastrowid

        # Update Conditions
        cur.execute("DELETE FROM medical_conditions WHERE patient_id = ?", (patient_id,))
        for cond in conditions:
            if cond and cond.strip():
                cur.execute("INSERT INTO medical_conditions (patient_id, condition_name) VALUES (?, ?)", (patient_id, cond.strip()))

        # Update Allergies
        cur.execute("DELETE FROM allergies WHERE patient_id = ?", (patient_id,))
        for alg in allergies:
            name = alg.get("name", "").strip()
            if name:
                cur.execute("""
                    INSERT INTO allergies (patient_id, allergen_name, allergen_type, severity)
                    VALUES (?, ?, ?, ?)
                """, (patient_id, name, alg.get("type", "Medicine"), alg.get("severity", "Moderate")))

        # Update Medications
        cur.execute("DELETE FROM medications WHERE patient_id = ?", (patient_id,))
        for med in medications:
            m_name = med.get("medicine_name", "").strip()
            if m_name:
                cur.execute("""
                    INSERT INTO medications (
                        patient_id, medicine_name, generic_name, brand_name, active_ingredient,
                        rxcui, verification_status, strength, prescribed_dosage,
                        actual_dosage, number_of_tablets, route, frequency, time_taken, duration,
                        start_date, food_timing, reason, expiry_date, relationship, is_active
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """, (
                    patient_id,
                    m_name,
                    med.get("generic_name", m_name).strip(),
                    (med.get("brand_name") or "").strip(),
                    (med.get("active_ingredient") or med.get("generic_name") or m_name).strip(),
                    med.get("rxcui"),
                    med.get("verification_status", "Unverified"),
                    med.get("strength", "").strip(),
                    med.get("prescribed_dosage", "").strip(),
                    med.get("actual_dosage", "").strip(),
                    float(med.get("number_of_tablets", 1.0)),
                    med.get("route", "Oral"),
                    med.get("frequency", "Once daily").strip(),
                    med.get("time_taken", "Morning"),
                    med.get("duration", "Ongoing"),
                    med.get("start_date", ""),
                    med.get("food_timing", "Independent"),
                    med.get("reason", "").strip(),
                    med.get("expiry_date", ""),
                    med.get("relationship", "Prescribed")
                ))

        # Update Foods
        cur.execute("DELETE FROM food_entries WHERE patient_id = ?", (patient_id,))
        for food in foods:
            f_name = food.get("food_name", "").strip()
            if f_name:
                cur.execute("""
                    INSERT INTO food_entries (patient_id, food_name, category, quantity, time_consumed, relationship_to_med)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    patient_id,
                    f_name,
                    food.get("category", "General Food"),
                    food.get("quantity", "Standard"),
                    food.get("time_consumed", "With Meals"),
                    food.get("relationship_to_med", "With Medication")
                ))

        # Update Symptoms
        cur.execute("DELETE FROM symptoms WHERE patient_id = ?", (patient_id,))
        for sym in symptoms:
            s_name = sym.get("symptom_name", "").strip()
            if s_name:
                cur.execute("""
                    INSERT INTO symptoms (
                        patient_id, symptom_name, severity, time_started,
                        duration, frequency, onset, progression, associated_symptoms, notes
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    patient_id,
                    s_name,
                    sym.get("severity", "Mild"),
                    sym.get("time_started", sym.get("onset", "Recent")),
                    sym.get("duration", ""),
                    sym.get("frequency", ""),
                    sym.get("onset", ""),
                    sym.get("progression", ""),
                    sym.get("associated_symptoms", ""),
                    sym.get("notes", ""),
                ))

        # Invalidate previous risk assessments so outdated results are never shown as current
        cur.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (patient_id,))

        conn.commit()
        logger.info(f"Saved complete patient data for user {user_id}, patient {patient_id}")
        return patient_id
    except Exception as e:
        logger.error(f"Error saving complete patient data: {e}")
        conn.rollback()
        raise e
    finally:
        conn.close()

# ----------------- Medications / Foods / Symptoms Retrieval ----------------- #

def get_patient_medications(patient_id: int, active_only: bool = True) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        query = "SELECT * FROM medications WHERE patient_id = ?"
        if active_only:
            query += " AND is_active = 1"
        query += " ORDER BY id DESC"
        cur.execute(query, (patient_id,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def get_patient_foods(patient_id: int) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM food_entries WHERE patient_id = ? ORDER BY id DESC", (patient_id,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def get_patient_symptoms(patient_id: int) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM symptoms WHERE patient_id = ? ORDER BY id DESC", (patient_id,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def get_patient_conditions(patient_id: int) -> List[str]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT condition_name FROM medical_conditions WHERE patient_id = ?", (patient_id,))
        return [r["condition_name"] for r in cur.fetchall()]
    finally:
        conn.close()

def get_patient_allergies(patient_id: int) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT allergen_name, allergen_type, severity FROM allergies WHERE patient_id = ?", (patient_id,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def get_patient_assessments(patient_id: int) -> List[Dict[str, Any]]:
    return get_assessment_history(patient_id)

def create_patient(
    name: str,
    age: int,
    gender: str,
    weight: float,
    height: float,
    blood_group: str = "Unknown",
    conditions: Optional[List[str]] = None,
    allergies: Optional[List[Dict[str, Any]]] = None,
    user_id: int = 1
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        next_pid = _next_available_patient_id(cur)
        cur.execute("""
            INSERT INTO patients (id, user_id, name, age, gender, weight, height, blood_group)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (next_pid, user_id, name, age, gender, weight, height, blood_group))
        patient_id = next_pid

        if conditions:
            for c in conditions:
                cur.execute("INSERT INTO medical_conditions (patient_id, condition_name) VALUES (?, ?)", (patient_id, c))

        if allergies:
            for a in allergies:
                cur.execute("""
                    INSERT INTO allergies (patient_id, allergen_name, allergen_type, severity)
                    VALUES (?, ?, ?, ?)
                """, (patient_id, a.get("name") or a.get("allergen_name", ""), a.get("type") or a.get("allergen_type", "Medicine"), a.get("severity", "Moderate")))

        conn.commit()
        return patient_id
    finally:
        conn.close()

def add_medication(patient_id: int, med_data: Dict[str, Any]) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO medications (
                patient_id, medicine_name, generic_name, brand_name, active_ingredient,
                rxcui, verification_status, intake_method, original_input,
                recognition_model_version, verification_evidence, med_status,
                strength, prescribed_dosage, actual_dosage, number_of_tablets,
                route, frequency, food_timing, duration, start_date, end_date,
                instructions, reason, relationship, is_active, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
        """, (
            patient_id,
            med_data.get("medicine_name", ""),
            med_data.get("generic_name", ""),
            med_data.get("brand_name", ""),
            med_data.get("active_ingredient", med_data.get("generic_name", "")),
            med_data.get("rxcui"),
            med_data.get("verification_status", "Unverified"),
            med_data.get("intake_method", "Manual"),
            med_data.get("original_input", med_data.get("medicine_name", "")),
            med_data.get("recognition_model_version", ""),
            med_data.get("verification_evidence", ""),
            med_data.get("med_status", "confirmed"),
            med_data.get("strength", ""),
            med_data.get("prescribed_dosage", ""),
            med_data.get("actual_dosage", ""),
            float(med_data.get("number_of_tablets", 1.0)),
            med_data.get("route", "Oral"),
            med_data.get("frequency", ""),
            med_data.get("food_timing", "Independent"),
            med_data.get("duration", ""),
            med_data.get("start_date", ""),
            med_data.get("end_date", ""),
            med_data.get("instructions", ""),
            med_data.get("reason", ""),
            med_data.get("relationship", "Prescribed")
        ))
        med_id = cur.lastrowid
        cur.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (patient_id,))
        conn.commit()
        return med_id
    finally:
        conn.close()


def get_medications_for_user(user_id: int, include_archived: bool = False) -> List[Dict[str, Any]]:
    """Retrieves medications strictly scoped to the authenticated user_id."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        q = """
            SELECT m.* FROM medications m
            JOIN patients p ON m.patient_id = p.id
            WHERE p.user_id = ?
        """
        if not include_archived:
            q += " AND m.is_active = 1"
        q += " ORDER BY m.id DESC"
        cur.execute(q, (user_id,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def archive_medication_for_user(med_id: int, user_id: int) -> bool:
    """Archives a medication only if it belongs to the authenticated user_id."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT m.patient_id FROM medications m
            JOIN patients p ON m.patient_id = p.id
            WHERE m.id = ? AND p.user_id = ?
        """, (med_id, user_id))
        row = cur.fetchone()
        if not row:
            return False
        cur.execute("UPDATE medications SET is_active = 0, med_status = 'archived', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (med_id,))
        cur.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (row["patient_id"],))
        conn.commit()
        return True
    finally:
        conn.close()

def get_all_patients() -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM patients ORDER BY id DESC")
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

# ----------------- Risk Assessment & History CRUD ----------------- #

def mark_assessments_outdated(patient_id: int) -> None:
    """Marks all previous assessments for a patient as outdated while preserving history."""
    conn = get_db_connection()
    try:
        conn.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (patient_id,))
        conn.commit()
    finally:
        conn.close()


def save_risk_assessment(
    patient_id: int,
    risk_level: str,
    risk_score: Optional[float],
    model_confidence: Optional[float],
    top_factors: List[Any],
    raw_features: Dict[str, Any],
    emergency_flag: int,
    interactions: List[Dict[str, Any]],
    recommendations: List[Dict[str, Any]],
    model_version: str = "2.0.0-noncircular",
    dataset_versions: Optional[Dict[str, Any]] = None,
    clinical_analysis: Optional[Dict[str, Any]] = None,
    patient_snapshot: Optional[Dict[str, Any]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    unresolved: Optional[List[str]] = None,
    overall_concern: Optional[str] = None,
    completeness_pct: Optional[float] = None,
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        # Preserve history, mark prior current assessments as outdated
        cur.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (patient_id,))

        cur.execute("""
            INSERT INTO risk_assessments (
                patient_id, risk_level, risk_score, model_confidence,
                top_factors_json, raw_features_json, emergency_flag,
                status, model_version, dataset_versions_json,
                clinical_analysis_json, patient_snapshot_json,
                evidence_json, unresolved_json, overall_concern, completeness_pct
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'current', ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            patient_id,
            risk_level,
            risk_score if risk_score is not None else 0.0,
            model_confidence if model_confidence is not None else 0.0,
            json.dumps(top_factors),
            json.dumps(raw_features),
            emergency_flag,
            model_version,
            json.dumps(dataset_versions or {}),
            json.dumps(clinical_analysis or {}, default=str),
            json.dumps(patient_snapshot or {}, default=str),
            json.dumps(evidence or [], default=str),
            json.dumps(unresolved or []),
            overall_concern or risk_level,
            completeness_pct,
        ))
        assessment_id = cur.lastrowid

        for item in interactions:
            cur.execute("""
                INSERT INTO interaction_results (
                    assessment_id, patient_id, interaction_type, item1, item2, severity, description
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                assessment_id, patient_id, item.get("type", "Drug-Drug"),
                item.get("item1", ""), item.get("item2", ""), item.get("severity", "Moderate"),
                item.get("description", "")
            ))

        for rec in recommendations:
            cur.execute("""
                INSERT INTO recommendations (
                    assessment_id, patient_id, category, recommendation_text, priority
                ) VALUES (?, ?, ?, ?, ?)
            """, (
                assessment_id, patient_id, rec.get("category", "WHAT TO REVIEW"),
                rec.get("text", ""), rec.get("priority", "Standard")
            ))

        conn.commit()
        return assessment_id
    finally:
        conn.close()

def get_assessment_history(patient_id: Optional[int] = None) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        if patient_id:
            cur.execute("""
                SELECT r.*, p.name as patient_name
                FROM risk_assessments r
                JOIN patients p ON r.patient_id = p.id
                WHERE r.patient_id = ?
                ORDER BY r.created_at DESC, r.id DESC
            """, (patient_id,))
        else:
            cur.execute("""
                SELECT r.*, p.name as patient_name
                FROM risk_assessments r
                JOIN patients p ON r.patient_id = p.id
                ORDER BY r.created_at DESC, r.id DESC
            """)
        rows = cur.fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["top_factors"] = json.loads(d["top_factors_json"]) if d.get("top_factors_json") else []
            d["raw_features"] = json.loads(d["raw_features_json"]) if d.get("raw_features_json") else {}
            d["clinical_analysis"] = json.loads(d["clinical_analysis_json"]) if d.get("clinical_analysis_json") else {}
            d["patient_snapshot"] = json.loads(d["patient_snapshot_json"]) if d.get("patient_snapshot_json") else {}
            d["dataset_versions"] = json.loads(d["dataset_versions_json"]) if d.get("dataset_versions_json") else {}
            d["evidence"] = json.loads(d["evidence_json"]) if d.get("evidence_json") else []
            d["unresolved"] = json.loads(d["unresolved_json"]) if d.get("unresolved_json") else []
            results.append(d)
        return results
    finally:
        conn.close()

def get_patient_bundle(user_id: int) -> Dict[str, Any]:
    """
    Fetches the patient profile and all associated medications, foods, symptoms,
    assessment history, active schedule, doses, and reminder preferences in a single structured bundle,
    guaranteeing all lists are non-None.
    """
    patient = get_patient_by_user(user_id)
    if not patient:
        return {
            "patient": None,
            "patient_id": None,
            "medications": [],
            "foods": [],
            "symptoms": [],
            "history": [],
            "schedule": None,
            "doses": [],
            "reminder_preferences": get_reminder_preferences(user_id) if user_id else {}
        }
    patient_id = patient["id"]
    active_sched = get_active_schedule(patient_id)
    doses = get_scheduled_doses(schedule_id=active_sched["id"]) if active_sched else []
    return {
        "patient": patient,
        "patient_id": patient_id,
        "medications": get_patient_medications(patient_id, active_only=True) or [],
        "foods": get_patient_foods(patient_id) or [],
        "symptoms": get_patient_symptoms(patient_id) or [],
        "history": get_assessment_history(patient_id) or [],
        "schedule": active_sched,
        "doses": doses,
        "reminder_preferences": get_reminder_preferences(user_id)
    }

# ----------------- Patient Routine & Preferences ----------------- #

def update_patient_routine(
    patient_id: int,
    wakeup_time: str = "07:00",
    bedtime: str = "22:00",
    breakfast_time: str = "08:00",
    lunch_time: str = "13:00",
    dinner_time: str = "20:00",
    timezone: str = "UTC"
) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            UPDATE patients
            SET wakeup_time = ?, bedtime = ?, breakfast_time = ?, lunch_time = ?, dinner_time = ?, timezone = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (wakeup_time, bedtime, breakfast_time, lunch_time, dinner_time, timezone, patient_id))
        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Error updating patient routine: {e}")
        return False
    finally:
        conn.close()

def update_medication(med_id: int, med_data: Dict[str, Any]) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM medications WHERE id = ?", (med_id,))
        m_row = cur.fetchone()
        if not m_row:
            return False
        cur_m = dict(m_row)
        merged_freq = med_data.get("frequency", cur_m.get("frequency") or "")
        merged_dose = med_data.get("prescribed_dosage", cur_m.get("prescribed_dosage") or "")
        default_status = "confirmed" if str(merged_freq).strip() else (cur_m.get("med_status") or "draft")
        cur.execute("""
            UPDATE medications
            SET medicine_name = ?, generic_name = ?, brand_name = ?, active_ingredient = ?,
                rxcui = ?, verification_status = ?, med_status = ?,
                strength = ?, prescribed_dosage = ?, actual_dosage = ?,
                number_of_tablets = ?, dosage_unit = ?, route = ?,
                frequency = ?, time_taken = ?, duration = ?, start_date = ?, end_date = ?,
                food_timing = ?, is_prn = ?, instructions = ?, reason = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            med_data.get("medicine_name", cur_m.get("medicine_name") or ""),
            med_data.get("generic_name", cur_m.get("generic_name") or ""),
            med_data.get("brand_name", cur_m.get("brand_name") or ""),
            med_data.get("active_ingredient", cur_m.get("active_ingredient") or cur_m.get("generic_name") or ""),
            med_data.get("rxcui", cur_m.get("rxcui")),
            med_data.get("verification_status", cur_m.get("verification_status") or "Unverified"),
            med_data.get("med_status", default_status),
            med_data.get("strength", cur_m.get("strength") or ""),
            merged_dose,
            med_data.get("actual_dosage", cur_m.get("actual_dosage") or merged_dose or ""),
            float(med_data.get("number_of_tablets", cur_m.get("number_of_tablets") or 1.0)),
            med_data.get("dosage_unit", cur_m.get("dosage_unit") or "mg"),
            med_data.get("route", cur_m.get("route") or "Oral"),
            merged_freq,
            med_data.get("time_taken", cur_m.get("time_taken")),
            med_data.get("duration", cur_m.get("duration") or ""),
            med_data.get("start_date", cur_m.get("start_date")),
            med_data.get("end_date", cur_m.get("end_date")),
            med_data.get("food_timing", cur_m.get("food_timing") or "Independent"),
            1 if med_data.get("is_prn", cur_m.get("is_prn")) else 0,
            med_data.get("instructions", cur_m.get("instructions") or ""),
            med_data.get("reason", cur_m.get("reason") or ""),
            med_id
        ))
        cur.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (cur_m["patient_id"],))
        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Error updating medication {med_id}: {e}")
        return False
    finally:
        conn.close()

def delete_medication(med_id: int) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT patient_id FROM medications WHERE id = ?", (med_id,))
        m_row = cur.fetchone()
        cur.execute("DELETE FROM medications WHERE id = ?", (med_id,))
        if m_row:
            cur.execute("UPDATE risk_assessments SET status = 'outdated' WHERE patient_id = ?", (m_row["patient_id"],))
        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Error deleting medication {med_id}: {e}")
        return False
    finally:
        conn.close()

# ----------------- Medication Schedules & Doses ----------------- #

def _compute_utc_timestamp_iso(date_str: str, time_str: str, tz_name: str = "UTC") -> str:
    """Converts local date ('YYYY-MM-DD') and time ('HH:MM') in tz_name to canonical UTC ISO string."""
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name or "UTC")
    except Exception:
        tz = _dt.timezone.utc
    try:
        d_part = _dt.date.fromisoformat(str(date_str)[:10])
        hh, mm = [int(x) for x in str(time_str or "08:00").split(":")[:2]]
        local_dt = _dt.datetime(d_part.year, d_part.month, d_part.day, hh, mm, tzinfo=tz)
        utc_dt = local_dt.astimezone(_dt.timezone.utc)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return f"{date_str}T{time_str or '08:00'}:00Z"


def _expand_dated_doses(
    doses: List[Dict[str, Any]],
    tz_name: str = "UTC",
    horizon_days: int = 1,
    base_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Expands template doses into dated occurrences over [base_date, base_date + horizon_days - 1]
    unless doses already specify scheduled_date. Skips PRN-only items without fixed timing.
    """
    import datetime as _dt
    if not doses:
        return []
    if all(d.get("scheduled_date") for d in doses):
        out = []
        for d in doses:
            item = dict(d)
            item["timezone"] = item.get("timezone") or tz_name or "UTC"
            if not item.get("scheduled_timestamp_utc"):
                item["scheduled_timestamp_utc"] = _compute_utc_timestamp_iso(
                    item["scheduled_date"], item.get("scheduled_time", "08:00"), item["timezone"]
                )
            out.append(item)
        return out

    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name or "UTC")
    except Exception:
        tz = _dt.timezone.utc

    start_day = _dt.date.fromisoformat(str(base_date)[:10]) if base_date else _dt.datetime.now(tz).date()
    expanded = []
    for offset in range(max(1, int(horizon_days))):
        day_obj = start_day + _dt.timedelta(days=offset)
        day_str = day_obj.isoformat()
        for d in doses:
            if d.get("is_prn"):
                continue
            s_date = d.get("start_date")
            e_date = d.get("end_date")
            if s_date:
                try:
                    if day_obj < _dt.date.fromisoformat(str(s_date)[:10]):
                        continue
                except Exception:
                    pass
            if e_date:
                try:
                    if day_obj > _dt.date.fromisoformat(str(e_date)[:10]):
                        continue
                except Exception:
                    pass
            item = dict(d)
            item["scheduled_date"] = d.get("scheduled_date") or day_str
            item["timezone"] = item.get("timezone") or tz_name or "UTC"
            item["scheduled_timestamp_utc"] = _compute_utc_timestamp_iso(
                item["scheduled_date"], item.get("scheduled_time", "08:00"), item["timezone"]
            )
            expanded.append(item)
    return expanded


def create_or_update_schedule(
    patient_id: int,
    user_id: int,
    schedule_name: str,
    status: str,
    schedule_data_json: str,
    conflict_warnings_json: str,
    doses: List[Dict[str, Any]],
    horizon_days: int = 1,
    base_date: Optional[str] = None,
) -> int:
    # Enforce safety barrier: block activation if serious unresolved conflicts or blocked outcome exist
    if status in ("active", "confirmed"):
        if conflict_warnings_json:
            try:
                conflicts = json.loads(conflict_warnings_json) if isinstance(conflict_warnings_json, str) else conflict_warnings_json
                if isinstance(conflicts, list):
                    for c in conflicts:
                        if not isinstance(c, dict):
                            continue
                        cls = c.get("classification", "")
                        sev = str(c.get("severity", "")).lower()
                        # Allow TIME_RESOLVABLE rules that were satisfied; block CONTRAINDICATED / NON_TIME_RESOLVABLE / Major / Critical
                        if cls in ("CONTRAINDICATED", "NON_TIME_RESOLVABLE") or (cls != "TIME_RESOLVABLE" and sev in ("major", "critical")):
                            raise ValueError("Cannot activate or confirm a schedule containing unresolved serious clinical conflicts.")
            except ValueError:
                raise
            except Exception:
                pass
        if schedule_data_json:
            try:
                sdata = json.loads(schedule_data_json) if isinstance(schedule_data_json, str) else schedule_data_json
                if isinstance(sdata, dict):
                    if sdata.get("auto_activate_allowed") is False or sdata.get("outcome") in ("CLINICAL_REVIEW_REQUIRED", "PARTIALLY_SCHEDULABLE", "INSUFFICIENT_INFORMATION"):
                        raise ValueError("Cannot activate schedule: clinical review or additional information is required first.")
            except ValueError:
                raise
            except Exception:
                pass

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT timezone FROM patients WHERE id = ?", (patient_id,))
        prow = cur.fetchone()
        tz_name = (prow["timezone"] if prow and prow["timezone"] else None) or "UTC"

        cur.execute("""
            SELECT id, COALESCE(version, 1) AS version FROM medication_schedules
            WHERE patient_id = ? AND status IN ('active', 'proposed', 'confirmed', 'reassessment_required')
            ORDER BY id DESC LIMIT 1
        """, (patient_id,))
        row = cur.fetchone()
        if row:
            schedule_id = row["id"]
            new_version = int(row["version"] or 1) + 1
            cur.execute("""
                UPDATE medication_schedules
                SET schedule_name = ?, status = ?, version = ?, needs_reassessment = 0,
                    schedule_data_json = ?, conflict_warnings_json = ?,
                    confirmed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (schedule_name, status, new_version, schedule_data_json, conflict_warnings_json, schedule_id))

            # Cancel obsolete pending/snoozed/retry reminders for this schedule
            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', error_message = 'Superseded by schedule update'
                WHERE schedule_id = ? AND delivery_status IN ('pending', 'due', 'snoozed', 'retry_scheduled')
            """, (schedule_id,))

            # Preserve completed ('taken', 'missed') dose occurrences; remove only pending ('scheduled', 'snoozed')
            cur.execute("""
                DELETE FROM scheduled_doses
                WHERE schedule_id = ? AND status IN ('scheduled', 'snoozed')
            """, (schedule_id,))
        else:
            new_version = 1
            cur.execute("""
                INSERT INTO medication_schedules (
                    patient_id, user_id, schedule_name, status, version, needs_reassessment,
                    schedule_data_json, conflict_warnings_json, confirmed_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, 0, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """, (patient_id, user_id, schedule_name, status, schedule_data_json, conflict_warnings_json))
            schedule_id = cur.lastrowid

        dated_doses = _expand_dated_doses(doses, tz_name=tz_name, horizon_days=horizon_days, base_date=base_date)

        # Avoid duplicating an already-completed dose occurrence on the same date & time
        cur.execute("""
            SELECT medicine_name, scheduled_date, scheduled_time
            FROM scheduled_doses
            WHERE schedule_id = ? AND status IN ('taken', 'missed')
        """, (schedule_id,))
        completed_keys = {
            (r["medicine_name"].lower(), str(r["scheduled_date"] or ""), str(r["scheduled_time"]))
            for r in cur.fetchall()
        }

        inserted_doses = []
        for d in dated_doses:
            d_key = (d.get("medicine_name", "").strip().lower(), str(d.get("scheduled_date") or ""), d.get("scheduled_time", "08:00").strip())
            if d_key in completed_keys:
                continue
            cur.execute("""
                INSERT INTO scheduled_doses (
                    schedule_id, schedule_version, patient_id, medication_id, medicine_name, dose_amount,
                    dose_unit, scheduled_time, scheduled_date, scheduled_timestamp_utc, timezone,
                    instructions, meal_relation, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                schedule_id,
                new_version,
                patient_id,
                d.get("medication_id"),
                d.get("medicine_name", "").strip(),
                d.get("dose_amount", "1 dose").strip(),
                d.get("dose_unit", "mg").strip(),
                d.get("scheduled_time", "08:00").strip(),
                d.get("scheduled_date"),
                d.get("scheduled_timestamp_utc"),
                d.get("timezone", tz_name),
                d.get("instructions", "").strip(),
                d.get("meal_relation", "With meal").strip(),
                d.get("status", "scheduled")
            ))
            inserted_doses.append((cur.lastrowid, d))

        # Automatically generate reminder events when schedule is active/confirmed
        if status in ("active", "confirmed") and inserted_doses:
            cur.execute("SELECT * FROM reminder_preferences WHERE user_id = ?", (user_id,))
            prow_pref = cur.fetchone()
            pref = dict(prow_pref) if prow_pref else {"in_app_enabled": 1, "email_enabled": 0, "reminder_lead_minutes": 0, "cat_medication_reminders": 1}
            lead_mins = int(pref.get("reminder_lead_minutes") or 0)
            cat_enabled = bool(pref.get("cat_medication_reminders", 1))
            if cat_enabled:
                import datetime as _dt
                cur.execute("SELECT COALESCE(email_verified, 0) AS email_verified FROM users WHERE user_id = ?", (user_id,))
                u_row = cur.fetchone()
                email_ok = bool(pref.get("email_enabled", 0)) and bool(u_row and u_row["email_verified"])
                channels = []
                if pref.get("in_app_enabled", 1):
                    channels.append("in_app")
                if email_ok:
                    channels.append("email")
                for dose_id, d in inserted_doses:
                    ts_utc = d.get("scheduled_timestamp_utc")
                    if not ts_utc:
                        continue
                    try:
                        dt_utc = _dt.datetime.fromisoformat(ts_utc.replace("Z", "+00:00"))
                        remind_dt = dt_utc - _dt.timedelta(minutes=lead_mins)
                        remind_iso = remind_dt.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    except Exception:
                        remind_iso = ts_utc
                    for ch in channels:
                        idem = f"dose:{dose_id}:v{new_version}:{ch}:due"
                        cur.execute("""
                            INSERT OR IGNORE INTO reminder_notifications (
                                scheduled_dose_id, schedule_id, schedule_version, user_id, patient_id,
                                channel, event_type, idempotency_key, scheduled_for, delivery_status
                            ) VALUES (?, ?, ?, ?, ?, ?, 'dose_due', ?, ?, 'pending')
                        """, (dose_id, schedule_id, new_version, user_id, patient_id, ch, idem, remind_iso))

        conn.commit()
        logger.info(f"Saved medication schedule {schedule_id} (v{new_version}) with {len(inserted_doses)} dated doses for patient {patient_id}")
        return schedule_id
    except Exception as e:
        logger.error(f"Error creating/updating schedule: {e}")
        conn.rollback()
        raise e
    finally:
        conn.close()

def get_active_schedule(patient_id: int) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT * FROM medication_schedules
            WHERE patient_id = ? AND status IN ('active', 'confirmed')
            ORDER BY id DESC LIMIT 1
        """, (patient_id,))
        row = cur.fetchone()
        if not row:
            cur.execute("""
                SELECT * FROM medication_schedules
                WHERE patient_id = ?
                ORDER BY id DESC LIMIT 1
            """, (patient_id,))
            row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def get_scheduled_doses(
    schedule_id: Optional[int] = None,
    patient_id: Optional[int] = None,
    date_str: Optional[str] = None
) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        clauses = ["status != 'cancelled'"]
        params: List[Any] = []
        if schedule_id is not None:
            clauses.append("schedule_id = ?")
            params.append(schedule_id)
        if patient_id is not None:
            clauses.append("patient_id = ?")
            params.append(patient_id)
        if date_str:
            clauses.append("(scheduled_date = ? OR scheduled_date IS NULL)")
            params.append(date_str)
        where_sql = " AND ".join(clauses)
        cur.execute(
            f"SELECT * FROM scheduled_doses WHERE {where_sql} ORDER BY COALESCE(scheduled_date, '') ASC, scheduled_time ASC",
            tuple(params),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if date_str and any(r.get("scheduled_date") == date_str for r in rows):
            rows = [r for r in rows if r.get("scheduled_date") == date_str]
        return rows
    finally:
        conn.close()

def update_dose_status(
    dose_id: int,
    status: str,
    notes: Optional[str] = None,
    patient_id: Optional[int] = None,
    snoozed_until: Optional[str] = None,
) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, patient_id, medicine_name, scheduled_time FROM scheduled_doses WHERE id = ?", (dose_id,))
        d_row = cur.fetchone()
        if not d_row:
            return False
        if patient_id is not None and int(d_row["patient_id"]) != int(patient_id):
            logger.warning(f"Ownership check blocked dose update: dose {dose_id} belongs to patient {d_row['patient_id']}, requested by {patient_id}")
            return False

        if status == "taken":
            cur.execute("""
                UPDATE scheduled_doses
                SET status = 'taken', taken_at = CURRENT_TIMESTAMP, snoozed_until = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (dose_id,))
            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', error_message = 'Dose marked as taken'
                WHERE scheduled_dose_id = ? AND delivery_status IN ('pending', 'due', 'snoozed', 'retry_scheduled')
            """, (dose_id,))
        elif status == "missed":
            cur.execute("""
                UPDATE scheduled_doses
                SET status = 'missed', snoozed_until = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (dose_id,))
            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', error_message = 'Dose marked as missed'
                WHERE scheduled_dose_id = ? AND delivery_status IN ('pending', 'due', 'snoozed', 'retry_scheduled')
            """, (dose_id,))
        elif status == "snoozed":
            cur.execute("""
                UPDATE scheduled_doses
                SET status = 'snoozed', snoozed_until = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (snoozed_until, dose_id))
            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', snoozed_until = ?, error_message = 'Superseded by patient snooze'
                WHERE scheduled_dose_id = ? AND delivery_status IN ('pending', 'due', 'retry_scheduled')
            """, (snoozed_until, dose_id))
        else:
            cur.execute("""
                UPDATE scheduled_doses
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (status, dose_id))

        cur.execute("""
            INSERT INTO medication_adherence (scheduled_dose_id, patient_id, medicine_name, scheduled_time, action, notes)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (dose_id, d_row["patient_id"], d_row["medicine_name"], d_row["scheduled_time"], status, notes or f"Dose marked as {status}"))

        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Error updating dose status: {e}")
        conn.rollback()
        return False
    finally:
        conn.close()

def record_adherence(dose_id: int, patient_id: int, medicine_name: str, scheduled_time: str, action: str, notes: Optional[str] = None) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO medication_adherence (scheduled_dose_id, patient_id, medicine_name, scheduled_time, action, notes)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (dose_id, patient_id, medicine_name, scheduled_time, action, notes))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()

def get_adherence_records(patient_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT * FROM medication_adherence
            WHERE patient_id = ?
            ORDER BY recorded_at DESC LIMIT ?
        """, (patient_id, limit))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def get_adherence_stats(patient_id: int, days: Optional[int] = None) -> Dict[str, Any]:
    """
    Computes medication adherence from persistent dated dose occurrences (excluding cancelled/skipped
    and future doses after current UTC timestamp), falling back to medication_adherence logs if no
    eligible scheduled doses exist yet.
    """
    import datetime as _dt
    now_utc = _dt.datetime.now(_dt.timezone.utc)
    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    cutoff_date = (now_utc - _dt.timedelta(days=days)).date().isoformat() if days else None

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        clauses = ["patient_id = ?", "status NOT IN ('cancelled', 'skipped')"]
        params: List[Any] = [patient_id]
        if cutoff_date:
            clauses.append("COALESCE(scheduled_date, date(created_at)) >= ?")
            params.append(cutoff_date)
        cur.execute(f"SELECT * FROM scheduled_doses WHERE {' AND '.join(clauses)}", tuple(params))
        dose_rows = [dict(r) for r in cur.fetchall()]

        eligible = []
        upcoming_count = 0
        for d in dose_rows:
            ts_utc = d.get("scheduled_timestamp_utc")
            st = d.get("status", "scheduled")
            if st in ("taken", "missed"):
                eligible.append(d)
            elif ts_utc and ts_utc <= now_iso:
                eligible.append(d)
            elif not ts_utc:
                eligible.append(d)
            else:
                upcoming_count += 1

        if eligible:
            taken = sum(1 for d in eligible if d.get("status") == "taken")
            missed = sum(1 for d in eligible if d.get("status") == "missed")
            snoozed = sum(1 for d in eligible if d.get("status") == "snoozed")
            overdue = sum(1 for d in eligible if d.get("status") == "scheduled")
            total = len(eligible)
            rate = round((taken / total * 100.0), 1) if total > 0 else 100.0
            by_med: Dict[str, Dict[str, int]] = {}
            for d in eligible:
                mname = d.get("medicine_name") or "Unknown"
                entry = by_med.setdefault(mname, {"total": 0, "taken": 0, "missed": 0, "overdue": 0})
                entry["total"] += 1
                if d.get("status") == "taken":
                    entry["taken"] += 1
                elif d.get("status") == "missed":
                    entry["missed"] += 1
                elif d.get("status") in ("scheduled", "snoozed"):
                    entry["overdue"] += 1
            return {
                "total": total,
                "taken": taken,
                "missed": missed,
                "snoozed": snoozed,
                "overdue": overdue,
                "upcoming": upcoming_count,
                "adherence_rate": rate,
                "by_medicine": by_med,
            }

        cur.execute("SELECT COUNT(*) FROM medication_adherence WHERE patient_id = ?", (patient_id,))
        total = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM medication_adherence WHERE patient_id = ? AND action = 'taken'", (patient_id,))
        taken = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM medication_adherence WHERE patient_id = ? AND action = 'missed'", (patient_id,))
        missed = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM medication_adherence WHERE patient_id = ? AND action = 'snoozed'", (patient_id,))
        snoozed = cur.fetchone()[0]
        rate = round((taken / total * 100.0), 1) if total > 0 else 100.0
        return {
            "total": total,
            "taken": taken,
            "missed": missed,
            "snoozed": snoozed,
            "overdue": 0,
            "upcoming": upcoming_count,
            "adherence_rate": rate,
            "by_medicine": {},
        }
    finally:
        conn.close()

# ----------------- Reminder Preferences & Notifications ----------------- #

def get_reminder_preferences(user_id: int) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM reminder_preferences WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        if row:
            return dict(row)
        # Default preferences
        cur.execute("""
            INSERT INTO reminder_preferences (user_id, in_app_enabled, email_enabled, browser_enabled, sound_enabled, reminder_lead_minutes)
            VALUES (?, 1, 0, 1, 1, 0)
        """, (user_id,))
        conn.commit()
        cur.execute("SELECT * FROM reminder_preferences WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        return dict(row) if row else {
            "user_id": user_id,
            "in_app_enabled": 1,
            "email_enabled": 0,
            "email_address": "",
            "browser_enabled": 1,
            "sound_enabled": 1,
            "reminder_lead_minutes": 0,
            "timezone": "UTC",
            "preferred_language": "en",
            "quiet_hours_enabled": 0,
            "quiet_hours_start": "22:00",
            "quiet_hours_end": "07:00",
            "reminder_frequency": "standard",
            "missed_dose_followup_enabled": 1,
            "default_snooze_minutes": 15,
            "email_privacy_mode": "private",
            "cat_medication_reminders": 1,
            "cat_clinical_alerts": 1,
            "cat_schedule_updates": 1,
            "cat_health_assessments": 1,
            "cat_refill_reminders": 1,
            "cat_account_notifications": 1,
        }
    finally:
        conn.close()

def save_reminder_preferences(
    user_id: int,
    in_app_enabled: bool,
    email_enabled: bool,
    email_address: str = "",
    browser_enabled: bool = True,
    sound_enabled: bool = True,
    reminder_lead_minutes: int = 0,
    timezone: str = "UTC",
    preferred_language: str = "en",
    quiet_hours_enabled: bool = False,
    quiet_hours_start: str = "22:00",
    quiet_hours_end: str = "07:00",
    reminder_frequency: str = "standard",
    missed_dose_followup_enabled: bool = True,
    daily_summary_enabled: bool = False,
    default_snooze_minutes: int = 15,
    email_privacy_mode: str = "private",
    cat_medication_reminders: bool = True,
    cat_clinical_alerts: bool = True,
    cat_schedule_updates: bool = True,
    cat_health_assessments: bool = True,
    cat_refill_reminders: bool = True,
    cat_account_notifications: bool = True,
) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO reminder_preferences (
                user_id, in_app_enabled, email_enabled, email_address,
                browser_enabled, sound_enabled, reminder_lead_minutes,
                timezone, preferred_language, quiet_hours_enabled, quiet_hours_start, quiet_hours_end,
                reminder_frequency, missed_dose_followup_enabled, daily_summary_enabled, default_snooze_minutes, email_privacy_mode,
                cat_medication_reminders, cat_clinical_alerts, cat_schedule_updates,
                cat_health_assessments, cat_refill_reminders, cat_account_notifications,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id) DO UPDATE SET
                in_app_enabled = excluded.in_app_enabled,
                email_enabled = excluded.email_enabled,
                email_address = excluded.email_address,
                browser_enabled = excluded.browser_enabled,
                sound_enabled = excluded.sound_enabled,
                reminder_lead_minutes = excluded.reminder_lead_minutes,
                timezone = excluded.timezone,
                preferred_language = excluded.preferred_language,
                quiet_hours_enabled = excluded.quiet_hours_enabled,
                quiet_hours_start = excluded.quiet_hours_start,
                quiet_hours_end = excluded.quiet_hours_end,
                reminder_frequency = excluded.reminder_frequency,
                missed_dose_followup_enabled = excluded.missed_dose_followup_enabled,
                daily_summary_enabled = excluded.daily_summary_enabled,
                default_snooze_minutes = excluded.default_snooze_minutes,
                email_privacy_mode = excluded.email_privacy_mode,
                cat_medication_reminders = excluded.cat_medication_reminders,
                cat_clinical_alerts = excluded.cat_clinical_alerts,
                cat_schedule_updates = excluded.cat_schedule_updates,
                cat_health_assessments = excluded.cat_health_assessments,
                cat_refill_reminders = excluded.cat_refill_reminders,
                cat_account_notifications = excluded.cat_account_notifications,
                updated_at = CURRENT_TIMESTAMP
        """, (
            user_id,
            1 if in_app_enabled else 0,
            1 if email_enabled else 0,
            (email_address or "").strip(),
            1 if browser_enabled else 0,
            1 if sound_enabled else 0,
            int(reminder_lead_minutes),
            (timezone or "UTC").strip(),
            (preferred_language or "en").strip(),
            1 if quiet_hours_enabled else 0,
            (quiet_hours_start or "22:00").strip(),
            (quiet_hours_end or "07:00").strip(),
            (reminder_frequency or "standard").strip(),
            1 if missed_dose_followup_enabled else 0,
            1 if daily_summary_enabled else 0,
            int(default_snooze_minutes),
            (email_privacy_mode or "private").strip(),
            1 if cat_medication_reminders else 0,
            1 if cat_clinical_alerts else 0,
            1 if cat_schedule_updates else 0,
            1 if cat_health_assessments else 0,
            1 if cat_refill_reminders else 0,
            1 if cat_account_notifications else 0,
        ))
        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Error saving reminder preferences: {e}")
        return False
    finally:
        conn.close()


def sync_pending_reminders_for_user(user_id: int) -> Dict[str, int]:
    """
    Synchronizes pending reminder_notifications for all future scheduled doses
    belonging to user_id when notification preferences (email_enabled, in_app_enabled,
    reminder_lead_minutes, cat_medication_reminders) change.
    """
    import datetime as _dt
    conn = get_db_connection()
    created = 0
    updated = 0
    cancelled = 0
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM reminder_preferences WHERE user_id = ?", (user_id,))
        prow = cur.fetchone()
        pref = dict(prow) if prow else {"in_app_enabled": 1, "email_enabled": 0, "reminder_lead_minutes": 0, "cat_medication_reminders": 1}
        cur.execute("SELECT COALESCE(email_verified, 0) AS email_verified FROM users WHERE user_id = ?", (user_id,))
        urow = cur.fetchone()
        email_verified = bool(urow and urow["email_verified"])

        cat_ok = bool(pref.get("cat_medication_reminders", 1))
        in_app_ok = cat_ok and bool(pref.get("in_app_enabled", 1))
        email_ok = cat_ok and bool(pref.get("email_enabled", 0)) and email_verified
        lead_mins = int(pref.get("reminder_lead_minutes") or 0)
        now_iso = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        if not in_app_ok:
            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', error_message = 'In-app reminders disabled by user preference'
                WHERE user_id = ? AND channel = 'in_app' AND delivery_status IN ('pending', 'due', 'retry_scheduled')
            """, (user_id,))
            cancelled += cur.rowcount

        if not email_ok:
            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', error_message = 'Email reminders disabled or email unverified'
                WHERE user_id = ? AND channel = 'email' AND delivery_status IN ('pending', 'due', 'retry_scheduled')
            """, (user_id,))
            cancelled += cur.rowcount

        cur.execute("""
            SELECT d.id, d.schedule_id, COALESCE(d.schedule_version, 1) AS schedule_version,
                   d.patient_id, d.scheduled_timestamp_utc
            FROM scheduled_doses d
            JOIN medication_schedules ms ON d.schedule_id = ms.id
            LEFT JOIN patients p ON d.patient_id = p.id
            WHERE COALESCE(ms.user_id, p.user_id) = ?
              AND ms.status IN ('active', 'confirmed')
              AND d.status = 'scheduled'
              AND d.scheduled_timestamp_utc IS NOT NULL
              AND d.scheduled_timestamp_utc >= ?
        """, (user_id, now_iso))
        future_doses = [dict(r) for r in cur.fetchall()]

        active_channels = []
        if in_app_ok:
            active_channels.append("in_app")
        if email_ok:
            active_channels.append("email")

        for d in future_doses:
            try:
                dt_utc = _dt.datetime.fromisoformat(str(d["scheduled_timestamp_utc"]).replace("Z", "+00:00"))
                remind_iso = (dt_utc - _dt.timedelta(minutes=lead_mins)).astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                remind_iso = str(d["scheduled_timestamp_utc"])

            for ch in active_channels:
                cur.execute("""
                    SELECT id, delivery_status FROM reminder_notifications
                    WHERE scheduled_dose_id = ? AND channel = ? AND event_type = 'dose_due'
                    ORDER BY id DESC LIMIT 1
                """, (d["id"], ch))
                existing = cur.fetchone()
                if existing and existing["delivery_status"] in ("pending", "due"):
                    cur.execute("UPDATE reminder_notifications SET scheduled_for = ? WHERE id = ?", (remind_iso, existing["id"]))
                    updated += cur.rowcount
                elif not existing:
                    idem = f"dose:{d['id']}:v{d['schedule_version']}:{ch}:due:lead{lead_mins}"
                    cur.execute("""
                        INSERT OR IGNORE INTO reminder_notifications (
                            scheduled_dose_id, schedule_id, schedule_version, user_id, patient_id,
                            channel, event_type, idempotency_key, scheduled_for, delivery_status
                        ) VALUES (?, ?, ?, ?, ?, ?, 'dose_due', ?, ?, 'pending')
                    """, (d["id"], d["schedule_id"], d["schedule_version"], user_id, d["patient_id"], ch, idem, remind_iso))
                    created += cur.rowcount

        conn.commit()
        return {"created": created, "updated": updated, "cancelled": cancelled}
    finally:
        conn.close()


def create_reminder_notification(
    scheduled_dose_id: int,
    user_id: int,
    patient_id: int,
    channel: str,
    scheduled_for: str,
    schedule_id: Optional[int] = None,
    schedule_version: int = 1,
    event_type: str = "dose_due",
    idempotency_key: Optional[str] = None,
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        idem = idempotency_key or f"dose:{scheduled_dose_id}:v{schedule_version}:{channel}:{event_type}:{scheduled_for}"
        cur.execute("""
            INSERT OR IGNORE INTO reminder_notifications (
                scheduled_dose_id, schedule_id, schedule_version, user_id, patient_id,
                channel, event_type, idempotency_key, scheduled_for, delivery_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
        """, (scheduled_dose_id, schedule_id, schedule_version, user_id, patient_id, channel, event_type, idem, scheduled_for))
        conn.commit()
        if cur.lastrowid:
            return cur.lastrowid
        cur.execute("SELECT id FROM reminder_notifications WHERE idempotency_key = ?", (idem,))
        row = cur.fetchone()
        return int(row["id"]) if row else 0
    finally:
        conn.close()

def get_due_notifications(now_utc_iso: Optional[str] = None) -> List[Dict[str, Any]]:
    import datetime as _dt
    cutoff = now_utc_iso or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT n.*, d.medicine_name, d.dose_amount, d.scheduled_time, d.scheduled_date,
                   d.instructions, d.meal_relation, d.status AS dose_status,
                   u.email AS user_email, COALESCE(u.email_verified, 0) AS email_verified
            FROM reminder_notifications n
            JOIN scheduled_doses d ON n.scheduled_dose_id = d.id
            JOIN users u ON n.user_id = u.user_id
            WHERE (
                (n.delivery_status IN ('pending', 'snoozed') AND n.scheduled_for <= ?)
                OR (n.delivery_status = 'retry_scheduled' AND COALESCE(n.next_retry_at, n.scheduled_for) <= ?)
            )
              AND d.status IN ('scheduled', 'snoozed')
            ORDER BY n.scheduled_for ASC
        """, (cutoff, cutoff))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def mark_notification_sent(notification_id: int, status: str = "sent") -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            UPDATE reminder_notifications
            SET delivery_status = ?, sent_at = CURRENT_TIMESTAMP, claimed_by = NULL
            WHERE id = ?
        """, (status, notification_id))
        conn.commit()
        return True
    finally:
        conn.close()

def mark_notification_failed(notification_id: int, error_message: str, retry_at_iso: Optional[str] = None) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        new_status = "retry_scheduled" if retry_at_iso else "failed"
        cur.execute("""
            UPDATE reminder_notifications
            SET delivery_status = ?, error_message = ?, next_retry_at = ?,
                attempt_count = COALESCE(attempt_count, 0) + 1, claimed_by = NULL
            WHERE id = ?
        """, (new_status, error_message, retry_at_iso, notification_id))
        conn.commit()
        return True
    finally:
        conn.close()

def get_user_notifications(user_id: int, limit: int = 30) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT n.*, d.medicine_name, d.dose_amount, d.scheduled_time
            FROM reminder_notifications n
            LEFT JOIN scheduled_doses d ON n.scheduled_dose_id = d.id
            WHERE n.user_id = ?
            ORDER BY n.created_at DESC LIMIT ?
        """, (user_id, limit))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def claim_due_reminder_notifications(
    worker_id: str,
    now_utc_iso: Optional[str] = None,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """
    Atomically claims currently due reminder events using BEGIN IMMEDIATE so multiple
    background workers cannot process the same reminder simultaneously.
    """
    import datetime as _dt
    cutoff = now_utc_iso or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_db_connection()
    try:
        conn.isolation_level = None
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("""
            SELECT n.id
            FROM reminder_notifications n
            LEFT JOIN scheduled_doses d ON n.scheduled_dose_id = d.id
            LEFT JOIN custom_reminders cr ON n.custom_reminder_id = cr.id
            WHERE (
                (n.delivery_status IN ('pending', 'snoozed') AND n.scheduled_for <= ?)
                OR (n.delivery_status = 'retry_scheduled' AND COALESCE(n.next_retry_at, n.scheduled_for) <= ?)
            )
              AND (
                (n.scheduled_dose_id IS NOT NULL AND d.status IN ('scheduled', 'snoozed'))
                OR (n.custom_reminder_id IS NOT NULL AND cr.status = 'scheduled')
              )
            ORDER BY n.scheduled_for ASC
            LIMIT ?
        """, (cutoff, cutoff, int(limit)))
        ids = [r["id"] for r in cur.fetchall()]
        if not ids:
            cur.execute("COMMIT")
            return []

        placeholders = ",".join(["?"] * len(ids))
        cur.execute(
            f"""
            UPDATE reminder_notifications
            SET delivery_status = 'processing', claimed_by = ?, claimed_at = CURRENT_TIMESTAMP
            WHERE id IN ({placeholders}) AND delivery_status IN ('pending', 'snoozed', 'retry_scheduled')
            """,
            (worker_id, *ids),
        )
        cur.execute(
            f"""
            SELECT n.*,
                   COALESCE(d.medicine_name, cr.medicine_name, cr.title) AS medicine_name,
                   d.dose_amount,
                   COALESCE(d.scheduled_time, cr.scheduled_time) AS scheduled_time,
                   COALESCE(d.scheduled_date, cr.scheduled_date) AS scheduled_date,
                   COALESCE(d.instructions, cr.message) AS instructions,
                   d.meal_relation,
                   d.status AS dose_status,
                   cr.title AS custom_title,
                   cr.message AS custom_message,
                   cr.timezone AS custom_timezone,
                   COALESCE(cr.include_message_in_email, 1) AS include_message_in_email,
                   u.email AS user_email, u.full_name AS user_name, COALESCE(u.email_verified, 0) AS email_verified
            FROM reminder_notifications n
            LEFT JOIN scheduled_doses d ON n.scheduled_dose_id = d.id
            LEFT JOIN custom_reminders cr ON n.custom_reminder_id = cr.id
            JOIN users u ON n.user_id = u.user_id
            WHERE n.id IN ({placeholders}) AND n.claimed_by = ? AND n.delivery_status = 'processing'
            ORDER BY n.scheduled_for ASC
            """,
            (*ids, worker_id),
        )
        claimed = [dict(r) for r in cur.fetchall()]
        cur.execute("COMMIT")
        return claimed
    except Exception as e:
        logger.error(f"Error claiming due reminders: {e}")
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return []
    finally:
        conn.close()


def _local_date_time_to_utc_iso(date_str: str, time_str: str, tz_name: str = "UTC") -> str:
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name or "UTC")
    except Exception:
        tz = _dt.timezone.utc
    d_part = _dt.date.fromisoformat(str(date_str).strip())
    t_parts = [int(x) for x in str(time_str).strip().split(":")[:2]]
    t_part = _dt.time(hour=t_parts[0], minute=t_parts[1])
    local_dt = _dt.datetime.combine(d_part, t_part, tzinfo=tz)
    return local_dt.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def create_custom_reminder(
    user_id: int,
    title: str,
    message: str,
    scheduled_date: str,
    scheduled_time: str,
    timezone: str = "UTC",
    repeat_rule: str = "once",
    channel: str = "both",
    patient_id: Optional[int] = None,
    medicine_name: Optional[str] = None,
    include_message_in_email: bool = True,
    lead_minutes: int = 0,
) -> List[int]:
    """
    Creates one or more dated custom reminders (single, daily, every_12h, weekly)
    for user_id, converts local date/time into canonical UTC timestamps, and enqueues
    reminder_notifications on the selected channels (in_app / email / both).
    """
    import datetime as _dt
    clean_title = (title or "").strip() or "Medication & Health Reminder"
    clean_msg = (message or "").strip() or "Please check your DoseWeave medication schedule."
    clean_tz = (timezone or "UTC").strip()
    norm_rule = (repeat_rule or "once").strip().lower()
    norm_ch = (channel or "both").strip().lower()
    if norm_ch not in ("in_app", "email", "both"):
        norm_ch = "both"

    try:
        from zoneinfo import ZoneInfo
        tz_obj = ZoneInfo(clean_tz)
    except Exception:
        tz_obj = _dt.timezone.utc
        clean_tz = "UTC"

    d_part = _dt.date.fromisoformat(str(scheduled_date).strip())
    t_parts = [int(x) for x in str(scheduled_time).strip().split(":")[:2]]
    start_local = _dt.datetime.combine(d_part, _dt.time(hour=t_parts[0], minute=t_parts[1]), tzinfo=tz_obj)

    if norm_rule == "daily":
        occ_locals = [start_local + _dt.timedelta(days=i) for i in range(7)]
    elif norm_rule == "every_12h":
        occ_locals = [start_local + _dt.timedelta(hours=12 * i) for i in range(14)]
    elif norm_rule == "weekly":
        occ_locals = [start_local + _dt.timedelta(weeks=i) for i in range(4)]
    else:
        occ_locals = [start_local]

    conn = get_db_connection()
    created_ids: List[int] = []
    try:
        cur = conn.cursor()
        cur.execute("SELECT email, COALESCE(email_verified, 0) AS email_verified FROM users WHERE user_id = ?", (user_id,))
        u_row = cur.fetchone()
        if not u_row:
            return []
        email_verified = bool(u_row["email_verified"])
        user_email = u_row["email"] or ""

        # Respect explicit email consent when creating an email custom reminder
        if norm_ch in ("email", "both") and email_verified:
            cur.execute(
                """
                INSERT INTO reminder_preferences (user_id, email_enabled, email_address, timezone, in_app_enabled)
                VALUES (?, 1, ?, ?, 1)
                ON CONFLICT(user_id) DO UPDATE SET
                    email_enabled = 1,
                    email_address = COALESCE(NULLIF(email_address, ''), excluded.email_address),
                    timezone = excluded.timezone,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, user_email, clean_tz),
            )

        channels_to_queue = []
        if norm_ch in ("in_app", "both"):
            channels_to_queue.append("in_app")
        if norm_ch in ("email", "both"):
            channels_to_queue.append("email")

        for occ_dt in occ_locals:
            occ_date = occ_dt.date().isoformat()
            occ_time = occ_dt.strftime("%H:%M")
            utc_dt = occ_dt.astimezone(_dt.timezone.utc)
            utc_iso = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            remind_iso = (utc_dt - _dt.timedelta(minutes=max(0, int(lead_minutes or 0)))).strftime("%Y-%m-%dT%H:%M:%SZ")

            cur.execute(
                """
                INSERT INTO custom_reminders (
                    user_id, patient_id, title, message, medicine_name,
                    scheduled_date, scheduled_time, timezone, scheduled_timestamp_utc,
                    repeat_rule, channel, include_message_in_email, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled')
                """,
                (
                    user_id,
                    patient_id,
                    clean_title,
                    clean_msg,
                    (medicine_name or "").strip() or None,
                    occ_date,
                    occ_time,
                    clean_tz,
                    utc_iso,
                    norm_rule,
                    norm_ch,
                    1 if include_message_in_email else 0,
                ),
            )
            cr_id = int(cur.lastrowid)
            created_ids.append(cr_id)

            for ch in channels_to_queue:
                idem = f"custom:{cr_id}:{ch}:{remind_iso}"
                cur.execute(
                    """
                    INSERT OR IGNORE INTO reminder_notifications (
                        custom_reminder_id, user_id, patient_id, channel, event_type,
                        idempotency_key, scheduled_for, delivery_status
                    ) VALUES (?, ?, ?, ?, 'custom_reminder', ?, ?, 'pending')
                    """,
                    (cr_id, user_id, patient_id or 0, ch, idem, remind_iso),
                )

        conn.commit()
        return created_ids
    finally:
        conn.close()


def get_custom_reminders(user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT cr.*,
                   (SELECT MAX(rn.delivery_status) FROM reminder_notifications rn WHERE rn.custom_reminder_id = cr.id AND rn.channel = 'email') AS email_delivery_status,
                   (SELECT MAX(rn.delivery_status) FROM reminder_notifications rn WHERE rn.custom_reminder_id = cr.id AND rn.channel = 'in_app') AS in_app_delivery_status,
                   (SELECT MAX(rn.error_message) FROM reminder_notifications rn WHERE rn.custom_reminder_id = cr.id AND rn.error_message IS NOT NULL) AS last_error
            FROM custom_reminders cr
            WHERE cr.user_id = ?
            ORDER BY cr.scheduled_timestamp_utc DESC, cr.id DESC
            LIMIT ?
            """,
            (user_id, int(limit)),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def cancel_custom_reminder(custom_reminder_id: int, user_id: int) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE custom_reminders SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
            (custom_reminder_id, user_id),
        )
        if cur.rowcount == 0:
            conn.commit()
            return False
        cur.execute(
            """
            UPDATE reminder_notifications
            SET delivery_status = 'cancelled', error_message = 'Cancelled by user'
            WHERE custom_reminder_id = ? AND user_id = ? AND delivery_status IN ('pending', 'due', 'snoozed', 'retry_scheduled')
            """,
            (custom_reminder_id, user_id),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def mark_custom_reminder_status(custom_reminder_id: int, status: str) -> None:
    conn = get_db_connection()
    try:
        conn.execute(
            "UPDATE custom_reminders SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, custom_reminder_id),
        )
        conn.commit()
    finally:
        conn.close()


def create_in_app_notification(
    user_id: int,
    patient_id: Optional[int],
    category: str,
    event_type: str,
    title: str,
    message: str,
    priority: str = "standard",
    action_page: Optional[str] = None,
    action_label: Optional[str] = None,
    related_medication_id: Optional[int] = None,
    related_schedule_id: Optional[int] = None,
    related_dose_id: Optional[int] = None,
    dedupe_key: Optional[str] = None,
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        if dedupe_key:
            cur.execute(
                """
                INSERT OR IGNORE INTO notifications (
                    user_id, patient_id, category, event_type, title, message, priority,
                    action_page, action_label, related_medication_id, related_schedule_id,
                    related_dose_id, dedupe_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id, patient_id, category, event_type, title, message, priority,
                    action_page, action_label, related_medication_id, related_schedule_id,
                    related_dose_id, dedupe_key,
                ),
            )
            conn.commit()
            if cur.lastrowid:
                return cur.lastrowid
            cur.execute("SELECT id FROM notifications WHERE user_id = ? AND dedupe_key = ?", (user_id, dedupe_key))
            row = cur.fetchone()
            return int(row["id"]) if row else 0

        cur.execute(
            """
            INSERT INTO notifications (
                user_id, patient_id, category, event_type, title, message, priority,
                action_page, action_label, related_medication_id, related_schedule_id, related_dose_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id, patient_id, category, event_type, title, message, priority,
                action_page, action_label, related_medication_id, related_schedule_id, related_dose_id,
            ),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_unread_notification_count(user_id: int) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0 AND is_archived = 0",
            (user_id,),
        )
        return int(cur.fetchone()[0])
    finally:
        conn.close()


def get_user_in_app_notifications(
    user_id: int,
    filter_mode: str = "all",
    category: Optional[str] = None,
    search_query: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = 30,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        clauses = ["n.user_id = ?"]
        params: List[Any] = [user_id]
        if filter_mode == "archived":
            clauses.append("n.is_archived = 1")
        else:
            clauses.append("n.is_archived = 0")
            if filter_mode == "unread":
                clauses.append("n.is_read = 0")
        if category and category != "all":
            clauses.append("n.category = ?")
            params.append(category)
        if search_query and search_query.strip():
            q = f"%{search_query.strip()}%"
            clauses.append("(n.title LIKE ? OR n.message LIKE ? OR COALESCE(d.medicine_name, '') LIKE ?)")
            params.extend([q, q, q])
        if date_from:
            clauses.append("date(n.created_at) >= date(?)")
            params.append(date_from)
        if date_to:
            clauses.append("date(n.created_at) <= date(?)")
            params.append(date_to)

        where_sql = " AND ".join(clauses)
        cur.execute(
            f"""
            SELECT n.*, d.medicine_name, d.dose_amount, d.scheduled_time, d.scheduled_date, d.status AS dose_status
            FROM notifications n
            LEFT JOIN scheduled_doses d ON n.related_dose_id = d.id
            WHERE {where_sql}
            ORDER BY n.created_at DESC, n.id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, int(limit), int(offset)),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def mark_in_app_notification_read(notification_id: int, user_id: int, is_read: bool = True) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        if is_read:
            cur.execute(
                "UPDATE notifications SET is_read = 1, read_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
                (notification_id, user_id),
            )
        else:
            cur.execute(
                "UPDATE notifications SET is_read = 0, read_at = NULL WHERE id = ? AND user_id = ?",
                (notification_id, user_id),
            )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def mark_all_in_app_notifications_read(user_id: int) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE notifications SET is_read = 1, read_at = CURRENT_TIMESTAMP WHERE user_id = ? AND is_read = 0 AND is_archived = 0",
            (user_id,),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def archive_in_app_notification(notification_id: int, user_id: int) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE notifications SET is_archived = 1, archived_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
            (notification_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def delete_in_app_notification(notification_id: int, user_id: int) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM notifications WHERE id = ? AND user_id = ?",
            (notification_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def record_delivery_attempt(
    reminder_notification_id: Optional[int],
    user_id: int,
    channel: str,
    provider: str,
    attempt_number: int,
    status: str,
    error_message: str = "",
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO delivery_attempts (reminder_notification_id, user_id, channel, provider, attempt_number, status, error_message)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (reminder_notification_id, user_id, channel, provider, attempt_number, status, error_message),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def upsert_worker_heartbeat(
    worker_id: str,
    status: str = "running",
    processed_delta: int = 0,
    error_delta: int = 0,
    last_error: Optional[str] = None,
) -> None:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO worker_heartbeats (worker_id, status, last_heartbeat, processed_count, error_count, last_error, started_at)
            VALUES (?, ?, CURRENT_TIMESTAMP, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(worker_id) DO UPDATE SET
                status = excluded.status,
                last_heartbeat = CURRENT_TIMESTAMP,
                processed_count = worker_heartbeats.processed_count + ?,
                error_count = worker_heartbeats.error_count + ?,
                last_error = COALESCE(excluded.last_error, worker_heartbeats.last_error)
            """,
            (worker_id, status, processed_delta, error_delta, last_error, processed_delta, error_delta),
        )
        conn.commit()
    finally:
        conn.close()


def get_worker_heartbeats() -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM worker_heartbeats ORDER BY last_heartbeat DESC")
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_admin_notification_metrics() -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM notifications")
        total_in_app = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM reminder_notifications")
        total_events = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM reminder_notifications WHERE delivery_status IN ('pending', 'due', 'snoozed')")
        pending_reminders = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM reminder_notifications WHERE delivery_status = 'retry_scheduled'")
        retry_queue = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM reminder_notifications WHERE delivery_status = 'failed'")
        failed_events = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM delivery_attempts WHERE status = 'failed'")
        failed_attempts = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM delivery_attempts WHERE status = 'retry_scheduled'")
        retry_attempts = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM delivery_attempts WHERE status IN ('email_accepted', 'sent')")
        accepted_submissions = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM delivery_attempts WHERE status = 'delivered'")
        confirmed_deliveries = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM medication_schedules WHERE status IN ('active', 'confirmed')")
        active_schedules = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM reminder_preferences WHERE email_enabled = 1")
        email_opt_ins = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM users WHERE COALESCE(email_verified, 0) = 1")
        verified_emails = int(cur.fetchone()[0])
        heartbeats = get_worker_heartbeats()
        return {
            "total_in_app_notifications": total_in_app,
            "total_reminder_events": total_events,
            "pending_reminders": pending_reminders,
            "retry_queue": retry_queue,
            "retry_attempts": retry_attempts,
            "failed_events": failed_events,
            "failed_attempts": failed_attempts,
            "accepted_submissions": accepted_submissions,
            "confirmed_deliveries": confirmed_deliveries,
            "active_reminder_schedules": active_schedules,
            "email_opt_ins": email_opt_ins,
            "verified_emails": verified_emails,
            "worker_heartbeats": heartbeats,
        }
    finally:
        conn.close()


def set_email_verification_token(user_id: int, token_hash: str, expires_at_iso: str) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE users
            SET email_verification_token_hash = ?, email_verification_expires_at = ?
            WHERE user_id = ?
            """,
            (token_hash, expires_at_iso, user_id),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def verify_email_token(user_id: int, token_hash: str) -> Tuple[bool, str]:
    import datetime as _dt
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT email_verification_token_hash, email_verification_expires_at FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = cur.fetchone()
        if not row or not row["email_verification_token_hash"]:
            return False, "No verification request found."
        exp = row["email_verification_expires_at"]
        if exp:
            try:
                exp_dt = _dt.datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
                if _dt.datetime.now(_dt.timezone.utc) > exp_dt:
                    return False, "Verification code expired. Please request a new code."
            except Exception:
                pass
        if not hmac.compare_digest(str(row["email_verification_token_hash"]), str(token_hash)):
            return False, "Invalid verification code."
        cur.execute(
            """
            UPDATE users
            SET email_verified = 1, email_verified_at = CURRENT_TIMESTAMP,
                email_verification_token_hash = NULL, email_verification_expires_at = NULL
            WHERE user_id = ?
            """,
            (user_id,),
        )
        conn.commit()
        return True, "Email verified successfully."
    finally:
        conn.close()


def flag_schedule_for_reassessment(patient_id: int, reason: str = "Patient medication or clinical profile changed.") -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE medication_schedules
            SET needs_reassessment = 1, status = 'reassessment_required', updated_at = CURRENT_TIMESTAMP
            WHERE patient_id = ? AND status IN ('active', 'confirmed')
            """,
            (patient_id,),
        )
        changed = cur.rowcount > 0
        if changed:
            cur.execute(
                """
                UPDATE reminder_notifications
                SET delivery_status = 'cancelled', error_message = ?
                WHERE patient_id = ? AND delivery_status IN ('pending', 'due', 'snoozed', 'retry_scheduled')
                """,
                (reason, patient_id),
            )
        conn.commit()
        return changed
    finally:
        conn.close()

# ----------------- Medicine Recognition & Prescriptions ----------------- #

def save_recognition_record(
    user_id: int,
    patient_id: Optional[int],
    image_filename: str,
    identified_name: str,
    generic_name: Optional[str] = None,
    confidence: float = 0.0,
    user_corrected_name: Optional[str] = None,
    status: str = "identified"
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO medicine_recognition_history (
                user_id, patient_id, image_filename, identified_name,
                generic_name, confidence, user_corrected_name, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (user_id, patient_id, image_filename, identified_name, generic_name, confidence, user_corrected_name, status))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()

def get_recognition_history(user_id: int, limit: int = 20) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT * FROM medicine_recognition_history
            WHERE user_id = ?
            ORDER BY created_at DESC LIMIT ?
        """, (user_id, limit))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def save_prescription_record(
    user_id: int,
    patient_id: Optional[int],
    image_filename: str,
    raw_ocr_text: str,
    extracted_json: str,
    confirmed_json: Optional[str] = None,
    status: str = "extracted"
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO prescription_records (
                user_id, patient_id, image_filename, raw_ocr_text,
                extracted_json, confirmed_json, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, patient_id, image_filename, raw_ocr_text, extracted_json, confirmed_json, status))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()

def get_prescription_records(user_id: int, limit: int = 20) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT * FROM prescription_records
            WHERE user_id = ?
            ORDER BY created_at DESC LIMIT ?
        """, (user_id, limit))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

# ----------------- Drug Info Cache ----------------- #

def get_cached_drug_info(drug_name: str) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM drug_information_cache WHERE LOWER(drug_name) = LOWER(?)", (drug_name.strip(),))
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def save_cached_drug_info(drug_dict: Dict[str, Any]) -> bool:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO drug_information_cache (
                drug_name, generic_name, drug_class, indications, standard_dosage,
                administration_guidance, contraindications, common_side_effects,
                food_interactions, source_attribution, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(drug_name) DO UPDATE SET
                generic_name = excluded.generic_name,
                drug_class = excluded.drug_class,
                indications = excluded.indications,
                standard_dosage = excluded.standard_dosage,
                administration_guidance = excluded.administration_guidance,
                contraindications = excluded.contraindications,
                common_side_effects = excluded.common_side_effects,
                food_interactions = excluded.food_interactions,
                source_attribution = excluded.source_attribution,
                updated_at = CURRENT_TIMESTAMP
        """, (
            drug_dict.get("drug_name", "").strip(),
            drug_dict.get("generic_name", "").strip(),
            drug_dict.get("drug_class", "").strip(),
            drug_dict.get("indications", "").strip(),
            drug_dict.get("standard_dosage", "").strip(),
            drug_dict.get("administration_guidance", "").strip(),
            drug_dict.get("contraindications", "").strip(),
            drug_dict.get("common_side_effects", "").strip(),
            drug_dict.get("food_interactions", "").strip(),
            drug_dict.get("source_attribution", "DoseWeave Verified Pharmacology Database").strip()
        ))
        conn.commit()
        return True
    except Exception as e:
        logger.error(f"Error caching drug info: {e}")
        return False
    finally:
        conn.close()

# ----------------- Audit Logs ----------------- #

def log_audit_event(
    user_id: Optional[int],
    action: str,
    entity_type: Optional[str] = None,
    entity_id: Optional[int] = None,
    details: Optional[str] = None,
    ip_address: Optional[str] = None,
    severity: str = "INFO"
) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO audit_logs (user_id, action, entity_type, entity_id, details, ip_address, severity)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, action, entity_type, entity_id, details, ip_address, severity))
        conn.commit()
        return cur.lastrowid
    except Exception as e:
        logger.error(f"Failed to log audit event: {e}")
        return -1
    finally:
        conn.close()

def get_audit_logs(
    limit: int = 100,
    user_id: Optional[int] = None,
    action: Optional[str] = None,
    severity: Optional[str] = None,
    search_query: Optional[str] = None
) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        query = "SELECT * FROM audit_logs WHERE 1=1"
        params: List[Any] = []
        if user_id:
            query += " AND user_id = ?"
            params.append(user_id)
        if action:
            query += " AND action = ?"
            params.append(action)
        if severity:
            query += " AND severity = ?"
            params.append(severity)
        if search_query:
            query += " AND (details LIKE ? OR action LIKE ? OR ip_address LIKE ?)"
            term = f"%{search_query.strip()}%"
            params.extend([term, term, term])

        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        cur.execute(query, tuple(params))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

# ----------------- Admin System Statistics & Inspection ----------------- #

def get_admin_system_stats() -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        stats = {}
        for tbl, key in [
            ("users", "total_users"),
            ("patients", "total_patients"),
            ("medications", "total_medications"),
            ("medication_schedules", "total_schedules"),
            ("scheduled_doses", "total_scheduled_doses"),
            ("medication_adherence", "total_adherence_records"),
            ("reminder_notifications", "total_notifications"),
            ("risk_assessments", "total_assessments"),
            ("medicine_recognition_history", "total_recognitions"),
            ("prescription_records", "total_prescriptions"),
            ("audit_logs", "total_audit_logs")
        ]:
            try:
                cur.execute(f"SELECT COUNT(*) FROM {tbl}")
                stats[key] = cur.fetchone()[0]
            except Exception:
                stats[key] = 0

        # Recent users
        cur.execute("SELECT user_id, full_name, email, role, created_at FROM users ORDER BY created_at DESC LIMIT 10")
        stats["recent_users"] = [dict(r) for r in cur.fetchall()]

        # Notification stats
        try:
            cur.execute("SELECT COUNT(*) FROM reminder_notifications WHERE delivery_status = 'sent'")
            stats["notifications_sent"] = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM reminder_notifications WHERE delivery_status = 'failed'")
            stats["notifications_failed"] = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM reminder_notifications WHERE delivery_status = 'pending'")
            stats["notifications_pending"] = cur.fetchone()[0]
        except Exception:
            stats["notifications_sent"] = 0
            stats["notifications_failed"] = 0
            stats["notifications_pending"] = 0

        return stats
    finally:
        conn.close()

def get_table_data_paginated(
    table_name: str,
    limit: int = 50,
    offset: int = 0,
    search_query: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], int]:
    ALLOWED_TABLES = {
        "users", "patients", "medical_conditions", "allergies",
        "medications", "food_entries", "symptoms", "risk_assessments",
        "interaction_results", "recommendations", "medication_schedules",
        "scheduled_doses", "reminder_preferences", "reminder_notifications",
        "medication_adherence", "medicine_recognition_history",
        "prescription_records", "audit_logs", "drug_information_cache"
    }
    if table_name not in ALLOWED_TABLES:
        return [], 0

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM {table_name}")
        total = cur.fetchone()[0]

        if table_name == "users":
            cur.execute(
                "SELECT user_id, full_name, email, role, status, is_verified, last_login, failed_login_attempts, timezone, created_at FROM users ORDER BY user_id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            )
        else:
            cur.execute(f"SELECT * FROM {table_name} ORDER BY 1 DESC LIMIT ? OFFSET ?", (limit, offset))
        rows = [dict(r) for r in cur.fetchall()]
        return rows, total
    finally:
        conn.close()

def get_table_schema_info(table_name: str) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"PRAGMA table_info({table_name})")
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

# Auto-initialize database schema when module is loaded
init_db()
