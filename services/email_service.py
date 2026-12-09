"""
DoseWeave AI - Email Delivery & Responsive Template Service
Supports server-side HTTPS REST APIs (Brevo [recommended], Resend) and optional SMTP fallback,
with privacy-preserving templates and honest provider-acceptance tracking.
Never reports success when credentials are missing or transmission fails.
"""

import os
import smtplib
import html as html_lib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, Any, Tuple
import requests
from utils.logging_config import logger


class EmailService:
    BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
    RESEND_API_URL = "https://api.resend.com/emails"

    def _config(self) -> Dict[str, Any]:
        provider_pref = os.getenv("EMAIL_PROVIDER", "auto").strip().lower() or "auto"
        brevo_key = os.getenv("BREVO_API_KEY", "").strip()
        brevo_sender_email = (
            os.getenv("BREVO_SENDER_EMAIL", "").strip()
            or os.getenv("EMAIL_FROM", "").strip()
            or os.getenv("SMTP_FROM_EMAIL", "").strip()
        )
        brevo_sender_name = os.getenv("BREVO_SENDER_NAME", "DoseWeave AI").strip() or "DoseWeave AI"

        resend_key = os.getenv("RESEND_API_KEY", "").strip()
        resend_from = (
            os.getenv("RESEND_FROM_EMAIL", "").strip()
            or os.getenv("EMAIL_FROM", "").strip()
            or os.getenv("SMTP_FROM_EMAIL", "").strip()
            or "DoseWeave AI <onboarding@resend.dev>"
        )

        host = os.getenv("SMTP_HOST", "").strip()
        port_raw = os.getenv("SMTP_PORT", "587").strip()
        username = (os.getenv("SMTP_USERNAME") or os.getenv("SMTP_USER") or "").strip()
        password = os.getenv("SMTP_PASSWORD", "").strip()
        from_email = (os.getenv("SMTP_FROM_EMAIL") or os.getenv("SMTP_FROM") or username or "noreply@doseweave.ai").strip()
        use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() in ("1", "true", "yes")
        timeout = int(os.getenv("SMTP_TIMEOUT_SECONDS", "15") or 15)

        render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
        base_url = (
            os.getenv("APP_BASE_URL", "").strip()
            or render_url
            or "http://localhost:8501"
        ).rstrip("/")
        if render_url and ("localhost" in base_url or "127.0.0.1" in base_url):
            base_url = render_url

        return {
            "provider_pref": provider_pref,
            "brevo_key": brevo_key,
            "brevo_sender_email": brevo_sender_email,
            "brevo_sender_name": brevo_sender_name,
            "resend_key": resend_key,
            "resend_from": resend_from,
            "host": host,
            "port": int(port_raw) if port_raw.isdigit() else 587,
            "username": username,
            "password": password,
            "from_email": from_email,
            "use_tls": use_tls,
            "timeout": timeout,
            "base_url": base_url,
        }

    def _active_provider(self, cfg: Dict[str, Any]) -> str:
        pref = cfg["provider_pref"]
        if pref == "brevo":
            return "brevo" if (cfg["brevo_key"] and cfg["brevo_sender_email"]) else ""
        if pref == "resend":
            return "resend" if cfg["resend_key"] else ""
        if pref == "smtp":
            return "smtp" if (cfg["host"] and cfg["username"] and cfg["password"]) else ""

        # Auto mode: prefer HTTPS REST APIs (Brevo -> Resend) over SMTP
        if cfg["brevo_key"] and cfg["brevo_sender_email"]:
            return "brevo"
        if cfg["resend_key"]:
            return "resend"
        if cfg["host"] and cfg["username"] and cfg["password"]:
            return "smtp"
        return ""

    def is_configured(self) -> Tuple[bool, str]:
        cfg = self._config()
        provider = self._active_provider(cfg)
        if provider == "brevo":
            return True, f"Brevo REST API configured (sender: {cfg['brevo_sender_email']})"
        if provider == "resend":
            return True, f"Resend REST API configured (from: {cfg['resend_from']})"
        if provider == "smtp":
            return True, f"SMTP configured ({cfg['host']}:{cfg['port']})"
        if cfg["brevo_key"] and not cfg["brevo_sender_email"]:
            return False, "BREVO_API_KEY is set, but BREVO_SENDER_EMAIL is missing."
        return False, "Email provider is not configured. Set BREVO_API_KEY + BREVO_SENDER_EMAIL (recommended) or RESEND_API_KEY in environment."

    def render_template(self, template_type: str, context: Dict[str, Any]) -> Tuple[str, str, str]:
        """
        Builds (subject, text_body, html_body) for DoseWeave notification templates.
        Uses privacy-preserving wording by default unless privacy_mode == 'detailed'.
        Never includes authentication tokens or sensitive medical records.
        """
        cfg = self._config()
        base_url = cfg["base_url"]
        privacy_mode = context.get("privacy_mode", "private")
        patient_name = context.get("patient_name") or "DoseWeave Patient"
        med_name = context.get("medicine_name") or "your scheduled medication"
        dose_amount = context.get("dose_amount") or ""
        sched_time = context.get("scheduled_time") or ""
        tz_label = context.get("timezone") or ""
        time_display = f"{sched_time} ({tz_label})" if sched_time and tz_label else sched_time
        instructions = context.get("instructions") or ""
        action_url = f"{base_url}/?page={context.get('action_page', 'ai_reminder')}"

        if template_type == "email_verification":
            code = context.get("verification_code", "")
            subject = "DoseWeave AI — Verify Your Email Address"
            headline = "Verify Your Notification Email"
            body_text = (
                f"Enter this one-time verification code in your DoseWeave User Profile -> Notification Settings:\n\n"
                f"Verification Code: {code}\n\n"
                f"This code expires in 15 minutes. If you did not request this, ignore this email."
            )
            cta_label = "Open Notification Settings"
            action_url = f"{base_url}/?page=profile"
        elif template_type == "test_email":
            subject = "DoseWeave AI — Test Notification Email"
            headline = "Email Delivery Test Successful"
            body_text = (
                "This test email confirms that DoseWeave AI can submit emails through its configured email provider. "
                "Your medication reminders will follow your selected privacy, timezone, and channel preferences."
            )
            cta_label = "Manage Notification Settings"
            action_url = f"{base_url}/?page=profile"
        elif template_type in ("medication_reminder", "upcoming_reminder"):
            is_up = (template_type == "upcoming_reminder")
            subject = "DoseWeave AI — Upcoming Medication Reminder" if is_up else "DoseWeave AI — Scheduled Medication Reminder"
            headline = "Upcoming Medication Reminder" if is_up else "Scheduled Medication Reminder"
            time_line = f"Scheduled Reminder Time: {time_display}\n" if time_display else ""
            if privacy_mode == "detailed" and context.get("medicine_name"):
                body_text = (
                    f"Reminder for {med_name}" + (f" ({dose_amount})" if dose_amount else "") + ".\n"
                    + time_line
                    + (f"Confirmed Instructions: {instructions}\n" if instructions else "")
                    + "Please follow your confirmed medication instructions and sign in to DoseWeave to mark this dose as Taken, Missed, or Snooze."
                )
            else:
                body_text = (
                    time_line
                    + "Your scheduled medication reminder is due. "
                    "Please follow your confirmed medication instructions and sign in to DoseWeave to view details and record your dose."
                )
            cta_label = "Open Medication Dashboard"
        elif template_type == "custom_reminder":
            custom_title = (context.get("custom_title") or "Scheduled Reminder").strip()
            custom_message = (context.get("custom_message") or "").strip()
            sched_date = (context.get("scheduled_date") or "").strip()
            include_msg = bool(context.get("include_message_in_email", True)) or (privacy_mode == "detailed")
            when_str = f"{sched_date} at {time_display}".strip() if sched_date and time_display else (time_display or sched_date)
            when_line = f"Scheduled Date & Time: {when_str}\n" if when_str else ""
            if include_msg and custom_message:
                subject = f"DoseWeave AI — {custom_title}"
                headline = custom_title
                body_text = (
                    when_line
                    + f"Reminder Message: {custom_message}\n\n"
                    + "Please follow your confirmed medication instructions and check your DoseWeave AI Reminder schedule."
                )
            else:
                subject = "DoseWeave AI — Scheduled Reminder"
                headline = "Your Scheduled Reminder"
                body_text = (
                    when_line
                    + "You have a scheduled reminder in DoseWeave AI. Sign in to view your custom note and medication schedule."
                )
            cta_label = "Open AI Reminder Dashboard"
        elif template_type == "daily_summary":
            subject = "DoseWeave AI — Daily Medication Summary"
            headline = "Your Daily Medication Summary"
            dose_count = context.get("dose_count", 0)
            summary_date = context.get("summary_date", "today")
            if privacy_mode == "detailed" and context.get("summary_lines"):
                body_text = (
                    f"You have {dose_count} scheduled dose(s) for {summary_date}:\n"
                    + "\n".join(context["summary_lines"])
                    + "\n\nPlease follow your confirmed medication instructions."
                )
            else:
                body_text = (
                    f"You have {dose_count} scheduled medication reminder(s) for {summary_date}. "
                    "Sign in to your DoseWeave medication dashboard to view your schedule and record doses."
                )
            cta_label = "Open Medication Dashboard"
        elif template_type in ("adherence_followup", "missed_medication"):
            subject = "DoseWeave AI — Missed Medication Follow-Up"
            headline = "Medication Dose Follow-Up"
            time_line = f"Scheduled Time: {time_display}\n" if time_display else ""
            if privacy_mode == "detailed" and context.get("medicine_name"):
                body_text = (
                    f"Your scheduled dose of {med_name}" + (f" ({dose_amount})" if dose_amount else "") + " has not been recorded yet.\n"
                    + time_line
                    + "Please follow your confirmed medication instructions and sign in to DoseWeave to mark it Taken or Missed."
                )
            else:
                body_text = (
                    time_line
                    + "You have an unrecorded medication dose in your active schedule. "
                    "Sign in to DoseWeave to record whether the dose was taken or review your confirmed instructions."
                )
            cta_label = "Review Today's Doses"
        elif template_type == "schedule_update":
            subject = "DoseWeave AI — Medication Schedule Updated"
            headline = "Medication Schedule Updated"
            body_text = (
                "Your medication schedule has been updated in DoseWeave. "
                "Sign in to review your confirmed schedule and upcoming reminder timings."
            )
            cta_label = "View Updated Schedule"
        elif template_type == "clinical_review":
            subject = "DoseWeave AI — Clinical Review Recommended"
            headline = "Clinical Safety Review Recommended"
            body_text = (
                "A medication safety check in DoseWeave flagged an item that requires your review. "
                "Sign in to DoseWeave to inspect your Detailed Clinical Analysis and recommendations."
            )
            cta_label = "Open Clinical Analysis"
            action_url = f"{base_url}/?page=ai_analysis"
        elif template_type == "course_completion":
            subject = "DoseWeave AI — Medication Course Update"
            headline = "Scheduled Medication Course Completed"
            body_text = (
                "A scheduled medication course in your DoseWeave regimen has reached its planned end date. "
                "Sign in to review your medication list and consult your clinician if a refill is needed."
            )
            cta_label = "View Medications"
        else:
            subject = "DoseWeave AI — Notification"
            headline = "DoseWeave Notification"
            body_text = context.get("message") or "You have a new notification in DoseWeave AI. Sign in to view details."
            cta_label = "Open DoseWeave"

        text_body = (
            f"Hello {patient_name},\n\n{body_text}\n\n"
            f"{cta_label}: {action_url}\n\n"
            "Always follow your confirmed medication instructions.\n"
            "— DoseWeave AI Clinical Safety Platform\n"
        )

        esc_headline = html_lib.escape(headline)
        esc_patient = html_lib.escape(patient_name)
        esc_body = "<br>".join(html_lib.escape(body_text).splitlines())
        esc_url = html_lib.escape(action_url)
        esc_cta = html_lib.escape(cta_label)

        html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#F8FAFC;font-family:Inter,Arial,sans-serif;color:#0F172A;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="560" cellspacing="0" cellpadding="0" style="max-width:560px;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:14px;overflow:hidden;">
          <tr>
            <td style="background:#1D4ED8;padding:18px 24px;color:#FFFFFF;font-weight:800;font-size:18px;">
              ✚ DoseWeave AI
            </td>
          </tr>
          <tr>
            <td style="padding:24px;">
              <h2 style="margin:0 0 12px 0;font-size:20px;color:#0F172A;">{esc_headline}</h2>
              <p style="margin:0 0 14px 0;font-size:14px;color:#334155;line-height:1.5;">Hello {esc_patient},</p>
              <p style="margin:0 0 20px 0;font-size:14px;color:#334155;line-height:1.6;">{esc_body}</p>
              <a href="{esc_url}" style="display:inline-block;background:#2563EB;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:11px 20px;border-radius:8px;">{esc_cta}</a>
            </td>
          </tr>
          <tr>
            <td style="background:#F8FAFC;border-top:1px solid #E2E8F0;padding:14px 24px;font-size:12px;color:#64748B;">
              Please follow your confirmed medication instructions. Automated reminder from DoseWeave AI.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
        return subject, text_body, html_body

    def send_email_detailed(
        self,
        recipient_email: str,
        template_type: str,
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Submits an email via configured REST API (Brevo/Resend) or SMTP fallback.
        Returns {"ok": bool, "provider": str, "message_id": str, "message": str}.
        """
        if not recipient_email or "@" not in recipient_email:
            return {"ok": False, "provider": "none", "message_id": "", "message": "Invalid recipient email address."}

        cfg = self._config()
        provider = self._active_provider(cfg)
        if not provider:
            _, cfg_msg = self.is_configured()
            return {"ok": False, "provider": "none", "message_id": "", "message": cfg_msg}

        subject, text_body, html_body = self.render_template(template_type, context)
        patient_name = context.get("patient_name") or "DoseWeave Patient"

        if provider == "brevo":
            try:
                resp = requests.post(
                    self.BREVO_API_URL,
                    headers={
                        "api-key": cfg["brevo_key"],
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json={
                        "sender": {"name": cfg["brevo_sender_name"], "email": cfg["brevo_sender_email"]},
                        "to": [{"email": recipient_email, "name": patient_name}],
                        "subject": subject,
                        "htmlContent": html_body,
                        "textContent": text_body,
                    },
                    timeout=cfg["timeout"],
                )
                data = resp.json() if resp.content else {}
                if resp.ok:
                    msg_id = str(data.get("messageId") or "")
                    logger.info(f"Brevo accepted email ({template_type}) for {recipient_email} (messageId={msg_id})")
                    return {
                        "ok": True,
                        "provider": "brevo",
                        "message_id": msg_id,
                        "message": f"Accepted by Brevo API (messageId: {msg_id or 'queued'}). Inbox delivery depends on recipient mail server.",
                    }
                err_txt = data.get("message") or data.get("code") or f"HTTP {resp.status_code}"
                logger.warning(f"Brevo API rejected email for {recipient_email}: {err_txt}")
                return {"ok": False, "provider": "brevo", "message_id": "", "message": f"Brevo API error: {err_txt}"}
            except requests.RequestException as exc:
                logger.warning(f"Brevo API network error for {recipient_email}: {exc}")
                return {"ok": False, "provider": "brevo", "message_id": "", "message": f"Brevo network error: {exc}"}

        if provider == "resend":
            try:
                resp = requests.post(
                    self.RESEND_API_URL,
                    headers={
                        "Authorization": f"Bearer {cfg['resend_key']}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": cfg["resend_from"],
                        "to": [recipient_email],
                        "subject": subject,
                        "html": html_body,
                        "text": text_body,
                    },
                    timeout=cfg["timeout"],
                )
                data = resp.json() if resp.content else {}
                if resp.ok:
                    msg_id = str(data.get("id") or "")
                    logger.info(f"Resend accepted email ({template_type}) for {recipient_email} (id={msg_id})")
                    return {
                        "ok": True,
                        "provider": "resend",
                        "message_id": msg_id,
                        "message": f"Accepted by Resend API (id: {msg_id or 'queued'}). Inbox delivery depends on recipient mail server.",
                    }
                err_txt = data.get("message") or data.get("name") or f"HTTP {resp.status_code}"
                logger.warning(f"Resend API rejected email for {recipient_email}: {err_txt}")
                return {"ok": False, "provider": "resend", "message_id": "", "message": f"Resend API error: {err_txt}"}
            except requests.RequestException as exc:
                logger.warning(f"Resend API network error for {recipient_email}: {exc}")
                return {"ok": False, "provider": "resend", "message_id": "", "message": f"Resend network error: {exc}"}

        # SMTP Fallback
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = cfg["from_email"]
        msg["To"] = recipient_email
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        try:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=cfg["timeout"]) as server:
                server.ehlo()
                if cfg["use_tls"]:
                    server.starttls()
                    server.ehlo()
                server.login(cfg["username"], cfg["password"])
                server.sendmail(cfg["from_email"], [recipient_email], msg.as_string())
            logger.info(f"SMTP accepted email ({template_type}) for {recipient_email}")
            return {
                "ok": True,
                "provider": "smtp",
                "message_id": "",
                "message": "Accepted by SMTP provider (inbox delivery depends on recipient mail server).",
            }
        except Exception as exc:
            logger.warning(f"SMTP transmission failed for {recipient_email}: {exc}")
            return {"ok": False, "provider": "smtp", "message_id": "", "message": f"SMTP transmission failed: {exc}"}

    def send_email(
        self,
        recipient_email: str,
        template_type: str,
        context: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """Backward-compatible wrapper returning (ok, message)."""
        res = self.send_email_detailed(recipient_email, template_type, context)
        return bool(res["ok"]), str(res["message"])


email_service = EmailService()
