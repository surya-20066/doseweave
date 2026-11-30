"""
DoseWeave AI - SMTP Email Delivery & Responsive Template Service
Provides genuine SMTP email transmission with TLS, timeouts, privacy-preserving
templates, and honest provider-acceptance status tracking.
Never reports success when SMTP credentials are missing or transmission fails.
"""

import os
import smtplib
import html as html_lib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, Any, Tuple
from utils.logging_config import logger


class EmailService:
    def _config(self) -> Dict[str, Any]:
        host = os.getenv("SMTP_HOST", "").strip()
        port_raw = os.getenv("SMTP_PORT", "587").strip()
        username = (os.getenv("SMTP_USERNAME") or os.getenv("SMTP_USER") or "").strip()
        password = os.getenv("SMTP_PASSWORD", "").strip()
        from_email = (os.getenv("SMTP_FROM_EMAIL") or os.getenv("SMTP_FROM") or username or "noreply@doseweave.ai").strip()
        use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() in ("1", "true", "yes")
        timeout = int(os.getenv("SMTP_TIMEOUT_SECONDS", "15") or 15)
        base_url = (
            os.getenv("APP_BASE_URL", "").strip()
            or os.getenv("RENDER_EXTERNAL_URL", "").strip()
            or "http://localhost:8501"
        ).rstrip("/")
        return {
            "host": host,
            "port": int(port_raw) if port_raw.isdigit() else 587,
            "username": username,
            "password": password,
            "from_email": from_email,
            "use_tls": use_tls,
            "timeout": timeout,
            "base_url": base_url,
        }

    def is_configured(self) -> Tuple[bool, str]:
        cfg = self._config()
        if not cfg["host"]:
            return False, "SMTP_HOST is not configured in environment."
        if not cfg["username"] or not cfg["password"]:
            return False, "SMTP_USERNAME/SMTP_PASSWORD credentials are not configured in environment."
        return True, f"SMTP configured ({cfg['host']}:{cfg['port']})"

    def render_template(self, template_type: str, context: Dict[str, Any]) -> Tuple[str, str, str]:
        """
        Builds (subject, text_body, html_body) for DoseWeave notification templates.
        Uses privacy-preserving wording by default unless privacy_mode == 'detailed'.
        """
        cfg = self._config()
        base_url = cfg["base_url"]
        privacy_mode = context.get("privacy_mode", "private")
        patient_name = context.get("patient_name") or "DoseWeave Patient"
        med_name = context.get("medicine_name") or "your scheduled medication"
        dose_amount = context.get("dose_amount") or ""
        sched_time = context.get("scheduled_time") or ""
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
                "This test email confirms that DoseWeave AI can submit emails through your configured SMTP provider. "
                "Your medication reminders will follow your selected privacy and channel settings."
            )
            cta_label = "Manage Notification Settings"
            action_url = f"{base_url}/?page=profile"
        elif template_type in ("medication_reminder", "upcoming_reminder"):
            is_up = (template_type == "upcoming_reminder")
            subject = "DoseWeave AI — Upcoming Medication Reminder" if is_up else "DoseWeave AI — Scheduled Medication Reminder"
            headline = "Upcoming Medication Reminder" if is_up else "Scheduled Medication Reminder"
            if privacy_mode == "detailed" and med_name:
                body_text = (
                    f"Reminder for {med_name} ({dose_amount}) scheduled at {sched_time}.\n"
                    + (f"Instructions: {instructions}\n" if instructions else "")
                    + "Sign in to DoseWeave to mark this dose as Taken, Missed, or Snooze."
                )
            else:
                body_text = (
                    "Your scheduled medication reminder is available. "
                    "Sign in to DoseWeave to view the details and record your dose."
                )
            cta_label = "View Medication Schedule"
        elif template_type == "adherence_followup":
            subject = "DoseWeave AI — Medication Follow-Up Reminder"
            headline = "Dose Follow-Up Needed"
            body_text = (
                "You have an unrecorded medication dose in your active schedule. "
                "Sign in to DoseWeave to record whether the dose was taken or review missed-dose guidance."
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

        text_body = f"Hello {patient_name},\n\n{body_text}\n\nOpen DoseWeave: {action_url}\n\n— DoseWeave AI Clinical Safety Platform\n"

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
              Clinical safety reminder from DoseWeave AI. Do not share verification codes.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
        return subject, text_body, html_body

    def send_email(
        self,
        recipient_email: str,
        template_type: str,
        context: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """
        Transmits an email via configured SMTP.
        Returns (True, 'email_accepted: ...') only on genuine SMTP submission,
        and (False, reason) whenever configuration is missing or transmission fails.
        """
        if not recipient_email or "@" not in recipient_email:
            return False, "Invalid recipient email address."

        configured, cfg_msg = self.is_configured()
        if not configured:
            return False, cfg_msg

        cfg = self._config()
        subject, text_body, html_body = self.render_template(template_type, context)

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
            return True, "Accepted by SMTP provider (inbox delivery depends on recipient mail server)."
        except Exception as exc:
            logger.warning(f"SMTP transmission failed for {recipient_email}: {exc}")
            return False, f"SMTP transmission failed: {exc}"


email_service = EmailService()
