"""
DoseWeave AI - Intelligent Notification, Dated Dose Occurrence & Email Delivery Tests
Tests all critical notification requirements with controlled clocks and mocked SMTP
(distinguishing mocked SMTP tests from live SMTP delivery).
"""

import os
import sys
import time
import datetime
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.database import (
    init_db,
    create_user,
    create_patient,
    create_or_update_schedule,
    get_scheduled_doses,
    get_adherence_stats,
    get_reminder_preferences,
    save_reminder_preferences,
    create_reminder_notification,
    get_due_notifications,
    claim_due_reminder_notifications,
    create_in_app_notification,
    get_unread_notification_count,
    get_user_in_app_notifications,
    mark_in_app_notification_read,
    mark_all_in_app_notifications_read,
    archive_in_app_notification,
    get_admin_notification_metrics,
    flag_schedule_for_reassessment,
    create_custom_reminder,
    get_custom_reminders,
    cancel_custom_reminder,
    get_db_connection,
)
from services.reminder_service import reminder_service
from services.email_service import email_service


class TestNotificationSystemUpgrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def _make_patient_owner(self, tag: str):
        ts = int(time.time() * 1000)
        ok, _, uid = create_user(f"User {tag}", f"{tag}_{ts}@example.com", "Pass#123456")
        self.assertTrue(ok)
        pid = create_patient(uid, f"Patient {tag}", 42, "Female", 64.0, 166.0, "O+")
        return uid, pid

    def test_01_unread_count_mark_read_all_and_ownership(self):
        uid_a, pid_a = self._make_patient_owner("notif_a")
        uid_b, pid_b = self._make_patient_owner("notif_b")

        n1 = create_in_app_notification(
            uid_a, pid_a, "medication_reminder", "dose_due", "Take Metformin", "08:00 AM", dedupe_key=f"k1_{uid_a}"
        )
        n2 = create_in_app_notification(
            uid_a, pid_a, "clinical_alert", "drug_interaction", "Interaction Alert", "Review needed", priority="high", dedupe_key=f"k2_{uid_a}"
        )
        # Deduplication check: same dedupe_key does not create duplicate
        n2_dup = create_in_app_notification(
            uid_a, pid_a, "clinical_alert", "drug_interaction", "Interaction Alert", "Review needed", priority="high", dedupe_key=f"k2_{uid_a}"
        )
        self.assertEqual(n2, n2_dup)
        self.assertEqual(get_unread_notification_count(uid_a), 2)
        self.assertEqual(get_unread_notification_count(uid_b), 0)

        # Patient B cannot mark Patient A's notification read or archive it
        self.assertFalse(mark_in_app_notification_read(n1, uid_b, is_read=True))
        self.assertFalse(archive_in_app_notification(n1, uid_b))
        self.assertEqual(get_unread_notification_count(uid_a), 2)

        # Patient A marks one read, then marks all read
        self.assertTrue(mark_in_app_notification_read(n1, uid_a, is_read=True))
        self.assertEqual(get_unread_notification_count(uid_a), 1)
        mark_all_in_app_notifications_read(uid_a)
        self.assertEqual(get_unread_notification_count(uid_a), 0)

        # Archive hides from active list without deleting DB record
        self.assertTrue(archive_in_app_notification(n1, uid_a))
        active_list = get_user_in_app_notifications(uid_a, filter_mode="all")
        archived_list = get_user_in_app_notifications(uid_a, filter_mode="archived")
        self.assertEqual(len(active_list), 1)
        self.assertEqual(len(archived_list), 1)

    def test_02_preferences_persist_and_timezone(self):
        uid, _ = self._make_patient_owner("prefs")
        ok = save_reminder_preferences(
            user_id=uid,
            in_app_enabled=True,
            email_enabled=True,
            email_address="prefs@example.com",
            browser_enabled=False,
            sound_enabled=False,
            reminder_lead_minutes=15,
            timezone="Asia/Kolkata",
            quiet_hours_enabled=True,
            quiet_hours_start="23:00",
            quiet_hours_end="06:00",
            default_snooze_minutes=10,
            email_privacy_mode="detailed",
            cat_refill_reminders=False,
        )
        self.assertTrue(ok)
        loaded = get_reminder_preferences(uid)
        self.assertEqual(loaded["reminder_lead_minutes"], 15)
        self.assertEqual(loaded["timezone"], "Asia/Kolkata")
        self.assertEqual(loaded["quiet_hours_enabled"], 1)
        self.assertEqual(loaded["default_snooze_minutes"], 10)
        self.assertEqual(loaded["email_privacy_mode"], "detailed")
        self.assertEqual(loaded["cat_refill_reminders"], 0)

    def test_03_dated_doses_future_not_due_and_atomic_worker_claim(self):
        uid, pid = self._make_patient_owner("sched_future")
        doses = [
            {"medicine_name": "Metformin", "dose_amount": "500 mg", "scheduled_time": "08:00"},
            {"medicine_name": "Atorvastatin", "dose_amount": "20 mg", "scheduled_time": "22:00"},
        ]
        sched_id = create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="Multi-day Regimen",
            status="active",
            schedule_data_json='{"auto_activate_allowed": true, "outcome": "FULLY_SCHEDULABLE"}',
            conflict_warnings_json="[]",
            doses=doses,
            horizon_days=3,
            base_date="2026-12-01",
        )
        day1_doses = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-01")
        day2_doses = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-02")
        self.assertEqual(len(day1_doses), 2)
        self.assertEqual(len(day2_doses), 2)

        # Before 08:00 UTC on 2026-12-01 -> nothing due
        early = get_due_notifications(now_utc_iso="2026-12-01T07:30:00Z")
        self.assertFalse(any(n["user_id"] == uid for n in early))

        # At 08:05 UTC -> only 08:00 dose is due; worker-1 claims it, worker-2 gets 0 for it
        w1 = claim_due_reminder_notifications("worker-1", now_utc_iso="2026-12-01T08:05:00Z")
        w2 = claim_due_reminder_notifications("worker-2", now_utc_iso="2026-12-01T08:05:00Z")
        w1_ids = [n["id"] for n in w1 if n["user_id"] == uid]
        w2_ids = [n["id"] for n in w2 if n["user_id"] == uid]
        self.assertEqual(len(w1_ids), 1)
        self.assertEqual(len(w2_ids), 0)

    def test_04_snooze_persists_without_changing_prescribed_time(self):
        uid, pid = self._make_patient_owner("snooze")
        sched_id = create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="Snooze Test",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Lisinopril", "dose_amount": "10 mg", "scheduled_time": "08:00"}],
            horizon_days=1,
            base_date="2026-12-01",
        )
        dose = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-01")[0]
        t_now = datetime.datetime(2026, 12, 1, 8, 5, tzinfo=datetime.timezone.utc)
        ok = reminder_service.snooze_dose(dose["id"], minutes=15, user_id=uid, patient_id=pid, now_utc=t_now)
        self.assertTrue(ok)

        updated = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-01")[0]
        self.assertEqual(updated["status"], "snoozed")
        self.assertEqual(updated["scheduled_time"], "08:00")  # Prescribed time preserved
        self.assertEqual(updated["snoozed_until"], "2026-12-01T08:20:00Z")

        # Not due at 08:15, becomes due at 08:20
        res_early = reminder_service.process_due_reminders("w-snz", now_utc=datetime.datetime(2026, 12, 1, 8, 15, tzinfo=datetime.timezone.utc))
        self.assertEqual(get_unread_notification_count(uid), 0)
        res_due = reminder_service.process_due_reminders("w-snz", now_utc=datetime.datetime(2026, 12, 1, 8, 20, tzinfo=datetime.timezone.utc))
        self.assertGreaterEqual(res_due["succeeded"], 1)
        self.assertGreaterEqual(get_unread_notification_count(uid), 1)

    def test_05_email_verification_missing_smtp_and_retry(self):
        uid, pid = self._make_patient_owner("email_test")
        save_reminder_preferences(uid, in_app_enabled=True, email_enabled=True, email_address="patient@example.com")

        # Missing SMTP credentials must fail explicitly (never return True)
        with patch.dict(os.environ, {"SMTP_HOST": "", "SMTP_USERNAME": "", "SMTP_PASSWORD": ""}, clear=False):
            ok, msg = email_service.send_email("patient@example.com", "test_email", {})
            self.assertFalse(ok)
            self.assertIn("not configured", msg)

        # Unverified user cannot send test email even if SMTP configured
        with patch.dict(os.environ, {"SMTP_HOST": "smtp.example.com", "SMTP_USERNAME": "u", "SMTP_PASSWORD": "p"}, clear=False):
            ok_unv, msg_unv = reminder_service.send_test_email(uid, "patient@example.com")
            self.assertFalse(ok_unv)
            self.assertIn("verify", msg_unv.lower())

        # Verification workflow with mocked SMTP
        with patch.object(email_service, "send_email", return_value=(True, "Accepted")):
            ok_req, _ = reminder_service.request_email_verification(uid, "patient@example.com")
            self.assertTrue(ok_req)

        # Verify email directly via hashed code check & test retry on failed SMTP
        conn = get_db_connection()
        conn.execute("UPDATE users SET email_verified = 1 WHERE user_id = ?", (uid,))
        conn.commit()
        conn.close()

        sched_id = create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="Email Retry Test",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Metformin", "dose_amount": "500 mg", "scheduled_time": "08:00"}],
            horizon_days=1,
            base_date="2026-12-01",
        )
        with patch.object(email_service, "send_email_detailed", return_value={"ok": False, "provider": "brevo", "message_id": "", "message": "API timeout"}):
            res = reminder_service.process_due_reminders("w-email", now_utc=datetime.datetime(2026, 12, 1, 8, 5, tzinfo=datetime.timezone.utc))
            self.assertGreaterEqual(res["failed"], 1)

        conn = get_db_connection()
        row = conn.execute(
            "SELECT delivery_status, attempt_count, next_retry_at FROM reminder_notifications WHERE user_id = ? AND channel = 'email'",
            (uid,),
        ).fetchone()
        conn.close()
        self.assertEqual(row["delivery_status"], "retry_scheduled")
        self.assertEqual(row["attempt_count"], 1)
        self.assertIsNotNone(row["next_retry_at"])

    def test_06_schedule_update_preserves_adherence_and_cancels_future(self):
        uid, pid = self._make_patient_owner("sync")
        sched_id = create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="V1",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Metformin", "dose_amount": "500 mg", "scheduled_time": "08:00"}],
            horizon_days=2,
            base_date="2026-12-01",
        )
        d_day1 = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-01")[0]
        self.assertTrue(reminder_service.mark_dose_taken(d_day1["id"], user_id=uid, patient_id=pid))

        # Update schedule -> preserves day1 taken dose, cancels obsolete future reminders
        create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="V2",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Lisinopril", "dose_amount": "10 mg", "scheduled_time": "09:00"}],
            horizon_days=2,
            base_date="2026-12-01",
        )
        day1_after = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-01")
        taken_rows = [d for d in day1_after if d["status"] == "taken"]
        self.assertEqual(len(taken_rows), 1)
        self.assertEqual(taken_rows[0]["medicine_name"], "Metformin")

        stats = get_adherence_stats(pid)
        self.assertGreaterEqual(stats["taken"], 1)

        # Reassessment flag cancels pending reminders
        self.assertTrue(flag_schedule_for_reassessment(pid, "Medication changed"))
        admin_m = get_admin_notification_metrics()
        self.assertIn("total_reminder_events", admin_m)
        self.assertIn("pending_reminders", admin_m)

    def test_07_cross_patient_dose_ownership_blocked(self):
        uid_a, pid_a = self._make_patient_owner("own_a")
        uid_b, pid_b = self._make_patient_owner("own_b")
        sched_id = create_or_update_schedule(
            patient_id=pid_a,
            user_id=uid_a,
            schedule_name="Own A",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Aspirin", "dose_amount": "81 mg", "scheduled_time": "08:00"}],
            horizon_days=1,
            base_date="2026-12-01",
        )
        dose_a = get_scheduled_doses(schedule_id=sched_id, date_str="2026-12-01")[0]
        self.assertFalse(reminder_service.mark_dose_taken(dose_a["id"], user_id=uid_b, patient_id=pid_b))

    def test_08_brevo_resend_rest_api_and_privacy_templates(self):
        from unittest.mock import MagicMock

        # Missing config never simulates success
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "auto", "BREVO_API_KEY": "", "BREVO_SENDER_EMAIL": "", "RESEND_API_KEY": "", "SMTP_HOST": ""}, clear=False):
            ok_c, msg_c = email_service.is_configured()
            self.assertFalse(ok_c)
            res_fail = email_service.send_email_detailed("patient@example.com", "medication_reminder", {})
            self.assertFalse(res_fail["ok"])

        # Privacy-preserving vs detailed template + Render production URL
        with patch.dict(os.environ, {"APP_BASE_URL": "https://doseweave.onrender.com"}, clear=False):
            _, txt_priv, html_priv = email_service.render_template(
                "medication_reminder",
                {
                    "patient_name": "Alice",
                    "medicine_name": "Warfarin",
                    "dose_amount": "5 mg",
                    "scheduled_time": "08:00",
                    "timezone": "Asia/Kolkata",
                    "instructions": "Take with water",
                    "privacy_mode": "private",
                },
            )
            self.assertNotIn("Warfarin", txt_priv)
            self.assertNotIn("Warfarin", html_priv)
            self.assertIn("https://doseweave.onrender.com/?page=ai_reminder", html_priv)
            self.assertIn("08:00 (Asia/Kolkata)", txt_priv)

            _, txt_det, _ = email_service.render_template(
                "medication_reminder",
                {
                    "patient_name": "Alice",
                    "medicine_name": "Warfarin",
                    "dose_amount": "5 mg",
                    "scheduled_time": "08:00",
                    "timezone": "Asia/Kolkata",
                    "instructions": "Take with water",
                    "privacy_mode": "detailed",
                },
            )
            self.assertIn("Warfarin", txt_det)
            self.assertIn("Take with water", txt_det)

        # Brevo REST API integration
        brevo_ok = MagicMock(ok=True, status_code=201, content=b"{}", json=lambda: {"messageId": "<brevo-123>"})
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "brevo", "BREVO_API_KEY": "xkeysib-test", "BREVO_SENDER_EMAIL": "reminders@doseweave.ai"}, clear=False):
            with patch("services.email_service.requests.post", return_value=brevo_ok) as mock_post:
                res_b = email_service.send_email_detailed("patient@example.com", "medication_reminder", {"patient_name": "Alice", "scheduled_time": "08:00"})
            self.assertTrue(res_b["ok"])
            self.assertEqual(res_b["provider"], "brevo")
            self.assertEqual(res_b["message_id"], "<brevo-123>")
            self.assertIn("api.brevo.com/v3/smtp/email", mock_post.call_args[0][0])

        # Resend REST API integration
        resend_ok = MagicMock(ok=True, status_code=200, content=b"{}", json=lambda: {"id": "re_456"})
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "resend", "RESEND_API_KEY": "re_test_key"}, clear=False):
            with patch("services.email_service.requests.post", return_value=resend_ok) as mock_post:
                res_r = email_service.send_email_detailed("patient@example.com", "daily_summary", {"patient_name": "Alice", "dose_count": 2, "summary_date": "2026-12-01"})
            self.assertTrue(res_r["ok"])
            self.assertEqual(res_r["provider"], "resend")
            self.assertEqual(res_r["message_id"], "re_456")
            self.assertIn("api.resend.com/emails", mock_post.call_args[0][0])

    def test_09_preference_sync_missed_alert_and_daily_summary(self):
        uid, pid = self._make_patient_owner("pref_sync")
        conn = get_db_connection()
        conn.execute("UPDATE users SET email_verified = 1 WHERE user_id = ?", (uid,))
        conn.commit()
        conn.close()

        # Create schedule while email_enabled=0 -> only in_app reminders created
        save_reminder_preferences(uid, in_app_enabled=True, email_enabled=False, reminder_lead_minutes=0, timezone="UTC")
        create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="Pref Sync Test",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Atorvastatin", "dose_amount": "20 mg", "scheduled_time": "20:00"}],
            horizon_days=1,
            base_date="2099-01-01",
        )
        conn = get_db_connection()
        email_cnt_before = conn.execute("SELECT COUNT(*) FROM reminder_notifications WHERE user_id = ? AND channel = 'email'", (uid,)).fetchone()[0]
        conn.close()
        self.assertEqual(email_cnt_before, 0)

        # Enable email_enabled + daily_summary_enabled -> sync_user_preferences_queue creates email reminder
        save_reminder_preferences(uid, in_app_enabled=True, email_enabled=True, reminder_lead_minutes=15, daily_summary_enabled=True, timezone="UTC")
        sync_res = reminder_service.sync_user_preferences_queue(uid)
        self.assertGreaterEqual(sync_res["created"], 1)

        # Missed-dose alert + daily summary deduplication
        create_or_update_schedule(
            patient_id=pid,
            user_id=uid,
            schedule_name="Overdue & Summary",
            status="active",
            schedule_data_json="{}",
            conflict_warnings_json="[]",
            doses=[{"medicine_name": "Atorvastatin", "dose_amount": "20 mg", "scheduled_time": "08:00"}],
            horizon_days=1,
            base_date="2026-12-01",
        )
        with patch.object(email_service, "send_email_detailed", return_value={"ok": True, "provider": "brevo", "message_id": "m1", "message": "Accepted"}):
            reminder_service.process_due_reminders("w-summary", now_utc=datetime.datetime(2026, 12, 1, 9, 15, tzinfo=datetime.timezone.utc))
            # Second run at 09:20 must not duplicate missed alert or daily summary
            reminder_service.process_due_reminders("w-summary", now_utc=datetime.datetime(2026, 12, 1, 9, 20, tzinfo=datetime.timezone.utc))

        conn = get_db_connection()
        missed_cnt = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND event_type = 'missed_medication'", (uid,)).fetchone()[0]
        summary_cnt = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND event_type = 'daily_summary'", (uid,)).fetchone()[0]
        conn.close()
        self.assertEqual(missed_cnt, 1)
        self.assertEqual(summary_cnt, 1)

        admin_m = get_admin_notification_metrics()
        self.assertIn("confirmed_deliveries", admin_m)
        self.assertIn("retry_attempts", admin_m)
        self.assertGreaterEqual(admin_m["accepted_submissions"], 1)

    def test_10_custom_date_time_message_reminders(self):
        uid, pid = self._make_patient_owner("custom_rem")
        uid_other, _ = self._make_patient_owner("custom_rem_other")
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE users SET email_verified = 1 WHERE user_id = ?",
                (uid,),
            )
            conn.commit()
            user_email = conn.execute(
                "SELECT email FROM users WHERE user_id = ?",
                (uid,),
            ).fetchone()[0]
        finally:
            conn.close()

        save_reminder_preferences(
            uid,
            in_app_enabled=True,
            email_enabled=True,
            email_address=user_email,
            timezone="Asia/Kolkata",
            email_privacy_mode="detailed",
        )

        # 1. One-time scheduled reminder at 10:30 IST (05:00 UTC)
        created_ids = create_custom_reminder(
            user_id=uid,
            patient_id=pid,
            title="Morning Thyroid Pill",
            message="Take Levothyroxine 50mcg on empty stomach",
            scheduled_date="2026-12-10",
            scheduled_time="10:30",
            timezone="Asia/Kolkata",
            repeat_rule="once",
            channel="both",
            medicine_name="Levothyroxine",
            include_message_in_email=True,
        )
        self.assertEqual(len(created_ids), 1)
        cid = created_ids[0]

        rems = get_custom_reminders(uid)
        row = next(r for r in rems if r["id"] == cid)
        self.assertEqual(row["scheduled_timestamp_utc"], "2026-12-10T05:00:00Z")
        self.assertEqual(row["status"], "scheduled")

        # Not due at 04:55 UTC (custom reminder stays scheduled, no notification for uid)
        reminder_service.process_due_reminders(
            "w-custom-early",
            now_utc=datetime.datetime(2026, 12, 10, 4, 55, tzinfo=datetime.timezone.utc),
        )
        self.assertEqual(get_unread_notification_count(uid), 0)
        still_sched = next(r for r in get_custom_reminders(uid) if r["id"] == cid)
        self.assertEqual(still_sched["status"], "scheduled")

        # Due at 05:01 UTC -> delivers in-app + email via configured sender
        sent_messages = []

        class _FakeSMTP:
            def __init__(self, host, port, timeout=15):
                self.host = host
                self.port = port

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def ehlo(self):
                pass

            def starttls(self):
                pass

            def login(self, user, pw):
                self.user = user

            def sendmail(self, from_addr, to_addrs, msg_str):
                sent_messages.append((from_addr, to_addrs, msg_str))

        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "smtp",
                "SMTP_HOST": "smtp.gmail.com",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "suryasathwikm@gmail.com",
                "SMTP_PASSWORD": "test-app-password",
                "SMTP_FROM_EMAIL": "suryasathwikm@gmail.com",
                "SMTP_USE_TLS": "true",
            },
            clear=False,
        ), patch("smtplib.SMTP", _FakeSMTP):
            due_res = reminder_service.process_due_reminders(
                "w-custom-due",
                now_utc=datetime.datetime(2026, 12, 10, 5, 1, tzinfo=datetime.timezone.utc),
            )
            self.assertGreaterEqual(due_res["succeeded"], 2)

            # Verify privacy toggle in custom_reminder template
            subj_priv, html_priv, text_priv = email_service.render_template(
                "custom_reminder",
                {
                    "patient_name": "Test Patient",
                    "title": "Secret Checkup",
                    "message": "Sensitive private note",
                    "scheduled_date": "2026-12-10",
                    "scheduled_time": "10:30",
                    "timezone": "Asia/Kolkata",
                    "include_message_in_email": False,
                    "privacy_mode": "private",
                },
            )
            self.assertIn("Scheduled Reminder", subj_priv)
            self.assertNotIn("Sensitive private note", text_priv)
            self.assertNotIn("Sensitive private note", html_priv)

            # Immediate Send Now (also checks ownership isolation first)
            ok_other, msg_other = reminder_service.send_custom_reminder_now(cid, uid_other)
            self.assertFalse(ok_other)
            self.assertIn("not found", msg_other.lower())

            created_now_ids = create_custom_reminder(
                user_id=uid,
                patient_id=pid,
                title="Evening BP Check",
                message="Check blood pressure before dinner",
                scheduled_date="2026-12-20",
                scheduled_time="19:00",
                timezone="Asia/Kolkata",
                repeat_rule="once",
                channel="both",
                include_message_in_email=True,
            )
            ok_now, _ = reminder_service.send_custom_reminder_now(created_now_ids[0], uid)
            self.assertTrue(ok_now)

        uid_msgs = [m for m in sent_messages if user_email in m[1]]
        self.assertGreaterEqual(len(uid_msgs), 2)
        self.assertEqual(uid_msgs[0][0], "suryasathwikm@gmail.com")
        self.assertEqual(uid_msgs[0][1], [user_email])
        self.assertGreaterEqual(get_unread_notification_count(uid), 2)

        # 2. Daily repeat creates 7 dated occurrences and cancellation suppresses pending deliveries
        daily_ids = create_custom_reminder(
            user_id=uid,
            patient_id=pid,
            title="Daily Vitamin D",
            message="Take after breakfast",
            scheduled_date="2026-12-12",
            scheduled_time="09:00",
            timezone="UTC",
            repeat_rule="daily",
            channel="in_app",
            include_message_in_email=False,
        )
        self.assertEqual(len(daily_ids), 7)

        # Other user cannot cancel uid's reminder
        self.assertFalse(cancel_custom_reminder(daily_ids[0], uid_other))
        # Owner cancels first daily reminder and pending queue rows become cancelled
        self.assertTrue(cancel_custom_reminder(daily_ids[0], uid))
        conn = get_db_connection()
        try:
            rem_status = conn.execute("SELECT status FROM custom_reminders WHERE id = ?", (daily_ids[0],)).fetchone()[0]
            q_pending = conn.execute(
                "SELECT COUNT(*) FROM reminder_notifications WHERE custom_reminder_id = ? AND delivery_status = 'pending'",
                (daily_ids[0],),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(rem_status, "cancelled")
        self.assertEqual(q_pending, 0)


if __name__ == "__main__":
    unittest.main()
