"""
DoseWeave - SQLite Database Schema
Defines DDL tables for users, patients, medical history, allergies, medications,
food tracking, symptoms, risk assessments, interactions, clinical recommendations,
medication schedules, scheduled doses, reminder preferences, reminder notifications,
medication adherence records, medicine recognition history, prescription records,
audit logs, and verified drug information monographs.
"""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'patient', -- 'patient', 'admin'
    status TEXT DEFAULT 'active', -- 'active', 'suspended', 'pending_verification'
    is_verified INTEGER DEFAULT 1,
    last_login TIMESTAMP,
    failed_login_attempts INTEGER DEFAULT 0,
    session_revoked_at TIMESTAMP,
    password_algo TEXT DEFAULT 'argon2id',
    timezone TEXT DEFAULT 'UTC',
    email_verified INTEGER DEFAULT 0,
    email_verified_at TIMESTAMP,
    email_verification_token_hash TEXT,
    email_verification_expires_at TIMESTAMP,
    supabase_user_id TEXT,
    auth_provider TEXT DEFAULT 'local',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS oauth_pkce_states (
    state TEXT PRIMARY KEY,
    code_verifier TEXT NOT NULL,
    flow TEXT DEFAULT 'oauth',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    age INTEGER NOT NULL,
    gender TEXT NOT NULL,
    weight REAL NOT NULL,
    height REAL NOT NULL,
    blood_group TEXT,
    wakeup_time TEXT DEFAULT '07:00',
    bedtime TEXT DEFAULT '22:00',
    breakfast_time TEXT DEFAULT '08:00',
    lunch_time TEXT DEFAULT '13:00',
    dinner_time TEXT DEFAULT '20:00',
    timezone TEXT DEFAULT 'UTC',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS medical_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    condition_name TEXT NOT NULL,
    notes TEXT,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS allergies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    allergen_name TEXT NOT NULL,
    allergen_type TEXT DEFAULT 'Medicine', -- 'Medicine', 'Food', 'Other'
    severity TEXT DEFAULT 'Moderate',
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS medications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    medicine_name TEXT NOT NULL,
    generic_name TEXT,
    strength TEXT NOT NULL,
    prescribed_dosage TEXT NOT NULL,
    actual_dosage TEXT NOT NULL,
    number_of_tablets REAL DEFAULT 1,
    dosage_unit TEXT DEFAULT 'mg',
    route TEXT DEFAULT 'Oral',
    frequency TEXT NOT NULL,
    time_taken TEXT,
    duration TEXT,
    start_date TEXT,
    end_date TEXT,
    food_timing TEXT DEFAULT 'Independent', -- 'Before Food', 'With Food', 'After Food', 'Empty Stomach', 'Independent'
    is_prn INTEGER DEFAULT 0,
    instructions TEXT,
    source_type TEXT DEFAULT 'Manual', -- 'Manual', 'Search', 'Image_Recognition', 'Prescription_Analysis'
    reason TEXT,
    expiry_date TEXT,
    relationship TEXT DEFAULT 'Prescribed', -- 'Prescribed', 'Self-Medicated', 'Unknown'
    is_active INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS food_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    food_name TEXT NOT NULL,
    category TEXT NOT NULL,
    quantity TEXT,
    time_consumed TEXT,
    relationship_to_med TEXT DEFAULT 'With Medication',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS symptoms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    symptom_name TEXT NOT NULL,
    severity TEXT NOT NULL,
    time_started TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS risk_assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    risk_level TEXT NOT NULL,
    risk_score REAL NOT NULL,
    model_confidence REAL NOT NULL,
    top_factors_json TEXT,
    raw_features_json TEXT,
    emergency_flag INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS interaction_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER,
    patient_id INTEGER NOT NULL,
    interaction_type TEXT NOT NULL,
    item1 TEXT NOT NULL,
    item2 TEXT NOT NULL,
    severity TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(assessment_id) REFERENCES risk_assessments(id) ON DELETE CASCADE,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER,
    patient_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    recommendation_text TEXT NOT NULL,
    priority TEXT DEFAULT 'Standard',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(assessment_id) REFERENCES risk_assessments(id) ON DELETE CASCADE,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

-- =========================================================================
-- DOSEWEAVE ADVANCED SCHEDULING & REMINDER TABLES
-- =========================================================================

CREATE TABLE IF NOT EXISTS medication_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    schedule_name TEXT DEFAULT 'Active Medication Schedule',
    status TEXT DEFAULT 'proposed', -- 'proposed', 'confirmed', 'active', 'archived', 'reassessment_required'
    version INTEGER DEFAULT 1,
    needs_reassessment INTEGER DEFAULT 0,
    schedule_data_json TEXT,
    conflict_warnings_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    confirmed_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE,
    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scheduled_doses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    schedule_id INTEGER NOT NULL,
    schedule_version INTEGER DEFAULT 1,
    patient_id INTEGER NOT NULL,
    medication_id INTEGER,
    medicine_name TEXT NOT NULL,
    dose_amount TEXT NOT NULL,
    dose_unit TEXT DEFAULT 'mg',
    scheduled_time TEXT NOT NULL, -- e.g. '08:00', '20:00'
    scheduled_date TEXT,          -- 'YYYY-MM-DD'
    scheduled_timestamp_utc TEXT, -- canonical UTC ISO timestamp
    timezone TEXT DEFAULT 'UTC',
    instructions TEXT,
    meal_relation TEXT,          -- 'With breakfast', 'Empty stomach', etc.
    status TEXT DEFAULT 'scheduled', -- 'scheduled', 'taken', 'missed', 'snoozed', 'skipped', 'cancelled'
    taken_at TIMESTAMP,
    snoozed_until TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(schedule_id) REFERENCES medication_schedules(id) ON DELETE CASCADE,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reminder_preferences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER UNIQUE NOT NULL,
    in_app_enabled INTEGER DEFAULT 1,
    email_enabled INTEGER DEFAULT 0,
    email_address TEXT,
    browser_enabled INTEGER DEFAULT 1,
    sound_enabled INTEGER DEFAULT 1,
    reminder_lead_minutes INTEGER DEFAULT 0,
    timezone TEXT DEFAULT 'UTC',
    preferred_language TEXT DEFAULT 'en',
    quiet_hours_enabled INTEGER DEFAULT 0,
    quiet_hours_start TEXT DEFAULT '22:00',
    quiet_hours_end TEXT DEFAULT '07:00',
    reminder_frequency TEXT DEFAULT 'standard',
    missed_dose_followup_enabled INTEGER DEFAULT 1,
    default_snooze_minutes INTEGER DEFAULT 15,
    email_privacy_mode TEXT DEFAULT 'private',
    cat_medication_reminders INTEGER DEFAULT 1,
    cat_clinical_alerts INTEGER DEFAULT 1,
    cat_schedule_updates INTEGER DEFAULT 1,
    cat_health_assessments INTEGER DEFAULT 1,
    cat_refill_reminders INTEGER DEFAULT 1,
    cat_account_notifications INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reminder_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scheduled_dose_id INTEGER,
    custom_reminder_id INTEGER,
    schedule_id INTEGER,
    schedule_version INTEGER DEFAULT 1,
    user_id INTEGER NOT NULL,
    patient_id INTEGER NOT NULL,
    channel TEXT NOT NULL, -- 'in_app', 'email', 'browser'
    event_type TEXT DEFAULT 'dose_due',
    idempotency_key TEXT,
    scheduled_for TIMESTAMP NOT NULL,
    sent_at TIMESTAMP,
    delivery_status TEXT DEFAULT 'pending', -- 'pending', 'due', 'processing', 'available_in_app', 'email_accepted', 'sent', 'failed', 'retry_scheduled', 'snoozed', 'acknowledged', 'cancelled', 'expired'
    attempt_count INTEGER DEFAULT 0,
    max_attempts INTEGER DEFAULT 3,
    next_retry_at TIMESTAMP,
    claimed_by TEXT,
    claimed_at TIMESTAMP,
    snoozed_until TIMESTAMP,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(scheduled_dose_id) REFERENCES scheduled_doses(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS custom_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    patient_id INTEGER,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    medicine_name TEXT,
    scheduled_date TEXT NOT NULL,
    scheduled_time TEXT NOT NULL,
    timezone TEXT DEFAULT 'UTC',
    scheduled_timestamp_utc TEXT NOT NULL,
    repeat_rule TEXT DEFAULT 'once',
    channel TEXT DEFAULT 'both',
    include_message_in_email INTEGER DEFAULT 1,
    status TEXT DEFAULT 'scheduled', -- 'scheduled', 'sent', 'cancelled', 'failed'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    patient_id INTEGER,
    category TEXT NOT NULL, -- 'medication_reminder', 'clinical_alert', 'schedule_update', 'health_assessment', 'account'
    event_type TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    priority TEXT DEFAULT 'standard', -- 'low', 'standard', 'high', 'critical'
    is_read INTEGER DEFAULT 0,
    read_at TIMESTAMP,
    is_archived INTEGER DEFAULT 0,
    archived_at TIMESTAMP,
    action_page TEXT,
    action_label TEXT,
    related_medication_id INTEGER,
    related_schedule_id INTEGER,
    related_dose_id INTEGER,
    dedupe_key TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS delivery_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reminder_notification_id INTEGER,
    user_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    provider TEXT DEFAULT 'smtp',
    attempt_number INTEGER DEFAULT 1,
    status TEXT NOT NULL,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(reminder_notification_id) REFERENCES reminder_notifications(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id TEXT PRIMARY KEY,
    status TEXT DEFAULT 'running',
    last_heartbeat TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    processed_count INTEGER DEFAULT 0,
    error_count INTEGER DEFAULT 0,
    last_error TEXT,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS medication_adherence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scheduled_dose_id INTEGER,
    patient_id INTEGER NOT NULL,
    medicine_name TEXT NOT NULL,
    scheduled_time TEXT NOT NULL,
    action TEXT NOT NULL, -- 'taken', 'missed', 'snoozed'
    recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    notes TEXT,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS medicine_recognition_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    patient_id INTEGER,
    image_filename TEXT,
    identified_name TEXT NOT NULL,
    generic_name TEXT,
    confidence REAL DEFAULT 0.0,
    user_corrected_name TEXT,
    status TEXT DEFAULT 'identified', -- 'identified', 'confirmed', 'rejected'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS prescription_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    patient_id INTEGER,
    image_filename TEXT,
    raw_ocr_text TEXT,
    extracted_json TEXT,
    confirmed_json TEXT,
    status TEXT DEFAULT 'extracted', -- 'extracted', 'confirmed', 'applied_to_schedule'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    action TEXT NOT NULL,
    entity_type TEXT,
    entity_id INTEGER,
    details TEXT,
    severity TEXT DEFAULT 'INFO', -- 'INFO', 'WARNING', 'CRITICAL'
    ip_address TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS clinical_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    authorized_by_user_id INTEGER NOT NULL,
    entity_type TEXT NOT NULL, -- 'medication', 'schedule', 'allergy', 'condition'
    entity_id INTEGER,
    reason TEXT NOT NULL,
    previous_value TEXT,
    new_value TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE,
    FOREIGN KEY(authorized_by_user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS drug_information_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drug_name TEXT UNIQUE NOT NULL,
    generic_name TEXT,
    drug_class TEXT,
    indications TEXT,
    standard_dosage TEXT,
    administration_guidance TEXT,
    contraindications TEXT,
    common_side_effects TEXT,
    food_interactions TEXT,
    source_attribution TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_medications_patient ON medications(patient_id);
CREATE INDEX IF NOT EXISTS idx_food_patient ON food_entries(patient_id);
CREATE INDEX IF NOT EXISTS idx_symptoms_patient ON symptoms(patient_id);
CREATE INDEX IF NOT EXISTS idx_assessments_patient ON risk_assessments(patient_id);
CREATE INDEX IF NOT EXISTS idx_schedules_patient ON medication_schedules(patient_id);
CREATE INDEX IF NOT EXISTS idx_doses_schedule ON scheduled_doses(schedule_id);
CREATE INDEX IF NOT EXISTS idx_doses_patient ON scheduled_doses(patient_id);
CREATE INDEX IF NOT EXISTS idx_adherence_patient ON medication_adherence(patient_id);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON reminder_notifications(user_id);
CREATE INDEX IF NOT EXISTS idx_patients_user ON patients(user_id);
CREATE INDEX IF NOT EXISTS idx_conditions_patient ON medical_conditions(patient_id);
CREATE INDEX IF NOT EXISTS idx_allergies_patient ON allergies(patient_id);
CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications(user_id, is_archived, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
"""
