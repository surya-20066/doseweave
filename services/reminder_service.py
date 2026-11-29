"""
DoseWeave - Persistent Medication Reminder Service & Event Coordinator
Provides:
1. Date-aware daily schedule and dose tracking in the patient's configured timezone.
2. Ownership-validated adherence actions: Mark as Taken, Mark as Missed, Snooze (with persisted snoozed_until).
3. Atomic reminder processing (in-app notifications + verified-only SMTP email delivery with retries).
4. Clinical, schedule, health assessment, and account notification generation with deduplication.
5. Secure email verification workflow with hashed one-time codes and rate limiting.
"""

import os
import time
import hmac
import hashlib
import secrets
import datetime
import threading
from typing import List, Dict, Any, Optional, Tuple
from database.database import (
    get_db_connection,
    get_scheduled_doses,
    update_dose_status,
    get_reminder_preferences,
    create_reminder_notification,
    claim_due_reminder_notifications,
    mark_notification_sent,
    mark_notification_failed,
    get_active_schedule,
    get_user_by_id,
    get_patient,
    log_audit_event,
    create_in_app_notification,
    record_delivery_attempt,
    set_email_verification_token,
    verify_email_token,
)
from services.email_service import email_service
from utils.logging_config import logger


def _parse_utc_iso(ts: Optional[str]) -> Optional[datetime.datetime]:
    if not ts:
        return None
    try:
        s = str(ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _is_in_quiet_hours(pref: Dict[str, Any], now_utc: datetime.datetime) -> bool:
    if not pref.get("quiet_hours_enabled"):
        return False
    tz_name = pref.get("timezone") or "UTC"
    try:
        from zoneinfo import ZoneInfo
        local_dt = now_utc.astimezone(ZoneInfo(tz_name))
    except Exception:
        local_dt = now_utc
    cur_m = local_dt.hour * 60 + local_dt.minute
    try:
        sh, sm = [int(x) for x in str(pref.get("quiet_hours_start", "22:00")).split(":")[:2]]
        eh, em = [int(x) for x in str(pref.get("quiet_hours_end", "07:00")).split(":")[:2]]
        s_m = sh * 60 + sm
        e_m = eh * 60 + em
        if s_m <= e_m:
            return s_m <= cur_m < e_m
        return cur_m >= s_m or cur_m < e_m
    except Exception:
        return False


class ReminderService:
    _instance = None
    _worker_thread = None
    _worker_running = False
    _lock = threading.Lock()
    _rate_limit_map: Dict[str, List[float]] = {}

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(ReminderService, cls).__new__(cls)
            return cls._instance

    def start_background_worker(self):
        """Optional in-process fallback poller; primary production worker is workers/reminder_worker.py."""
        with self._lock:
            if not self._worker_running:
                self._worker_running = True
                self._worker_thread = threading.Thread(
                    target=self._worker_loop, daemon=True, name="DoseWeave-ReminderWorker"
                )
                self._worker_thread.start()
                logger.info("DoseWeave in-process reminder poller started.")

    def _worker_loop(self):
        interval = int(os.getenv("REMINDER_POLL_INTERVAL_SECONDS", "30") or 30)
        while self._worker_running:
            try:
                self.process_due_reminders(worker_id="app-thread")
            except Exception as e:
                logger.error(f"Error in reminder poller loop: {e}")
            time.sleep(max(5, interval))

    def process_due_reminders(
        self,
        worker_id: str = "worker-default",
        now_utc: Optional[datetime.datetime] = None,
    ) -> Dict[str, int]:
        """
        Atomically claims and processes currently due reminder events.
        Supports controlled clocks via `now_utc` for deterministic testing.
        """
        ref_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
        cutoff_iso = ref_now.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        due_notifs = claim_due_reminder_notifications(worker_id=worker_id, now_utc_iso=cutoff_iso, limit=50)

        processed = 0
        succeeded = 0
        failed = 0

        for notif in due_notifs:
            processed += 1
            nid = notif["id"]
            uid = notif["user_id"]
            pid = notif["patient_id"]
            dose_id = notif.get("scheduled_dose_id")
            channel = notif.get("channel", "in_app")
            pref = get_reminder_preferences(uid)

            try:
                if not pref.get("cat_medication_reminders", 1):
                    mark_notification_sent(nid, status="cancelled")
                    continue

                if channel == "in_app":
                    if not pref.get("in_app_enabled", 1):
                        mark_notification_sent(nid, status="cancelled")
                        continue
                    med_name = notif.get("medicine_name") or "Medication"
                    dose_amt = notif.get("dose_amount") or ""
                    sched_t = notif.get("scheduled_time") or ""
                    ev_type = notif.get("event_type") or "dose_due"
                    title = f"Medication Reminder: {med_name}" if ev_type != "dose_snoozed" else f"Snoozed Reminder: {med_name}"
                    msg = f"Scheduled for {sched_t} ({dose_amt}). {notif.get('instructions') or ''}".strip()
                    create_in_app_notification(
                        user_id=uid,
                        patient_id=pid,
                        category="medication_reminder",
                        event_type=ev_type,
                        title=title,
                        message=msg,
                        priority="high" if ev_type == "dose_due" else "standard",
                        action_page="ai_reminder",
                        action_label="Open Schedule",
                        related_schedule_id=notif.get("schedule_id"),
                        related_dose_id=dose_id,
                        dedupe_key=f"inapp:{notif.get('idempotency_key') or nid}",
                    )
                    mark_notification_sent(nid, status="available_in_app")
                    record_delivery_attempt(nid, uid, "in_app", "sqlite", int(notif.get("attempt_count") or 0) + 1, "sent", "")
                    succeeded += 1

                elif channel == "email":
                    if not pref.get("email_enabled", 0):
                        mark_notification_sent(nid, status="cancelled")
                        continue
                    if not notif.get("email_verified"):
                        err = "Email address is not verified; medical reminder blocked."
                        mark_notification_failed(nid, err)
                        record_delivery_attempt(nid, uid, "email", "smtp", int(notif.get("attempt_count") or 0) + 1, "failed", err)
                        failed += 1
                        continue
                    if _is_in_quiet_hours(pref, ref_now):
                        # Postpone reminder until quiet hours end without altering prescribed dose time
                        next_try = (ref_now + datetime.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
                        mark_notification_failed(nid, "Deferred during quiet hours", retry_at_iso=next_try)
                        continue

                    recipient = (pref.get("email_address") or notif.get("user_email") or "").strip()
                    tpl = "upcoming_reminder" if notif.get("event_type") == "dose_upcoming" else "medication_reminder"
                    ok, msg = email_service.send_email(
                        recipient_email=recipient,
                        template_type=tpl,
                        context={
                            "patient_name": notif.get("user_name") or "DoseWeave Patient",
                            "medicine_name": notif.get("medicine_name"),
                            "dose_amount": notif.get("dose_amount"),
                            "scheduled_time": notif.get("scheduled_time"),
                            "instructions": notif.get("instructions"),
                            "privacy_mode": pref.get("email_privacy_mode") or "private",
                            "action_page": "ai_reminder",
                        },
                    )
                    attempt_num = int(notif.get("attempt_count") or 0) + 1
                    max_att = int(notif.get("max_attempts") or 3)
                    if ok:
                        mark_notification_sent(nid, status="email_accepted")
                        record_delivery_attempt(nid, uid, "email", "smtp", attempt_num, "email_accepted", "")
                        succeeded += 1
                    else:
                        retry_iso = None
                        if attempt_num < max_att:
                            backoff_mins = 5 * (2 ** (attempt_num - 1))
                            retry_iso = (ref_now + datetime.timedelta(minutes=backoff_mins)).strftime("%Y-%m-%dT%H:%M:%SZ")
                        mark_notification_failed(nid, msg, retry_at_iso=retry_iso)
                        record_delivery_attempt(nid, uid, "email", "smtp", attempt_num, "retry_scheduled" if retry_iso else "failed", msg)
                        failed += 1
                else:
                    mark_notification_sent(nid, status="cancelled")
            except Exception as err:
                mark_notification_failed(nid, str(err))
                failed += 1

        return {"processed": processed, "succeeded": succeeded, "failed": failed}

    def get_patient_today_schedule(
        self,
        patient_id: int,
        target_date: Optional[str] = None,
        now_utc: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        """
        Calculates the date-specific dose breakdown for a patient in their configured timezone.
        """
        schedule = get_active_schedule(patient_id)
        if not schedule:
            return {
                "has_schedule": False,
                "doses": [],
                "next_dose": None,
                "upcoming": [],
                "overdue": [],
                "taken_today": [],
                "missed_today": [],
                "adherence_rate": 100.0,
            }

        patient = get_patient(patient_id) or {}
        tz_name = patient.get("timezone") or "UTC"
        ref_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
        try:
            from zoneinfo import ZoneInfo
            local_now = ref_now.astimezone(ZoneInfo(tz_name))
        except Exception:
            local_now = ref_now

        date_str = target_date or local_now.date().isoformat()
        all_doses = get_scheduled_doses(schedule_id=schedule["id"], date_str=date_str)
        cur_mins = local_now.hour * 60 + local_now.minute

        upcoming = []
        overdue = []
        taken_today = []
        missed_today = []
        next_dose = None
        min_future_diff = 999999

        for d in all_doses:
            t_str = d.get("scheduled_time", "08:00")
            parts = str(t_str).split(":")
            d_mins = int(parts[0]) * 60 + int(parts[1])
            status = d.get("status", "scheduled")

            snooze_dt = _parse_utc_iso(d.get("snoozed_until"))
            if status == "snoozed" and snooze_dt:
                if ref_now < snooze_dt:
                    d["is_currently_snoozed"] = True
                    try:
                        from zoneinfo import ZoneInfo
                        disp_dt = snooze_dt.astimezone(ZoneInfo(tz_name))
                    except Exception:
                        disp_dt = snooze_dt
                    d["snooze_display"] = disp_dt.strftime("%I:%M %p")
                else:
                    status = "scheduled"

            d["time_minutes"] = d_mins

            if status == "taken":
                taken_today.append(d)
            elif status == "missed":
                missed_today.append(d)
            elif status in ("scheduled", "snoozed"):
                if date_str < local_now.date().isoformat() or (date_str == local_now.date().isoformat() and d_mins < (cur_mins - 45)):
                    d["is_overdue"] = True
                    overdue.append(d)
                else:
                    d["is_overdue"] = False
                    upcoming.append(d)
                    diff = d_mins - cur_mins
                    if 0 <= diff < min_future_diff:
                        min_future_diff = diff
                        next_dose = d

        if not next_dose and overdue:
            next_dose = overdue[0]

        eligible_count = len(taken_today) + len(missed_today) + len(overdue)
        adherence_rate = round((len(taken_today) / eligible_count * 100.0), 1) if eligible_count > 0 else 100.0

        return {
            "has_schedule": True,
            "date": date_str,
            "timezone": tz_name,
            "schedule": schedule,
            "doses": all_doses,
            "next_dose": next_dose,
            "upcoming": upcoming,
            "overdue": overdue,
            "taken_today": taken_today,
            "missed_today": missed_today,
            "total_doses": len(all_doses),
            "adherence_rate": adherence_rate,
        }

    def mark_dose_taken(self, dose_id: int, user_id: Optional[int] = None, patient_id: Optional[int] = None) -> bool:
        success = update_dose_status(dose_id=dose_id, status="taken", notes="Dose confirmed taken by patient", patient_id=patient_id)
        if success and user_id:
            log_audit_event(user_id, "DOSE_TAKEN", "scheduled_doses", dose_id, "Patient marked dose as taken")
        return success

    def mark_dose_missed(self, dose_id: int, user_id: Optional[int] = None, patient_id: Optional[int] = None) -> bool:
        success = update_dose_status(
            dose_id=dose_id,
            status="missed",
            notes="Dose marked as missed. Do not double next dose; follow verified guidance.",
            patient_id=patient_id,
        )
        if success and user_id:
            log_audit_event(user_id, "DOSE_MISSED", "scheduled_doses", dose_id, "Patient marked dose as missed")
        return success

    def snooze_dose(
        self,
        dose_id: int,
        minutes: int = 30,
        user_id: Optional[int] = None,
        patient_id: Optional[int] = None,
        now_utc: Optional[datetime.datetime] = None,
    ) -> bool:
        """
        Persists snoozed_until UTC timestamp on the dose occurrence and schedules a snoozed
        reminder event without altering the prescribed administration time.
        """
        ref_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
        snooze_dt = ref_now + datetime.timedelta(minutes=max(1, int(minutes)))
        snooze_iso = snooze_dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        success = update_dose_status(
            dose_id=dose_id,
            status="snoozed",
            notes=f"Notification snoozed for {minutes} minutes (until {snooze_iso}); prescribed dose time unchanged.",
            patient_id=patient_id,
            snoozed_until=snooze_iso,
        )
        if not success:
            return False

        # Fetch dose owner/schedule to enqueue snoozed reminder event
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT d.id, d.schedule_id, COALESCE(d.schedule_version, 1) AS schedule_version,
                       d.patient_id, p.user_id
                FROM scheduled_doses d
                JOIN patients p ON d.patient_id = p.id
                WHERE d.id = ?
                """,
                (dose_id,),
            )
            row = cur.fetchone()
            if row:
                uid = user_id or row["user_id"]
                pid = row["patient_id"]
                pref = get_reminder_preferences(uid)
                if pref.get("in_app_enabled", 1):
                    create_reminder_notification(
                        scheduled_dose_id=dose_id,
                        user_id=uid,
                        patient_id=pid,
                        channel="in_app",
                        scheduled_for=snooze_iso,
                        schedule_id=row["schedule_id"],
                        schedule_version=row["schedule_version"],
                        event_type="dose_snoozed",
                        idempotency_key=f"dose:{dose_id}:snooze:in_app:{snooze_iso}",
                    )
        finally:
            conn.close()

        if user_id:
            log_audit_event(user_id, "DOSE_SNOOZED", "scheduled_doses", dose_id, f"Snoozed notification for {minutes} minutes")
        return True

    def notify_clinical_findings(
        self,
        user_id: int,
        patient_id: int,
        interaction_data: Optional[Dict[str, Any]] = None,
        schedule_result: Optional[Dict[str, Any]] = None,
        assessment_id: Optional[int] = None,
    ) -> int:
        """
        Generates deduplicated in-app notifications for verified clinical findings,
        schedule conflicts/activations, and new assessments.
        """
        created = 0
        pref = get_reminder_preferences(user_id)

        if interaction_data and pref.get("cat_clinical_alerts", 1):
            for dd in interaction_data.get("drug_drug", []):
                sev = str(dd.get("severity", "")).lower()
                if sev in ("major", "critical", "contraindicated", "high"):
                    pair = dd.get("pair") or f"{dd.get('drug1', '')} + {dd.get('drug2', '')}"
                    create_in_app_notification(
                        user_id=user_id,
                        patient_id=patient_id,
                        category="clinical_alert",
                        event_type="drug_interaction",
                        title=f"Clinical Interaction Alert: {pair}",
                        message=str(dd.get("description") or dd.get("mechanism") or "Documented drug interaction requires review."),
                        priority="critical" if sev in ("critical", "contraindicated") else "high",
                        action_page="ai_analysis",
                        action_label="View Clinical Analysis",
                        dedupe_key=f"ddi:{patient_id}:{pair.lower()}",
                    )
                    created += 1

            for alg in interaction_data.get("allergy_alerts", []):
                med_n = alg.get("medicine") or alg.get("allergen") or "Medication"
                create_in_app_notification(
                    user_id=user_id,
                    patient_id=patient_id,
                    category="clinical_alert",
                    event_type="allergy_alert",
                    title=f"Allergy Alert: {med_n}",
                    message=str(alg.get("description") or "Potential allergy match detected."),
                    priority="critical",
                    action_page="ai_analysis",
                    action_label="Review Allergy",
                    dedupe_key=f"allergy:{patient_id}:{med_n.lower()}",
                )
                created += 1

        if schedule_result and pref.get("cat_schedule_updates", 1):
            outcome = schedule_result.get("outcome")
            if outcome in ("CLINICAL_REVIEW_REQUIRED", "PARTIALLY_SCHEDULABLE"):
                create_in_app_notification(
                    user_id=user_id,
                    patient_id=patient_id,
                    category="schedule_update",
                    event_type="schedule_conflict",
                    title="Schedule Requires Clinical Review",
                    message=str(schedule_result.get("status_label") or "Unresolved conflicts prevent automatic schedule activation."),
                    priority="high",
                    action_page="ai_reminder",
                    action_label="Review Schedule",
                    dedupe_key=f"sched_block:{patient_id}:{outcome}",
                )
                created += 1

        if assessment_id and pref.get("cat_health_assessments", 1):
            create_in_app_notification(
                user_id=user_id,
                patient_id=patient_id,
                category="health_assessment",
                event_type="assessment_ready",
                title="New Clinical Risk Assessment Available",
                message="Your updated Detailed Clinical Analysis and personalized recommendations are ready.",
                priority="standard",
                action_page="ai_analysis",
                action_label="View Assessment",
                dedupe_key=f"assessment:{patient_id}:{assessment_id}",
            )
            created += 1

        return created

    def _check_rate_limit(self, key: str, max_calls: int = 3, window_sec: int = 300) -> bool:
        now = time.time()
        calls = [t for t in self._rate_limit_map.get(key, []) if now - t < window_sec]
        if len(calls) >= max_calls:
            self._rate_limit_map[key] = calls
            return False
        calls.append(now)
        self._rate_limit_map[key] = calls
        return True

    def request_email_verification(self, user_id: int, recipient_email: str) -> Tuple[bool, str]:
        if not self._check_rate_limit(f"verify:{user_id}", max_calls=3, window_sec=300):
            return False, "Rate limit reached. Please wait a few minutes before requesting another verification email."
        code = f"{secrets.randbelow(900000) + 100000}"
        token_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
        exp_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
        set_email_verification_token(user_id, token_hash, exp_iso)

        user = get_user_by_id(user_id) or {}
        ok, msg = email_service.send_email(
            recipient_email=recipient_email,
            template_type="email_verification",
            context={"patient_name": user.get("full_name", "Patient"), "verification_code": code},
        )
        if not ok:
            return False, msg
        log_audit_event(user_id, "EMAIL_VERIFICATION_SENT", "users", user_id, "Verification email submitted to SMTP provider")
        return True, "Verification email submitted. Enter the 6-digit code from your inbox."

    def confirm_email_verification(self, user_id: int, code: str) -> Tuple[bool, str]:
        if not code or not code.strip():
            return False, "Please enter the 6-digit verification code."
        token_hash = hashlib.sha256(code.strip().encode("utf-8")).hexdigest()
        ok, msg = verify_email_token(user_id, token_hash)
        if ok:
            create_in_app_notification(
                user_id=user_id,
                patient_id=None,
                category="account",
                event_type="email_verified",
                title="Email Verification Completed",
                message="Your email address has been verified for DoseWeave notifications.",
                priority="standard",
                action_page="profile",
                action_label="Notification Settings",
                dedupe_key=f"email_verified:{user_id}",
            )
            log_audit_event(user_id, "EMAIL_VERIFIED", "users", user_id, "Patient verified notification email")
        return ok, msg

    def send_test_email(self, user_id: int, recipient_email: str) -> Tuple[bool, str]:
        if not self._check_rate_limit(f"test_email:{user_id}", max_calls=3, window_sec=300):
            return False, "Rate limit reached. Please wait a few minutes before sending another test email."
        user = get_user_by_id(user_id) or {}
        if not user.get("email_verified"):
            return False, "Please verify your email address before sending test medical/notification emails."
        ok, msg = email_service.send_email(
            recipient_email=recipient_email,
            template_type="test_email",
            context={"patient_name": user.get("full_name", "Patient")},
        )
        record_delivery_attempt(None, user_id, "email", "smtp", 1, "email_accepted" if ok else "failed", "" if ok else msg)
        return ok, msg

    def send_email_notification(
        self,
        recipient_email: str,
        medicine_name: str,
        dose_amount: str,
        scheduled_time: str,
        instructions: str,
        privacy_mode: str = "private",
    ) -> Tuple[bool, str]:
        """Legacy wrapper delegating to EmailService (never simulates success without SMTP)."""
        return email_service.send_email(
            recipient_email=recipient_email,
            template_type="medication_reminder",
            context={
                "medicine_name": medicine_name,
                "dose_amount": dose_amount,
                "scheduled_time": scheduled_time,
                "instructions": instructions,
                "privacy_mode": privacy_mode,
            },
        )


reminder_service = ReminderService()
