"""
DoseWeave AI - Supabase Authentication & Password Recovery Service
Handles regular-user Google OAuth (PKCE), email/password sign-in/sign-up,
password recovery/reset, and secure session logout via Supabase Auth REST API,
while preserving SQLite for all patient records and keeping Admin auth separate.
"""

import base64
import hashlib
import hmac
import os
import re
import secrets
import urllib.parse
from typing import Any, Dict, Optional, Tuple

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from database.database import (
    consume_latest_pkce_state_for_browser,
    consume_pkce_state,
    create_user,
    get_active_pkce_verifier_for_browser,
    get_db_connection,
    link_or_create_supabase_user,
    store_pkce_state,
    sync_local_password_after_recovery,
    user_has_supabase_id,
    verify_user,
)
import logging
logger = logging.getLogger("doseweave")


def validate_password_strength(password: str) -> Tuple[bool, str]:
    """Validates password strength for registration and password reset."""
    pw = password or ""
    if len(pw) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Za-z]", pw):
        return False, "Password must contain at least one letter."
    if not re.search(r"\d", pw):
        return False, "Password must contain at least one number."
    return True, "Strong password."


def _is_admin_email(email: str) -> bool:
    norm = (email or "").strip().lower()
    if not norm:
        return False
    if norm == "admin@doseweave.ai":
        return True
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT role FROM users WHERE LOWER(email) = LOWER(?)", (norm,))
        row = cur.fetchone()
        return bool(row and row["role"] == "admin")
    finally:
        conn.close()


