"""
DoseWeave - Administrative Service
Provides data retrieval, account management, and system telemetry for the admin dashboard.
"""

import os
import sqlite3
import datetime
import secrets
import string
from typing import Dict, Any, List, Optional, Tuple

from database.database import (
    get_db_connection, log_audit_event, get_audit_logs,
    hash_password, verify_password_with_migration, DB_PATH
)
from utils.logging_config import logger
from models.predict import risk_predictor
from services.reminder_service import reminder_service

# Only two roles: patient and admin
ADMIN_ROLES = {"admin"}


class AdminService:
    """Administrative Service for DoseWeave AI."""

    @staticmethod
    def get_executive_telemetry() -> Dict[str, Any]:
        """
        Retrieves live, database-derived operational statistics.
        Never uses fabricated or mocked statistics.
        """
        conn = get_db_connection()
        try:
            cur = conn.cursor()

            # 1. User & Account Statistics
            cur.execute("SELECT COUNT(*) FROM users")
            total_users = cur.fetchone()[0]

            cur.execute("SELECT status, COUNT(*) FROM users GROUP BY status")
            status_counts = dict(cur.fetchall())
            active_users = status_counts.get("active", 0)
            suspended_users = status_counts.get("suspended", 0)

            cur.execute("SELECT COUNT(*) FROM users WHERE role = 'patient'")
            total_patients_accounts = cur.fetchone()[0]

            # Registrations in last 7d
            cur.execute("SELECT COUNT(*) FROM users WHERE created_at >= datetime('now', '-7 days')")
            new_users_7d = cur.fetchone()[0]

            # 2. Clinical Records
            cur.execute("SELECT COUNT(*) FROM patients")
            total_patients = cur.fetchone()[0]

            cur.execute("""
                SELECT COUNT(*)
                FROM patients p
                LEFT JOIN users u ON p.user_id = u.user_id
                WHERE COALESCE(u.status, 'active') = 'active'
            """)
            active_patients = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM patients WHERE created_at >= datetime('now', '-7 days')")
            new_patients_7d = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM medications")
            total_medications = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM prescription_records")
            total_prescriptions = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM risk_assessments")
            total_assessments = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM risk_assessments WHERE UPPER(risk_level) = 'HIGH RISK'")
            high_risk_assessments = cur.fetchone()[0]

            # 3. Schedule, Reminders & Adherence
            cur.execute("SELECT COUNT(*) FROM medication_schedules WHERE status = 'active'")
            active_schedules = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM scheduled_doses WHERE status = 'scheduled'")
            upcoming_reminders = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM medication_adherence")
            total_adherence = cur.fetchone()[0]

            cur.execute("SELECT action, COUNT(*) FROM medication_adherence GROUP BY action")
            adherence_status_counts = dict(cur.fetchall())
            taken_doses = adherence_status_counts.get("taken", 0)
            missed_doses = adherence_status_counts.get("missed", 0)
            adherence_rate = round((taken_doses / total_adherence * 100.0), 1) if total_adherence > 0 else 100.0

            # 4. Notification Queue Metrics
            cur.execute("SELECT COUNT(*) FROM reminder_notifications")
            total_notifications = cur.fetchone()[0]

            cur.execute("SELECT delivery_status, COUNT(*) FROM reminder_notifications GROUP BY delivery_status")
            notif_status_counts = dict(cur.fetchall())
            delivered_notifications = notif_status_counts.get("sent", 0)
            failed_notifications = notif_status_counts.get("failed", 0)
            pending_notifications = notif_status_counts.get("pending", 0)

            # 5. System Health
            db_size_bytes = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
            ai_status = "ONLINE" if risk_predictor.is_ready() else "OFFLINE"
            cur.execute("""
                SELECT COUNT(*) FROM worker_heartbeats
                WHERE status = 'running' AND last_heartbeat >= datetime('now', '-2 minutes')
            """)
            active_ext_workers = cur.fetchone()[0]
            reminder_worker_status = "RUNNING" if (active_ext_workers > 0 or reminder_service._worker_running) else "IDLE"

            return {
                "users": {
                    "total": total_users,
                    "active": active_users,
                    "suspended": suspended_users,
                    "patient_accounts": total_patients_accounts,
                    "new_7d": new_users_7d
                },
                "clinical": {
                    "total_patients": total_patients,
                    "active_patients": active_patients,
                    "new_patients_7d": new_patients_7d,
                    "total_medications": total_medications,
                    "prescriptions": total_prescriptions,
                    "risk_assessments": total_assessments,
                    "high_risk_assessments": high_risk_assessments
                },
                "scheduling": {
                    "active_schedules": active_schedules,
                    "upcoming_reminders": upcoming_reminders,
                    "total_adherence": total_adherence,
                    "taken_doses": taken_doses,
                    "missed_doses": missed_doses,
                    "adherence_rate": adherence_rate
                },
                "notifications": {
                    "total": total_notifications,
                    "delivered": delivered_notifications,
                    "failed": failed_notifications,
                    "pending": pending_notifications
                },
                "system": {
                    "db_size_kb": round(db_size_bytes / 1024.0, 1),
                    "ai_status": ai_status,
                    "reminder_worker_status": reminder_worker_status,
                    "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
            }
        finally:
            conn.close()

    @staticmethod
    def get_user_registration_trend(days: int = 30) -> List[Dict[str, Any]]:
        """Returns daily user registration counts for the last N days."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT DATE(created_at) as reg_date, COUNT(*) as count
                FROM users
                WHERE created_at >= datetime('now', ? || ' days')
                GROUP BY DATE(created_at)
                ORDER BY reg_date ASC
            """, (f"-{days}",))
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_risk_distribution() -> List[Dict[str, Any]]:
        """Returns risk level distribution from assessments."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT risk_level, COUNT(*) as count
                FROM risk_assessments
                GROUP BY risk_level
                ORDER BY count DESC
            """)
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_recent_registrations(limit: int = 10) -> List[Dict[str, Any]]:
        """Returns most recent user registrations."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT user_id, full_name, email, role, status, created_at
                FROM users
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,))
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_patients_directory(
        search: Optional[str] = None,
        status_filter: Optional[str] = None,
        limit: int = 50,
        offset: int = 0
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Retrieves searchable, sortable patient directory joined with user account metadata.
        No PII masking — admin sees real names and emails.
        """
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            base_query = """
                SELECT
                    p.id as patient_id,
                    p.name as patient_name,
                    p.age,
                    p.gender,
                    p.blood_group,
                    p.created_at as profile_created_at,
                    u.user_id,
                    u.full_name as account_holder,
                    u.email,
                    u.role,
                    u.status as account_status,
                    u.is_verified,
                    u.last_login,
                    (SELECT COUNT(*) FROM medications m WHERE m.patient_id = p.id AND m.is_active = 1) as active_meds_count,
                    (SELECT risk_level FROM risk_assessments r WHERE r.patient_id = p.id ORDER BY r.created_at DESC LIMIT 1) as latest_risk_level,
                    (SELECT COUNT(*) FROM medication_schedules s WHERE s.patient_id = p.id AND s.status = 'active') as active_schedules_count
                FROM patients p
                LEFT JOIN users u ON p.user_id = u.user_id
                WHERE 1=1
            """
            params: List[Any] = []

            if status_filter and status_filter != "ALL":
                base_query += " AND u.status = ?"
                params.append(status_filter.lower())

            if search:
                term = f"%{search.strip()}%"
                base_query += """ AND (
                    CAST(p.id AS TEXT) LIKE ?
                    OR p.name LIKE ?
                    OR CAST(p.age AS TEXT) LIKE ?
                    OR p.gender LIKE ?
                    OR p.blood_group LIKE ?
                    OR u.email LIKE ?
                    OR u.full_name LIKE ?
                    OR u.status LIKE ?
                )"""
                params.extend([term, term, term, term, term, term, term, term])

            count_query = f"SELECT COUNT(*) FROM ({base_query})"
            cur.execute(count_query, tuple(params))
            total_records = cur.fetchone()[0]

            base_query += " ORDER BY p.id ASC LIMIT ? OFFSET ?"
            params.extend([limit, offset])

            cur.execute(base_query, tuple(params))
            rows = [dict(r) for r in cur.fetchall()]

            return rows, total_records
        finally:
            conn.close()

    @staticmethod
    def delete_patient_profile(
        patient_id: int,
        admin_user_id: int,
        client_ip: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Deletes a patient profile and its linked clinical/schedule records atomically with audit logging."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, user_id, name FROM patients WHERE id = ?", (patient_id,))
            p_row = cur.fetchone()
            if not p_row:
                return False, f"Patient #{patient_id} not found."
            p_name = p_row["name"]

            for tbl in (
                "notifications",
                "reminder_notifications",
                "prescription_records",
                "medicine_recognition_history",
                "medication_adherence",
                "scheduled_doses",
                "medication_schedules",
                "recommendations",
                "interaction_results",
                "risk_assessments",
                "symptoms",
                "food_entries",
                "medications",
                "allergies",
                "medical_conditions",
                "clinical_corrections",
            ):
                try:
                    cur.execute(f"DELETE FROM {tbl} WHERE patient_id = ?", (patient_id,))
                except Exception:
                    pass

            cur.execute("DELETE FROM patients WHERE id = ?", (patient_id,))
            conn.commit()
            log_audit_event(
                user_id=admin_user_id,
                action="ADMIN_PATIENT_DELETED",
                entity_type="patient",
                entity_id=patient_id,
                details=f"Admin deleted patient profile #{patient_id} ({p_name})",
                ip_address=client_ip,
                severity="WARNING",
            )
            return True, f"Deleted patient profile #{patient_id} ({p_name})."
        except Exception as e:
            logger.error(f"Error deleting patient #{patient_id}: {e}")
            conn.rollback()
            return False, f"Failed to delete patient profile: {e}"
        finally:
            conn.close()

    @staticmethod
    def get_patient_dossier(
        patient_id: int,
        admin_user_id: int,
        client_ip: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Retrieves complete patient record for administrative review.
        Audits every access.
        """
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM patients WHERE id = ?", (patient_id,))
            p_row = cur.fetchone()
            if not p_row:
                return None
            patient = dict(p_row)

            # Retrieve associated user account (excluding password_hash)
            cur.execute("""
                SELECT user_id, full_name, email, role, status, is_verified, last_login, created_at
                FROM users WHERE user_id = ?
            """, (patient["user_id"],))
            u_row = cur.fetchone()
            user_account = dict(u_row) if u_row else {}

            # Audit this access
            log_audit_event(
                user_id=admin_user_id,
                action="PATIENT_RECORD_ACCESSED",
                entity_type="patient",
                entity_id=patient_id,
                details=f"Admin viewed record for Patient ID {patient_id}",
                ip_address=client_ip,
                severity="INFO"
            )

            # Conditions
            cur.execute("SELECT * FROM medical_conditions WHERE patient_id = ?", (patient_id,))
            conditions = [dict(r) for r in cur.fetchall()]

            # Allergies
            cur.execute("SELECT * FROM allergies WHERE patient_id = ?", (patient_id,))
            allergies = [dict(r) for r in cur.fetchall()]

            # Medications
            cur.execute("SELECT * FROM medications WHERE patient_id = ? ORDER BY id DESC", (patient_id,))
            medications = [dict(r) for r in cur.fetchall()]

            # Prescriptions
            cur.execute("SELECT * FROM prescription_records WHERE patient_id = ? ORDER BY created_at DESC", (patient_id,))
            prescriptions = [dict(r) for r in cur.fetchall()]

            # Risk Assessments
            cur.execute("SELECT * FROM risk_assessments WHERE patient_id = ? ORDER BY created_at DESC", (patient_id,))
            assessments = [dict(r) for r in cur.fetchall()]

            # Schedule & Doses
            cur.execute("SELECT * FROM medication_schedules WHERE patient_id = ? ORDER BY id DESC", (patient_id,))
            schedules = [dict(r) for r in cur.fetchall()]

            cur.execute("SELECT * FROM scheduled_doses WHERE patient_id = ? ORDER BY scheduled_time ASC", (patient_id,))
            doses = [dict(r) for r in cur.fetchall()]

            # Adherence History
            cur.execute("SELECT * FROM medication_adherence WHERE patient_id = ? ORDER BY recorded_at DESC LIMIT 50", (patient_id,))
            adherence = [dict(r) for r in cur.fetchall()]

            return {
                "patient": patient,
                "user_account": user_account,
                "conditions": conditions,
                "allergies": allergies,
                "medications": medications,
                "prescriptions": prescriptions,
                "assessments": assessments,
                "schedules": schedules,
                "doses": doses,
                "adherence": adherence
            }
        finally:
            conn.close()

    @staticmethod
    def set_user_account_status(
        user_id: int,
        new_status: str,
        admin_user_id: int,
        reason: str,
        client_ip: Optional[str] = None
    ) -> Tuple[bool, str]:
        """Activates or suspends a user account with mandatory audit trailing."""
        if new_status not in ("active", "suspended"):
            return False, "Invalid account status value."

        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT user_id, email, status, role FROM users WHERE user_id = ?", (user_id,))
            row = cur.fetchone()
            if not row:
                return False, "Target user not found."

            old_status = row["status"]
            if row["role"] == "admin" and new_status == "suspended":
                return False, "Admin accounts cannot be suspended through this interface."

            cur.execute("UPDATE users SET status = ? WHERE user_id = ?", (new_status, user_id))
            conn.commit()

            log_audit_event(
                user_id=admin_user_id,
                action="ACCOUNT_STATUS_CHANGE",
                entity_type="user",
                entity_id=user_id,
                details=f"Status changed from '{old_status}' to '{new_status}' for {row['email']}. Reason: {reason}",
                ip_address=client_ip,
                severity="WARNING"
            )
            return True, f"Account status updated to '{new_status}' successfully."
        finally:
            conn.close()

    @staticmethod
    def admin_reset_password(
        target_user_id: int,
        admin_user_id: int,
        reason: str,
        client_ip: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        Generates a secure random temporary password for the user.
        Returns the temporary password once; it is never stored in plaintext.
        """
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT user_id, email FROM users WHERE user_id = ?", (target_user_id,))
            row = cur.fetchone()
            if not row:
                return False, "User not found."

            # Generate a secure random temporary password
            chars = string.ascii_letters + string.digits + "!@#$%"
            temp_password = ''.join(secrets.choice(chars) for _ in range(14))

            new_hash = hash_password(temp_password)
            cur.execute("""
                UPDATE users
                SET password_hash = ?, password_algo = 'argon2id', failed_login_attempts = 0, session_revoked_at = CURRENT_TIMESTAMP
                WHERE user_id = ?
            """, (new_hash, target_user_id))
            conn.commit()

            log_audit_event(
                user_id=admin_user_id,
                action="ADMIN_PASSWORD_RESET",
                entity_type="user",
                entity_id=target_user_id,
                details=f"Password reset executed for user {row['email']}. Reason: {reason}",
                ip_address=client_ip,
                severity="WARNING"
            )
            return True, f"Password reset for {row['email']}. Temporary password: {temp_password}"
        finally:
            conn.close()

    @staticmethod
    def get_notification_queue(
        status_filter: Optional[str] = None,
        limit: int = 50,
        offset: int = 0
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieves reminder notification queue with delivery tracking."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            query = """
                SELECT n.*, u.email as user_email, u.full_name as user_name,
                       m.medicine_name, d.scheduled_time as dose_time
                FROM reminder_notifications n
                LEFT JOIN users u ON n.user_id = u.user_id
                LEFT JOIN scheduled_doses d ON n.dose_id = d.id
                LEFT JOIN medications m ON d.medicine_id = m.id
                WHERE 1=1
            """
            params: List[Any] = []
            if status_filter and status_filter != "ALL":
                query += " AND n.delivery_status = ?"
                params.append(status_filter.lower())

            count_query = f"SELECT COUNT(*) FROM ({query})"
            cur.execute(count_query, tuple(params))
            total = cur.fetchone()[0]

            query += " ORDER BY n.created_at DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])

            cur.execute(query, tuple(params))
            return [dict(r) for r in cur.fetchall()], total
        finally:
            conn.close()

    @staticmethod
    def retry_notification(
        notification_id: int,
        admin_user_id: int,
        client_ip: Optional[str] = None
    ) -> Tuple[bool, str]:
        """Retries a failed notification in the queue."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, delivery_status FROM reminder_notifications WHERE id = ?", (notification_id,))
            row = cur.fetchone()
            if not row:
                return False, "Notification not found."

            cur.execute("""
                UPDATE reminder_notifications
                SET delivery_status = 'pending',
                    retry_count = COALESCE(retry_count, 0) + 1,
                    error_message = NULL
                WHERE id = ?
            """, (notification_id,))
            conn.commit()

            log_audit_event(
                user_id=admin_user_id,
                action="NOTIFICATION_RETRY_TRIGGERED",
                entity_type="reminder_notifications",
                entity_id=notification_id,
                details=f"Manual retry initiated for notification {notification_id}",
                ip_address=client_ip,
                severity="INFO"
            )
            return True, "Notification reset to 'pending' for dispatch."
        finally:
            conn.close()

    @staticmethod
    def get_all_risk_assessments(limit: int = 50, offset: int = 0) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieves all risk assessments with patient info."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM risk_assessments")
            total = cur.fetchone()[0]

            cur.execute("""
                SELECT r.id, r.patient_id, p.name as patient_name, r.risk_level, r.risk_score,
                       r.model_confidence, r.emergency_flag, r.created_at
                FROM risk_assessments r
                LEFT JOIN patients p ON r.patient_id = p.id
                ORDER BY r.created_at DESC
                LIMIT ? OFFSET ?
            """, (limit, offset))
            return [dict(r) for r in cur.fetchall()], total
        finally:
            conn.close()

    @staticmethod
    def get_all_schedules(limit: int = 50, offset: int = 0) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieves all medication schedules."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM medication_schedules")
            total = cur.fetchone()[0]

            cur.execute("""
                SELECT ms.id, ms.patient_id, p.name as patient_name, ms.schedule_name,
                       ms.status, ms.created_at, ms.confirmed_at,
                       (SELECT COUNT(*) FROM scheduled_doses d WHERE d.schedule_id = ms.id) as dose_count
                FROM medication_schedules ms
                LEFT JOIN patients p ON ms.patient_id = p.id
                ORDER BY ms.id DESC
                LIMIT ? OFFSET ?
            """, (limit, offset))
            return [dict(r) for r in cur.fetchall()], total
        finally:
            conn.close()

    @staticmethod
    def run_database_integrity_check() -> Dict[str, Any]:
        """Runs SQLite PRAGMA integrity check and foreign key verification."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("PRAGMA integrity_check")
            integrity_result = [r[0] for r in cur.fetchall()]

            cur.execute("PRAGMA foreign_key_check")
            fk_violations = [dict(r) for r in cur.fetchall()]

            cur.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'")
            table_count = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index'")
            index_count = cur.fetchone()[0]

            return {
                "integrity_ok": integrity_result == ["ok"],
                "integrity_details": integrity_result,
                "foreign_key_violations": fk_violations,
                "table_count": table_count,
                "index_count": index_count
            }
        finally:
            conn.close()

# Global Singleton
admin_service = AdminService()
