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
    sync_pending_reminders_for_user,
    verify_email_token,
    mark_custom_reminder_status,
    get_custom_reminders,
    create_custom_reminder,
    cancel_custom_reminder,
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
        self._process_missed_and_summary_alerts(ref_now)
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
                    cr_id = notif.get("custom_reminder_id")
                    if cr_id:
                        title = notif.get("custom_title") or f"Reminder: {med_name}"
                        sched_d = notif.get("scheduled_date") or ""
                        when_s = f"{sched_d} {sched_t}".strip()
                        msg = f"[{when_s}] {notif.get('custom_message') or notif.get('instructions') or ''}".strip()
                    else:
                        title = f"Medication Reminder: {med_name}" if ev_type != "dose_snoozed" else f"Snoozed Reminder: {med_name}"
                        msg = f"Scheduled for {sched_t} ({dose_amt}). {notif.get('instructions') or ''}".strip()
                    create_in_app_notification(
                        user_id=uid,
                        patient_id=pid if pid else None,
                        category="medication_reminder",
                        event_type=ev_type,
                        title=title,
                        message=msg,
                        priority="high" if ev_type in ("dose_due", "custom_reminder") else "standard",
                        action_page="ai_reminder",
                        action_label="Open Schedule",
                        related_schedule_id=notif.get("schedule_id"),
                        related_dose_id=dose_id,
                        dedupe_key=f"inapp:{notif.get('idempotency_key') or nid}",
                    )
                    mark_notification_sent(nid, status="available_in_app")
                    if cr_id:
                        mark_custom_reminder_status(int(cr_id), "sent")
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
                    ev_type = notif.get("event_type") or "dose_due"
                    cr_id = notif.get("custom_reminder_id")
                    if cr_id:
                        tpl = "custom_reminder"
                    elif ev_type == "dose_upcoming":
                        tpl = "upcoming_reminder"
                    elif ev_type == "missed_medication":
                        tpl = "missed_medication"
                    else:
                        tpl = "medication_reminder"
                    send_res = email_service.send_email_detailed(
                        recipient_email=recipient,
                        template_type=tpl,
                        context={
                            "patient_name": notif.get("user_name") or "DoseWeave Patient",
                            "medicine_name": notif.get("medicine_name"),
                            "dose_amount": notif.get("dose_amount"),
                            "scheduled_date": notif.get("scheduled_date"),
                            "scheduled_time": notif.get("scheduled_time"),
                            "timezone": notif.get("custom_timezone") or pref.get("timezone") or "UTC",
                            "instructions": notif.get("instructions"),
                            "custom_title": notif.get("custom_title"),
                            "custom_message": notif.get("custom_message"),
                            "include_message_in_email": bool(notif.get("include_message_in_email", 1)),
                            "privacy_mode": pref.get("email_privacy_mode") or "private",
                            "action_page": "ai_reminder",
                        },
                    )
                    ok = bool(send_res.get("ok"))
                    msg = str(send_res.get("message") or "")
                    prov = str(send_res.get("provider") or "email_api")
                    msg_id = str(send_res.get("message_id") or "")
                    attempt_num = int(notif.get("attempt_count") or 0) + 1
                    max_att = int(notif.get("max_attempts") or 3)
                    if ok:
                        mark_notification_sent(nid, status="email_accepted")
                        if cr_id:
                            mark_custom_reminder_status(int(cr_id), "sent")
                        record_delivery_attempt(nid, uid, "email", prov, attempt_num, "email_accepted", f"message_id={msg_id}" if msg_id else "")
                        succeeded += 1
                    else:
                        retry_iso = None
                        if attempt_num < max_att:
                            backoff_mins = 5 * (2 ** (attempt_num - 1))
                            retry_iso = (ref_now + datetime.timedelta(minutes=backoff_mins)).strftime("%Y-%m-%dT%H:%M:%SZ")
                        mark_notification_failed(nid, msg, retry_at_iso=retry_iso)
                        if cr_id and not retry_iso:
                            mark_custom_reminder_status(int(cr_id), "failed")
                        record_delivery_attempt(nid, uid, "email", prov, attempt_num, "retry_scheduled" if retry_iso else "failed", msg)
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
                       d.patient_id, p.user_id, COALESCE(u.email_verified, 0) AS email_verified
                FROM scheduled_doses d
                JOIN patients p ON d.patient_id = p.id
                JOIN users u ON p.user_id = u.user_id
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
                if pref.get("email_enabled", 0) and row["email_verified"]:
                    create_reminder_notification(
                        scheduled_dose_id=dose_id,
                        user_id=uid,
                        patient_id=pid,
                        channel="email",
                        scheduled_for=snooze_iso,
                        schedule_id=row["schedule_id"],
                        schedule_version=row["schedule_version"],
                        event_type="dose_snoozed",
                        idempotency_key=f"dose:{dose_id}:snooze:email:{snooze_iso}",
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
        res = email_service.send_email_detailed(
            recipient_email=recipient_email,
            template_type="test_email",
            context={"patient_name": user.get("full_name", "Patient")},
        )
        ok = bool(res.get("ok"))
        msg = str(res.get("message") or "")
        prov = str(res.get("provider") or "email_api")
        record_delivery_attempt(None, user_id, "email", prov, 1, "email_accepted" if ok else "failed", "" if ok else msg)
        return ok, msg

    def sync_user_preferences_queue(self, user_id: int) -> Dict[str, int]:
        """Synchronizes pending reminder_notifications when user preferences change."""
        return sync_pending_reminders_for_user(user_id)

    def _process_missed_and_summary_alerts(self, ref_now: datetime.datetime) -> None:
        """
        Enqueues deduplicated missed-medication follow-ups (for doses >45 mins overdue)
        and daily medication summary notifications when enabled by user preferences.
        """
        overdue_cutoff = (ref_now - datetime.timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            # 1. Missed-medication alerts for overdue scheduled doses
            cur.execute(
                """
                SELECT d.id AS dose_id, d.schedule_id, COALESCE(d.schedule_version, 1) AS schedule_version,
                       d.patient_id, d.medicine_name, d.dose_amount, d.scheduled_time, d.scheduled_timestamp_utc,
                       COALESCE(ms.user_id, p.user_id) AS user_id, COALESCE(u.email_verified, 0) AS email_verified
                FROM scheduled_doses d
                JOIN medication_schedules ms ON d.schedule_id = ms.id
                LEFT JOIN patients p ON d.patient_id = p.id
                JOIN users u ON COALESCE(ms.user_id, p.user_id) = u.user_id
                WHERE ms.status IN ('active', 'confirmed')
                  AND d.status = 'scheduled'
                  AND d.scheduled_timestamp_utc IS NOT NULL
                  AND d.scheduled_timestamp_utc <= ?
                  AND d.scheduled_timestamp_utc >= ?
                """,
                (overdue_cutoff, (ref_now - datetime.timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")),
            )
            overdue_rows = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

        due_now_iso = ref_now.strftime("%Y-%m-%dT%H:%M:%SZ")
        for row in overdue_rows:
            uid = row["user_id"]
            pref = get_reminder_preferences(uid)
            if not pref.get("missed_dose_followup_enabled", 1) or not pref.get("cat_medication_reminders", 1):
                continue
            if pref.get("in_app_enabled", 1):
                create_in_app_notification(
                    user_id=uid,
                    patient_id=row["patient_id"],
                    category="medication_reminder",
                    event_type="missed_medication",
                    title=f"Missed Dose Follow-Up: {row['medicine_name']}",
                    message=f"Dose scheduled at {row['scheduled_time']} ({row.get('dose_amount') or ''}) is overdue. Please record Taken or Missed.",
                    priority="high",
                    action_page="ai_reminder",
                    action_label="Review Dose",
                    related_schedule_id=row["schedule_id"],
                    related_dose_id=row["dose_id"],
                    dedupe_key=f"missed:{row['dose_id']}:in_app",
                )
            if pref.get("email_enabled", 0) and row["email_verified"]:
                create_reminder_notification(
                    scheduled_dose_id=row["dose_id"],
                    user_id=uid,
                    patient_id=row["patient_id"],
                    channel="email",
                    scheduled_for=due_now_iso,
                    schedule_id=row["schedule_id"],
                    schedule_version=row["schedule_version"],
                    event_type="missed_medication",
                    idempotency_key=f"missed:{row['dose_id']}:email",
                )

        # 2. Daily medication summary (once per local day after 07:30 local time)
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT rp.user_id, rp.timezone, rp.in_app_enabled, rp.email_enabled, rp.email_address,
                       rp.email_privacy_mode, u.full_name, u.email AS user_email, COALESCE(u.email_verified, 0) AS email_verified
                FROM reminder_preferences rp
                JOIN users u ON rp.user_id = u.user_id
                WHERE COALESCE(rp.daily_summary_enabled, 0) = 1
                  AND u.status = 'active'
                """
            )
            summary_users = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

        for su in summary_users:
            uid = su["user_id"]
            tz_name = su.get("timezone") or "UTC"
            try:
                from zoneinfo import ZoneInfo
                local_dt = ref_now.astimezone(ZoneInfo(tz_name))
            except Exception:
                local_dt = ref_now
            if (local_dt.hour * 60 + local_dt.minute) < (7 * 60 + 30):
                continue
            local_date = local_dt.date().isoformat()
            conn = get_db_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT d.medicine_name, d.dose_amount, d.scheduled_time, d.patient_id
                    FROM scheduled_doses d
                    JOIN medication_schedules ms ON d.schedule_id = ms.id
                    LEFT JOIN patients p ON d.patient_id = p.id
                    WHERE COALESCE(ms.user_id, p.user_id) = ? AND ms.status IN ('active', 'confirmed')
                      AND d.scheduled_date = ? AND d.status = 'scheduled'
                    ORDER BY d.scheduled_time ASC
                    """,
                    (uid, local_date),
                )
                day_doses = [dict(r) for r in cur.fetchall()]
            finally:
                conn.close()

            if not day_doses:
                continue
            pid = day_doses[0]["patient_id"]
            if su.get("in_app_enabled", 1):
                create_in_app_notification(
                    user_id=uid,
                    patient_id=pid,
                    category="medication_reminder",
                    event_type="daily_summary",
                    title=f"Daily Medication Summary ({local_date})",
                    message=f"You have {len(day_doses)} scheduled dose(s) today. Open DoseWeave to view your schedule.",
                    priority="standard",
                    action_page="ai_reminder",
                    action_label="View Today's Schedule",
                    dedupe_key=f"summary:{uid}:{local_date}:in_app",
                )
            if su.get("email_enabled", 0) and su.get("email_verified"):
                recipient = (su.get("email_address") or su.get("user_email") or "").strip()
                if recipient:
                    # Deduplicate daily summary email via notifications/delivery_attempts
                    dedupe_id = f"summary:{uid}:{local_date}:email"
                    conn = get_db_connection()
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT 1 FROM notifications WHERE dedupe_key = ?", (dedupe_id,))
                        already = cur.fetchone() is not None
                    finally:
                        conn.close()
                    if not already:
                        lines = [f"- {d['scheduled_time']}: {d['medicine_name']} ({d['dose_amount']})" for d in day_doses]
                        res = email_service.send_email_detailed(
                            recipient_email=recipient,
                            template_type="daily_summary",
                            context={
                                "patient_name": su.get("full_name") or "DoseWeave Patient",
                                "dose_count": len(day_doses),
                                "summary_date": local_date,
                                "summary_lines": lines,
                                "privacy_mode": su.get("email_privacy_mode") or "private",
                                "action_page": "ai_reminder",
                            },
                        )
                        if res.get("ok"):
                            create_in_app_notification(
                                user_id=uid,
                                patient_id=pid,
                                category="account",
                                event_type="daily_summary_email",
                                title="Daily Summary Email Submitted",
                                message=f"Daily summary for {local_date} accepted by {res.get('provider')}.",
                                priority="low",
                                dedupe_key=dedupe_id,
                            )
                        record_delivery_attempt(
                            None, uid, "email", str(res.get("provider") or "email_api"),
                            1, "email_accepted" if res.get("ok") else "failed",
                            f"message_id={res.get('message_id')}" if res.get("ok") and res.get("message_id") else str(res.get("message") or ""),
                        )

    def send_custom_reminder_now(self, custom_reminder_id: int, user_id: int) -> Tuple[bool, str]:
        """Immediately dispatches a user's custom reminder (verified ownership + email verification enforced)."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT cr.*, u.email AS user_email, u.full_name AS user_name, COALESCE(u.email_verified, 0) AS email_verified
                FROM custom_reminders cr
                JOIN users u ON cr.user_id = u.user_id
                WHERE cr.id = ? AND cr.user_id = ?
                """,
                (custom_reminder_id, user_id),
            )
            row = cur.fetchone()
        finally:
            conn.close()

        if not row:
            return False, "Reminder not found or access denied."
        cr = dict(row)
        pref = get_reminder_preferences(user_id)
        ch = (cr.get("channel") or "both").lower()

        in_app_done = False
        if ch in ("in_app", "both") and pref.get("in_app_enabled", 1):
            create_in_app_notification(
                user_id=user_id,
                patient_id=cr.get("patient_id") or None,
                category="medication_reminder",
                event_type="custom_reminder",
                title=cr.get("title") or "Scheduled Reminder",
                message=f"[{cr.get('scheduled_date')} {cr.get('scheduled_time')}] {cr.get('message') or ''}".strip(),
                priority="high",
                action_page="ai_reminder",
                action_label="Open AI Reminder",
                dedupe_key=f"custom_now:{custom_reminder_id}:{int(time.time())}",
            )
            in_app_done = True

        if ch in ("email", "both"):
            if not cr.get("email_verified"):
                return in_app_done, "In-app notification created, but email was blocked because your email address is not verified yet."
            recipient = (pref.get("email_address") or cr.get("user_email") or "").strip()
            send_res = email_service.send_email_detailed(
                recipient_email=recipient,
                template_type="custom_reminder",
                context={
                    "patient_name": cr.get("user_name") or "DoseWeave Patient",
                    "scheduled_date": cr.get("scheduled_date"),
                    "scheduled_time": cr.get("scheduled_time"),
                    "timezone": cr.get("timezone") or pref.get("timezone") or "UTC",
                    "custom_title": cr.get("title"),
                    "custom_message": cr.get("message"),
                    "include_message_in_email": bool(cr.get("include_message_in_email", 1)),
                    "privacy_mode": pref.get("email_privacy_mode") or "private",
                    "action_page": "ai_reminder",
                },
            )
            ok = bool(send_res.get("ok"))
            msg = str(send_res.get("message") or "")
            prov = str(send_res.get("provider") or "email_api")
            record_delivery_attempt(None, user_id, "email", prov, 1, "email_accepted" if ok else "failed", msg)
            if ok:
                mark_custom_reminder_status(custom_reminder_id, "sent")
                return True, f"Reminder dispatched to {recipient}: {msg}"
            return False, msg

        if in_app_done:
            mark_custom_reminder_status(custom_reminder_id, "sent")
            return True, "In-app reminder sent."
        return False, "No active notification channel enabled for this reminder."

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