class SupabaseAuthService:
    """Thin, dependency-free Supabase GoTrue client with PKCE & local fallback."""

    def _config(self) -> Tuple[str, str, str, bool]:
        url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
        key = (
            os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
            or os.getenv("SUPABASE_ANON_KEY", "").strip()
        )
        render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
        redirect = (
            os.getenv("SUPABASE_REDIRECT_URL", "").strip()
            or os.getenv("APP_BASE_URL", "").strip()
            or render_url
            or "http://localhost:8501"
        ).rstrip("/")
        # Never redirect to localhost when running in Render production
        if render_url and ("localhost" in redirect or "127.0.0.1" in redirect):
            redirect = render_url
        demo_fallback = os.getenv("AUTH_DEMO_FALLBACK_ENABLED", "true").strip().lower() in ("1", "true", "yes")
        return url, key, redirect, demo_fallback

    def is_configured(self) -> bool:
        url, key, _, _ = self._config()
        return bool(url and key)

    def _headers(self, access_token: str = "") -> Dict[str, str]:
        _, key, _, _ = self._config()
        hdrs = {
            "apikey": key,
            "Content-Type": "application/json",
        }
        if access_token:
            hdrs["Authorization"] = f"Bearer {access_token}"
        return hdrs

    # -------------------------------------------------------------------------
    # 1. GOOGLE OAUTH (PKCE)
    # -------------------------------------------------------------------------
    def _state_hmac_key(self) -> bytes:
        seed = (
            os.getenv("DOSEWEAVE_STATE_SECRET", "").strip()
            or os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
            or os.getenv("SUPABASE_ANON_KEY", "").strip()
            or os.getenv("DOSEWEAVE_INITIAL_ADMIN_PASSWORD", "").strip()
            or "doseweave-local-pkce-key-2026"
        )
        return hashlib.sha256(seed.encode("utf-8")).digest()

    def _sign_oauth_state(self, nonce: str, flow: str) -> str:
        sig = hmac.new(self._state_hmac_key(), f"{nonce}:{flow}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
        return f"{nonce}.{sig}"

    def _verify_signed_oauth_state(self, state: str, flow: str) -> bool:
        if "." not in state:
            return True  # Legacy/unit-test plain state verified via SQLite lookup
        parts = state.split(".", 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return False
        expected = hmac.new(self._state_hmac_key(), f"{parts[0]}:{flow}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
        return hmac.compare_digest(parts[1], expected)

    def build_google_oauth_url(
        self,
        allow_signup: bool = False,
        browser_token: str = "",
        fallback_browser_token: str = "",
    ) -> Tuple[bool, str]:
        """Generates a browser-bound, signed, PKCE-protected Google OAuth authorization URL via Supabase."""
        url, key, redirect_base, _ = self._config()
        if not url or not key:
            return False, "Supabase authentication is not configured. Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in your environment variables (or .env locally)."

        flow = "google_signup" if allow_signup else "google_login"
        nonce = secrets.token_urlsafe(24)
        state = self._sign_oauth_state(nonce, flow)

        effective_bid = browser_token or fallback_browser_token
        existing_verifier = get_active_pkce_verifier_for_browser(effective_bid) if effective_bid else None
        code_verifier = existing_verifier or secrets.token_urlsafe(48)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

        store_pkce_state(
            state=state,
            code_verifier=code_verifier,
            flow=flow,
            browser_token=browser_token,
            fallback_browser_token=fallback_browser_token,
        )
        # Use clean redirect_base when browser cookie binding is active so Supabase never rejects
        # ?oauth_state= query params and redirects cleanly back to localhost:8501 or doseweave.onrender.com.
        if effective_bid:
            redirect_to = redirect_base
        else:
            redirect_to = f"{redirect_base}/?oauth_state={urllib.parse.quote(state, safe='')}"
        params = urllib.parse.urlencode({
            "provider": "google",
            "redirect_to": redirect_to,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        })
        return True, f"{url}/auth/v1/authorize?{params}"

    def exchange_pkce_code(
        self,
        auth_code: str,
        oauth_state: str = "",
        browser_token: str = "",
    ) -> Dict[str, Any]:
        """Exchanges a Supabase PKCE auth code for session tokens and user info."""
        url, key, _, _ = self._config()
        if not url or not key:
            return {"ok": False, "error": "Supabase is not configured."}
        if not auth_code:
            return {"ok": False, "error": "Missing authorization code."}

        if oauth_state:
            consumed = consume_pkce_state(oauth_state, max_age_seconds=1800, browser_token=browser_token)
            if not consumed:
                return {"ok": False, "error": "Invalid or expired OAuth state. Please try signing in again."}
            code_verifier, flow = consumed
            if not self._verify_signed_oauth_state(oauth_state, flow):
                return {"ok": False, "error": "Invalid or tampered OAuth state. Please try signing in again."}
        elif browser_token:
            fb = consume_latest_pkce_state_for_browser(browser_token=browser_token, max_age_seconds=1800)
            if not fb:
                return {"ok": False, "error": "Invalid or expired OAuth state. Please try signing in again."}
            fb_state, code_verifier, flow = fb
            if not self._verify_signed_oauth_state(fb_state, flow):
                return {"ok": False, "error": "Invalid or tampered OAuth state. Please try signing in again."}
        else:
            return {"ok": False, "error": "Invalid or expired OAuth state. Please try signing in again."}

        try:
            resp = requests.post(
                f"{url}/auth/v1/token?grant_type=pkce",
                headers=self._headers(),
                json={"auth_code": auth_code, "code_verifier": code_verifier},
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if not resp.ok:
                msg = data.get("error_description") or data.get("msg") or data.get("error") or "OAuth token exchange failed."
                return {"ok": False, "error": msg}

            supa_user = data.get("user") or {}
            access_token = data.get("access_token", "")
            if not supa_user and access_token:
                supa_user = self.get_user_from_access_token(access_token) or {}

            return {
                "ok": True,
                "flow": flow,
                "access_token": access_token,
                "refresh_token": data.get("refresh_token", ""),
                "supabase_user": supa_user,
            }
        except requests.RequestException as exc:
            logger.warning(f"Supabase PKCE exchange network error: {exc}")
            return {"ok": False, "error": "Unable to reach Supabase authentication server. Please check connectivity."}

    def get_user_from_access_token(self, access_token: str) -> Optional[Dict[str, Any]]:
        url, key, _, _ = self._config()
        if not url or not key or not access_token:
            return None
        try:
            resp = requests.get(f"{url}/auth/v1/user", headers=self._headers(access_token), timeout=10)
            if resp.ok:
                return resp.json()
            return None
        except requests.RequestException:
            return None

    def complete_google_oauth_login(
        self,
        auth_code: str,
        oauth_state: str = "",
        client_ip: Optional[str] = None,
        browser_token: str = "",
    ) -> Dict[str, Any]:
        """Completes PKCE exchange and safely links/creates the regular SQLite patient user."""
        ex = self.exchange_pkce_code(auth_code, oauth_state=oauth_state, browser_token=browser_token)
        if not ex.get("ok"):
            return ex

        su = ex.get("supabase_user") or {}
        sub = su.get("id", "")
        email = su.get("email", "")
        meta = su.get("user_metadata") or {}
        full_name = meta.get("full_name") or meta.get("name") or ""
        email_verified = bool(su.get("email_confirmed_at") or meta.get("email_verified", True))

        allow_create = ex.get("flow") == "google_signup"
        local_user = link_or_create_supabase_user(
            supabase_user_id=sub,
            email=email,
            full_name=full_name,
            email_verified=email_verified,
            auth_provider="google",
            client_ip=client_ip,
            allow_create=allow_create,
        )
        if local_user.get("error"):
            self.sign_out(ex.get("access_token", ""))
            return {
                "ok": False,
                "error_code": local_user.get("error", ""),
                "error": local_user.get("message", "Account linking blocked."),
            }

        return {
            "ok": True,
            "user": local_user,
            "access_token": ex.get("access_token", ""),
            "refresh_token": ex.get("refresh_token", ""),
        }

    # -------------------------------------------------------------------------
    # 2. EMAIL/PASSWORD SIGN-IN & SIGN-UP (WITH LOCAL DEMO FALLBACK)
    # -------------------------------------------------------------------------
    def sign_in_regular_user(self, email: str, password: str, client_ip: Optional[str] = None) -> Dict[str, Any]:
        norm_email = (email or "").strip().lower()
        if not norm_email or not password:
            return {"ok": False, "error": "Please provide both email and password."}

        if _is_admin_email(norm_email):
            return {
                "ok": False,
                "error": "Administrator accounts must sign in through the dedicated Admin Portal (?page=admin).",
            }

        url, key, _, demo_fallback = self._config()
        if url and key:
            try:
                resp = requests.post(
                    f"{url}/auth/v1/token?grant_type=password",
                    headers=self._headers(),
                    json={"email": norm_email, "password": password},
                    timeout=12,
                )
                data = resp.json() if resp.content else {}
                if resp.ok and data.get("access_token"):
                    su = data.get("user") or {}
                    meta = su.get("user_metadata") or {}
                    local_user = link_or_create_supabase_user(
                        supabase_user_id=su.get("id", ""),
                        email=su.get("email") or norm_email,
                        full_name=meta.get("full_name") or meta.get("name") or "",
                        email_verified=bool(su.get("email_confirmed_at")),
                        auth_provider="email",
                        client_ip=client_ip,
                    )
                    if local_user.get("error"):
                        return {"ok": False, "error": local_user.get("message")}
                    return {
                        "ok": True,
                        "user": local_user,
                        "access_token": data.get("access_token", ""),
                        "refresh_token": data.get("refresh_token", ""),
                        "mode": "supabase",
                    }

                err_code = (data.get("error_code") or "").lower()
                err_msg = (data.get("error_description") or data.get("msg") or data.get("error") or "").lower()
                if err_code == "email_not_confirmed" or "email not confirmed" in err_msg:
                    return {
                        "ok": False,
                        "error_code": "EMAIL_NOT_CONFIRMED",
                        "error": "Your email address is not confirmed yet. Please check your Inbox and Spam folder for the confirmation link before logging in.",
                    }

                # Only fall back to local Argon2id verification for legacy pre-Supabase local-only accounts.
                # For accounts already linked to Supabase, Supabase Auth is authoritative (prevents stale old passwords).
                if not user_has_supabase_id(norm_email):
                    local_user = verify_user(norm_email, password, client_ip=client_ip)
                    if isinstance(local_user, dict) and local_user.get("error"):
                        return {"ok": False, "error": local_user.get("message")}
                    if local_user:
                        if local_user.get("role") == "admin":
                            return {"ok": False, "error": "Use the Admin Portal for administrator login."}
                        return {"ok": True, "user": local_user, "mode": "local_verified"}

                return {"ok": False, "error": "Invalid email or password. Please check credentials or create an account."}

            except requests.RequestException as exc:
                logger.warning(f"Supabase unreachable during login; demo_fallback={demo_fallback}: {exc}")
                if not demo_fallback:
                    return {"ok": False, "error": "Authentication service is temporarily unavailable."}

        # Local demonstration / offline fallback (never bypasses password check)
        if not demo_fallback:
            return {"ok": False, "error": "Supabase authentication is not configured and local fallback is disabled."}
        local_user = verify_user(norm_email, password, client_ip=client_ip)
        if isinstance(local_user, dict) and local_user.get("error"):
            return {"ok": False, "error": local_user.get("message")}
        if local_user:
            return {"ok": True, "user": local_user, "mode": "local_demo_fallback"}
        return {"ok": False, "error": "Invalid email or password. Please check credentials or create an account."}

    def sign_up_regular_user(self, full_name: str, email: str, password: str, client_ip: Optional[str] = None) -> Dict[str, Any]:
        clean_name = (full_name or "").strip()
        norm_email = (email or "").strip().lower()
        if not clean_name or not norm_email or not password:
            return {"ok": False, "error": "All fields are required."}
        if _is_admin_email(norm_email):
            return {"ok": False, "error": "Cannot register an administrator email here."}

        strong, pw_msg = validate_password_strength(password)
        if not strong:
            return {"ok": False, "error": pw_msg}

        url, key, redirect_base, demo_fallback = self._config()
        if url and key:
            try:
                resp = requests.post(
                    f"{url}/auth/v1/signup",
                    headers=self._headers(),
                    json={
                        "email": norm_email,
                        "password": password,
                        "data": {"full_name": clean_name},
                    },
                    params={"redirect_to": redirect_base},
                    timeout=15,
                )
                data = resp.json() if resp.content else {}
                if resp.ok:
                    su = data.get("user") or data
                    sub = su.get("id", "")
                    session_tok = data.get("access_token", "")
                    identities = su.get("identities")
                    if isinstance(identities, list) and len(identities) == 0 and not session_tok:
                        return {
                            "ok": False,
                            "error": "An account with this email already exists. Please log in with your password, use Forgot Password, or Continue with Google.",
                        }
                    if sub and session_tok:
                        local_user = link_or_create_supabase_user(
                            supabase_user_id=sub,
                            email=norm_email,
                            full_name=clean_name,
                            email_verified=bool(su.get("email_confirmed_at")),
                            auth_provider="email",
                            client_ip=client_ip,
                            record_login=True,
                        )
                        if local_user.get("error"):
                            return {"ok": False, "error": local_user.get("message")}
                        return {
                            "ok": True,
                            "user": local_user,
                            "access_token": session_tok,
                            "refresh_token": data.get("refresh_token", ""),
                            "confirmation_required": False,
                        }
                    # Email confirmation required in Supabase; create local SQLite profile linked by sub
                    if sub:
                        link_or_create_supabase_user(
                            supabase_user_id=sub,
                            email=norm_email,
                            full_name=clean_name,
                            email_verified=False,
                            auth_provider="email",
                            client_ip=client_ip,
                            record_login=False,
                        )
                    return {
                        "ok": True,
                        "confirmation_required": True,
                        "message": (
                            "Account registered. Supabase requires email confirmation before logging in—please check your Inbox and Spam folder. "
                            "(Note: Supabase's built-in email service is rate-limited to ~2 emails/hour and delivery is not guaranteed.)"
                        ),
                    }

                err_code = (data.get("error_code") or "").lower()
                err = data.get("msg") or data.get("error_description") or "Registration failed."
                if resp.status_code == 429 or "rate_limit" in err_code or "rate limit" in err.lower():
                    return {
                        "ok": False,
                        "error": "Supabase email rate limit reached (~2 emails/hour on the built-in email service). Please wait and try again later, or sign up with Google.",
                    }
                return {"ok": False, "error": err}
            except requests.RequestException as exc:
                logger.warning(f"Supabase unreachable during signup; demo_fallback={demo_fallback}: {exc}")
                if not demo_fallback:
                    return {"ok": False, "error": "Registration service is temporarily unavailable."}

        if not demo_fallback:
            return {"ok": False, "error": "Supabase authentication is not configured."}
        ok, msg, uid = create_user(clean_name, norm_email, password)
        if not ok:
            return {"ok": False, "error": msg}
        user = verify_user(norm_email, password, client_ip=client_ip)
        return {"ok": True, "user": user, "confirmation_required": False, "mode": "local_demo_fallback"}

    # -------------------------------------------------------------------------
    # 3. FORGOT PASSWORD & RECOVERY
    # -------------------------------------------------------------------------
    def request_password_reset(self, email: str) -> Tuple[bool, str]:
        norm_email = (email or "").strip().lower()
        if not norm_email or "@" not in norm_email:
            return False, "Please enter a valid registered email address."
        if _is_admin_email(norm_email):
            return False, "Administrator passwords cannot be reset through the patient portal."

        url, key, redirect_base, _ = self._config()
        if not url or not key:
            return False, "Password recovery requires Supabase authentication configuration in .env."

        # Check if account is local-only (not yet registered/linked in Supabase)
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT user_id, supabase_user_id FROM users WHERE LOWER(email) = LOWER(?)", (norm_email,))
            local_row = cur.fetchone()
            if local_row and not local_row["supabase_user_id"]:
                return (
                    False,
                    f"{norm_email} is a local-only account not yet registered in Supabase Auth, so Supabase cannot email a reset link for it yet. "
                    "Please register/link it via Create Account (or Continue with Google) to enable email password recovery.",
                )
        finally:
            conn.close()

        try:
            redirect_to = f"{redirect_base}/"
            resp = requests.post(
                f"{url}/auth/v1/recover",
                headers=self._headers(),
                params={"redirect_to": redirect_to},
                json={"email": norm_email},
                timeout=15,
            )
            if resp.ok:
                return True, (
                    f"Recovery request accepted by Supabase for {norm_email}. "
                    "Supabase's built-in email service is subject to a ~2 emails/hour project-wide limit and spam filtering, so delivery is not guaranteed. "
                    "Please check your Inbox and Spam folder."
                )
            data = resp.json() if resp.content else {}
            err_code = (data.get("error_code") or "").lower()
            err_msg = data.get("msg") or data.get("error_description") or "Could not submit password reset request."
            if resp.status_code == 429 or "rate_limit" in err_code or "rate limit" in err_msg.lower():
                return False, "Supabase built-in email rate limit exceeded (typically 2 emails/hour). Please wait before requesting another reset link."
            return False, err_msg
        except requests.RequestException as exc:
            logger.warning(f"Supabase password reset request failed: {exc}")
            return False, "Unable to reach Supabase to send reset email. Please check your internet connection."

    def validate_recovery_access_token(self, access_token: str) -> Dict[str, Any]:
        """Verifies a recovery access_token with Supabase /auth/v1/user before establishing a recovery session."""
        if not access_token:
            return {"ok": False, "error": "Missing recovery access token."}
        supa_user = self.get_user_from_access_token(access_token)
        if not supa_user or not supa_user.get("id"):
            return {"ok": False, "error": "This password reset link is invalid, expired, or has already been used."}
        if _is_admin_email(supa_user.get("email", "")):
            return {"ok": False, "error": "Administrator passwords cannot be reset through the patient portal."}
        return {"ok": True, "access_token": access_token, "supabase_user": supa_user}

    def verify_recovery_token_hash(self, token_hash: str) -> Dict[str, Any]:
        """Verifies a Supabase recovery token_hash and returns an access_token for password update."""
        url, key, _, _ = self._config()
        if not url or not key or not token_hash:
            return {"ok": False, "error": "Invalid or missing recovery token."}
        try:
            resp = requests.post(
                f"{url}/auth/v1/verify",
                headers=self._headers(),
                json={"token_hash": token_hash, "type": "recovery"},
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if not resp.ok or not data.get("access_token"):
                raw_msg = data.get("error_description") or data.get("msg") or data.get("error") or ""
                if resp.status_code == 403 or "one-time token" in raw_msg.lower() or "expired" in raw_msg.lower():
                    msg = "This password reset link is invalid, expired, or has already been used (one-time token consumed). Please request a new reset link."
                else:
                    msg = raw_msg or "This password reset link is invalid or has expired."
                return {"ok": False, "error": msg}
            return {
                "ok": True,
                "access_token": data["access_token"],
                "supabase_user": data.get("user") or {},
            }
        except requests.RequestException:
            return {"ok": False, "error": "Unable to verify recovery link due to a connectivity error."}

    def complete_password_reset(self, access_token: str, new_password: str, confirm_password: str) -> Tuple[bool, str]:
        """Updates the user's password in Supabase and syncs local Argon2id credentials."""
        if not access_token:
            return False, "Recovery session is missing or expired. Please request a new password reset link."
        if new_password != confirm_password:
            return False, "New password and confirm password do not match."
        strong, pw_msg = validate_password_strength(new_password)
        if not strong:
            return False, pw_msg

        url, key, _, _ = self._config()
        if not url or not key:
            return False, "Supabase authentication is not configured."

        try:
            resp = requests.put(
                f"{url}/auth/v1/user",
                headers=self._headers(access_token),
                json={"password": new_password},
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if not resp.ok:
                msg = data.get("msg") or data.get("error_description") or "Password reset link is invalid or expired."
                return False, msg

            su = data.get("user") or data
            email = su.get("email", "")
            sub = su.get("id", "")
            if email:
                sync_local_password_after_recovery(email=email, new_password=new_password, supabase_user_id=sub)
            return True, "Your password has been updated successfully. You can now log in with your new password."
        except requests.RequestException:
            return False, "Unable to reach Supabase to update your password. Please try again."

    def sign_out(self, access_token: str = "") -> None:
        url, key, _, _ = self._config()
        if url and key and access_token:
            try:
                requests.post(f"{url}/auth/v1/logout", headers=self._headers(access_token), timeout=5)
            except requests.RequestException:
                pass


supabase_auth_service = SupabaseAuthService()
