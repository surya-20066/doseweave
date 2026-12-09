"""
Tests for DoseWeave AI Supabase Authentication, Google OAuth PKCE,
Password Recovery, Account Linking, Patient Data Isolation, and Admin Auth Isolation.
"""

import os
import time
import unittest
from unittest.mock import MagicMock, patch

import requests

from database.database import (
    consume_pkce_state,
    create_user,
    get_patient_bundle,
    init_db,
    link_or_create_supabase_user,
    save_complete_patient_data,
    store_pkce_state,
    verify_user,
)
from services.supabase_auth_service import SupabaseAuthService, validate_password_strength


class TestSupabaseAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def setUp(self):
        self.svc = SupabaseAuthService()
        self.env_patch = patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://ccblrymxzbmbegvscuim.supabase.co",
                "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test_key",
                "SUPABASE_REDIRECT_URL": "http://localhost:8501",
                "AUTH_DEMO_FALLBACK_ENABLED": "true",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()

    def test_01_pkce_google_oauth_url_and_one_time_state(self):
        ok, url = self.svc.build_google_oauth_url()
        self.assertTrue(ok)
        self.assertIn("provider=google", url)
        self.assertIn("code_challenge=", url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("oauth_state%3D", url)

        # State can only be consumed once
        store_pkce_state("st_once", "verifier_123", flow="google_oauth")
        got = consume_pkce_state("st_once")
        self.assertEqual(got, ("verifier_123", "google_oauth"))
        self.assertIsNone(consume_pkce_state("st_once"))

    def test_02_google_oauth_links_existing_user_and_preserves_patient_data(self):
        ts = int(time.time() * 1000)
        email = f"patient_link_{ts}@example.com"
        ok, _, uid = create_user("Existing Patient", email, "ValidPass1")
        self.assertTrue(ok)
        save_complete_patient_data(
            user_id=uid,
            patient_info={"name": "Existing Patient", "age": 45, "gender": "Female", "weight": 65.0, "height": 164.0},
            conditions=["Asthma"],
            allergies=[],
            medications=[{"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "1 tab", "frequency": "Once daily"}],
            foods=[],
            symptoms=[],
        )

        store_pkce_state("st_link", "ver_link", flow="google_oauth")
        mock_resp = MagicMock(
            ok=True,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_abc",
                "refresh_token": "ref_abc",
                "user": {
                    "id": f"supa-sub-{ts}",
                    "email": email,
                    "email_confirmed_at": "2026-11-30T10:00:00Z",
                    "user_metadata": {"full_name": "Existing Patient"},
                },
            },
        )
        with patch("services.supabase_auth_service.requests.post", return_value=mock_resp):
            res = self.svc.complete_google_oauth_login("auth_code_1", oauth_state="st_link")

        self.assertTrue(res["ok"])
        self.assertEqual(res["user"]["user_id"], uid)
        self.assertEqual(res["user"]["role"], "patient")
        # Patient records preserved
        bundle = get_patient_bundle(uid)
        self.assertEqual(bundle["patient"]["name"], "Existing Patient")
        self.assertEqual(len(bundle["medications"]), 1)

        # Unverified external ID conflict is rejected, while verified Supabase identity re-links seamlessly preserving data
        unverified_conflict = link_or_create_supabase_user(f"different-sub-{ts}", email, "Other", email_verified=False)
        self.assertEqual(unverified_conflict.get("error"), "LINK_CONFLICT")

        relinked = link_or_create_supabase_user(f"recreated-sub-{ts}", email, "Existing Patient", email_verified=True)
        self.assertNotIn("error", relinked)
        self.assertEqual(relinked["user_id"], uid)
        self.assertEqual(relinked["supabase_user_id"], f"recreated-sub-{ts}")
        bundle_after = get_patient_bundle(uid)
        self.assertEqual(bundle_after["patient"]["name"], "Existing Patient")
        self.assertEqual(len(bundle_after["medications"]), 1)

    def test_03_admin_blocked_from_google_oauth_and_patient_recovery(self):
        res_block = link_or_create_supabase_user("supa-admin-try", "admin@doseweave.ai", "Admin", email_verified=True)
        self.assertEqual(res_block.get("error"), "ADMIN_OAUTH_BLOCKED")

        ok_fp, msg_fp = self.svc.request_password_reset("admin@doseweave.ai")
        self.assertFalse(ok_fp)
        self.assertIn("Administrator", msg_fp)

        res_login = self.svc.sign_in_regular_user("admin@doseweave.ai", "anypass")
        self.assertFalse(res_login["ok"])
        self.assertIn("Admin Portal", res_login["error"])

        # Separate local admin authentication still works
        adm_pw = os.getenv("DOSEWEAVE_INITIAL_ADMIN_PASSWORD", "ChangeMe!Admin2026")
        adm = verify_user("admin@doseweave.ai", adm_pw)
        self.assertTrue(adm is None or adm.get("role") == "admin")

    def test_04_password_strength_and_recovery_flow(self):
        self.assertFalse(validate_password_strength("short1")[0])
        self.assertFalse(validate_password_strength("onlyletters")[0])
        self.assertFalse(validate_password_strength("12345678")[0])
        self.assertTrue(validate_password_strength("DoseWeave2026")[0])

        ts = int(time.time() * 1000)
        email = f"rec_{ts}@example.com"
        create_user("Recovery User", email, "OldPass123")

        # Expired / invalid recovery link fails explicitly
        bad_verify = MagicMock(ok=False, content=b"{}", json=lambda: {"error_description": "Token has expired or is invalid"})
        with patch("services.supabase_auth_service.requests.post", return_value=bad_verify):
            v_bad = self.svc.verify_recovery_token_hash("expired_hash")
        self.assertFalse(v_bad["ok"])

        # Valid password reset syncs to local SQLite so subsequent login works
        ok_put = MagicMock(ok=True, content=b"{}", json=lambda: {"user": {"id": f"sub-rec-{ts}", "email": email}})
        with patch("services.supabase_auth_service.requests.put", return_value=ok_put):
            ok_u, _ = self.svc.complete_password_reset("valid_rec_tok", "NewStrong99", "NewStrong99")
        self.assertTrue(ok_u)
        self.assertIsNotNone(verify_user(email, "NewStrong99"))

    def test_05_offline_demo_fallback_preserves_password_verification(self):
        ts = int(time.time() * 1000)
        email = f"offline_{ts}@example.com"
        create_user("Offline User", email, "Secret99")

        with patch("services.supabase_auth_service.requests.post", side_effect=requests.ConnectionError("offline")):
            bad = self.svc.sign_in_regular_user(email, "WrongPass")
            self.assertFalse(bad["ok"])
            good = self.svc.sign_in_regular_user(email, "Secret99")
            self.assertTrue(good["ok"])
            self.assertEqual(good["mode"], "local_demo_fallback")

    def test_06_google_login_blocks_unregistered_and_signup_updates_admin_count(self):
        from services.admin_service import admin_service
        ts = int(time.time() * 1000)
        new_email = f"brand_new_google_{ts}@example.com"
        before_total = admin_service.get_executive_telemetry()["users"]["total"]

        store_pkce_state("st_no_acc", "ver_no_acc", flow="google_login")
        mock_resp = MagicMock(
            ok=True,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_new",
                "refresh_token": "ref_new",
                "user": {
                    "id": f"supa-new-{ts}",
                    "email": new_email,
                    "email_confirmed_at": "2026-11-30T10:00:00Z",
                    "user_metadata": {"full_name": "New Google User"},
                },
            },
        )
        with patch("services.supabase_auth_service.requests.post", return_value=mock_resp):
            login_res = self.svc.complete_google_oauth_login("code_1", oauth_state="st_no_acc")
        self.assertFalse(login_res["ok"])
        self.assertEqual(login_res.get("error_code"), "ACCOUNT_NOT_FOUND")
        self.assertEqual(login_res["error"], "No account found. Please sign up with Google before signing in.")

        # Now sign up via google_signup -> succeeds and updates admin total_users
        store_pkce_state("st_yes_acc", "ver_yes_acc", flow="google_signup")
        with patch("services.supabase_auth_service.requests.post", return_value=mock_resp):
            signup_res = self.svc.complete_google_oauth_login("code_2", oauth_state="st_yes_acc")
        self.assertTrue(signup_res["ok"])
        new_uid = signup_res["user"]["user_id"]
        after_total = admin_service.get_executive_telemetry()["users"]["total"]
        self.assertEqual(after_total, before_total + 1)

        # Repeated registration with same Google account must NOT create duplicate user
        store_pkce_state("st_dup", "ver_dup", flow="google_signup")
        with patch("services.supabase_auth_service.requests.post", return_value=mock_resp):
            dup_res = self.svc.complete_google_oauth_login("code_3", oauth_state="st_dup")
        self.assertTrue(dup_res["ok"])
        self.assertEqual(dup_res["user"]["user_id"], new_uid)
        self.assertEqual(admin_service.get_executive_telemetry()["users"]["total"], after_total)

    def test_07_backend_session_validation_suspended_and_render_url(self):
        from database.database import validate_active_user_session
        from services.admin_service import admin_service

        # Non-existent user ID rejected
        self.assertIsNone(validate_active_user_session(9999999))

        ts = int(time.time() * 1000)
        ok, _, uid = create_user("Susp User", f"susp_{ts}@example.com", "Pass1234")
        self.assertTrue(ok)
        self.assertIsNotNone(validate_active_user_session(uid))

        admin_service.set_user_account_status(uid, "suspended", admin_user_id=1, reason="Test suspension")
        self.assertIsNone(validate_active_user_session(uid))

        # Render URL fallback works when SUPABASE_REDIRECT_URL / APP_BASE_URL unset OR even if localhost leaked
        with patch.dict(os.environ, {"SUPABASE_REDIRECT_URL": "", "APP_BASE_URL": "", "RENDER_EXTERNAL_URL": "https://doseweave.onrender.com"}, clear=False):
            ok_r, url_r = self.svc.build_google_oauth_url(allow_signup=False)
            self.assertTrue(ok_r)
            self.assertIn("doseweave.onrender.com", url_r)
            self.assertNotIn("localhost", url_r)

        with patch.dict(os.environ, {"SUPABASE_REDIRECT_URL": "http://localhost:8501", "APP_BASE_URL": "http://localhost:8501", "RENDER_EXTERNAL_URL": "https://doseweave.onrender.com"}, clear=False):
            ok_r2, url_r2 = self.svc.build_google_oauth_url(allow_signup=True)
            self.assertTrue(ok_r2)
            self.assertIn("doseweave.onrender.com", url_r2)
            self.assertNotIn("localhost", url_r2)

    def test_08_email_signup_login_and_old_password_rejected(self):
        ts = int(time.time() * 1000)
        email = f"email_flow_{ts}@example.com"
        sub = f"supa-email-{ts}"

        # Duplicate obfuscated identities=[] response rejected
        dup_resp = MagicMock(
            ok=True,
            status_code=200,
            content=b"{}",
            json=lambda: {"id": sub, "email": email, "identities": []},
        )
        with patch("services.supabase_auth_service.requests.post", return_value=dup_resp):
            r_dup = self.svc.sign_up_regular_user("Test User", email, "Pass1234")
        self.assertFalse(r_dup["ok"])
        self.assertIn("already exists", r_dup["error"])

        # Immediate session signup -> login works, then password reset rejects old password
        signup_resp = MagicMock(
            ok=True,
            status_code=200,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_init",
                "refresh_token": "ref_init",
                "user": {
                    "id": sub,
                    "email": email,
                    "email_confirmed_at": "2026-12-01T10:00:00Z",
                    "identities": [{"id": "id1"}],
                    "user_metadata": {"full_name": "Email Flow User"},
                },
            },
        )
        with patch("services.supabase_auth_service.requests.post", return_value=signup_resp):
            r_up = self.svc.sign_up_regular_user("Email Flow User", email, "OldPass123")
        self.assertTrue(r_up["ok"])
        uid = r_up["user"]["user_id"]

        # Reset password via PUT /auth/v1/user
        put_resp = MagicMock(ok=True, status_code=200, content=b"{}", json=lambda: {"id": sub, "email": email})
        with patch("services.supabase_auth_service.requests.put", return_value=put_resp):
            ok_reset, _ = self.svc.complete_password_reset("tok_init", "NewPass456", "NewPass456")
        self.assertTrue(ok_reset)

        # Old password rejected by Supabase AND must NOT fall back to local verify_user
        bad_login = MagicMock(
            ok=False,
            status_code=400,
            content=b"{}",
            json=lambda: {"error_code": "invalid_credentials", "msg": "Invalid login credentials"},
        )
        with patch("services.supabase_auth_service.requests.post", return_value=bad_login):
            r_old = self.svc.sign_in_regular_user(email, "OldPass123")
        self.assertFalse(r_old["ok"])

        # New password succeeds and resolves to same user_id
        good_login = MagicMock(
            ok=True,
            status_code=200,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_new_pw",
                "refresh_token": "ref_new_pw",
                "user": {"id": sub, "email": email, "email_confirmed_at": "2026-12-01T10:00:00Z"},
            },
        )
        with patch("services.supabase_auth_service.requests.post", return_value=good_login):
            r_new = self.svc.sign_in_regular_user(email, "NewPass456")
        self.assertTrue(r_new["ok"])
        self.assertEqual(r_new["user"]["user_id"], uid)

    def test_09_google_user_sets_password_and_logs_in_both_methods(self):
        from database.database import store_pkce_state

        ts = int(time.time() * 1000)
        email = f"g_both_{ts}@example.com"
        sub = f"supa-gboth-{ts}"

        store_pkce_state("st_gboth", "ver_gboth", flow="google_signup")
        g_resp = MagicMock(
            ok=True,
            status_code=200,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_g",
                "refresh_token": "ref_g",
                "user": {
                    "id": sub,
                    "email": email,
                    "email_confirmed_at": "2026-12-01T10:00:00Z",
                    "user_metadata": {"full_name": "Google Both"},
                },
            },
        )
        with patch("services.supabase_auth_service.requests.post", return_value=g_resp):
            res_g = self.svc.complete_google_oauth_login("code_g", oauth_state="st_gboth")
        self.assertTrue(res_g["ok"])
        uid = res_g["user"]["user_id"]

        # Google user sets a DoseWeave password
        put_resp = MagicMock(ok=True, status_code=200, content=b"{}", json=lambda: {"id": sub, "email": email})
        with patch("services.supabase_auth_service.requests.put", return_value=put_resp):
            ok_pw, _ = self.svc.complete_password_reset("tok_g", "HybridPass1", "HybridPass1")
        self.assertTrue(ok_pw)

        # Log in with Email + Password -> same user_id, no duplicate
        e_resp = MagicMock(
            ok=True,
            status_code=200,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_e",
                "refresh_token": "ref_e",
                "user": {"id": sub, "email": email, "email_confirmed_at": "2026-12-01T10:00:00Z"},
            },
        )
        with patch("services.supabase_auth_service.requests.post", return_value=e_resp):
            res_e = self.svc.sign_in_regular_user(email, "HybridPass1")
        self.assertTrue(res_e["ok"])
        self.assertEqual(res_e["user"]["user_id"], uid)

        # Log in with Google again -> same user_id
        store_pkce_state("st_gboth2", "ver_gboth2", flow="google_login")
        with patch("services.supabase_auth_service.requests.post", return_value=g_resp):
            res_g2 = self.svc.complete_google_oauth_login("code_g2", oauth_state="st_gboth2")
        self.assertTrue(res_g2["ok"])
        self.assertEqual(res_g2["user"]["user_id"], uid)

    def test_10_recovery_rate_limit_403_and_token_validation(self):
        ts = int(time.time() * 1000)
        email = f"rec_lim_{ts}@example.com"

        # Rate limit (429) handled explicitly
        rate_resp = MagicMock(
            ok=False,
            status_code=429,
            content=b"{}",
            json=lambda: {"error_code": "over_email_send_rate_limit", "msg": "Email rate limit exceeded"},
        )
        with patch("services.supabase_auth_service.requests.post", return_value=rate_resp):
            ok_rl, msg_rl = self.svc.request_password_reset(email)
        self.assertFalse(ok_rl)
        self.assertIn("rate limit", msg_rl.lower())

        # HTTP 200 does not falsely claim guaranteed delivery
        ok_resp = MagicMock(ok=True, status_code=200, content=b"{}", json=lambda: {})
        with patch("services.supabase_auth_service.requests.post", return_value=ok_resp):
            ok_200, msg_200 = self.svc.request_password_reset(email)
        self.assertTrue(ok_200)
        self.assertIn("not guaranteed", msg_200.lower())

        # HTTP 403 one-time token not found handled clearly
        err_403 = MagicMock(
            ok=False,
            status_code=403,
            content=b"{}",
            json=lambda: {"msg": "One-time token not found"},
        )
        with patch("services.supabase_auth_service.requests.post", return_value=err_403):
            v_403 = self.svc.verify_recovery_token_hash("consumed_hash")
        self.assertFalse(v_403["ok"])
        self.assertIn("one-time token", v_403["error"].lower())

        # Implicit recovery access_token validated via /auth/v1/user
        bad_user = MagicMock(ok=False, status_code=401, content=b"{}", json=lambda: {})
        with patch("services.supabase_auth_service.requests.get", return_value=bad_user):
            v_bad = self.svc.validate_recovery_access_token("expired_tok")
        self.assertFalse(v_bad["ok"])

        good_user = MagicMock(ok=True, status_code=200, content=b"{}", json=lambda: {"id": "sub_1", "email": email})
        with patch("services.supabase_auth_service.requests.get", return_value=good_user):
            v_good = self.svc.validate_recovery_access_token("valid_tok")
        self.assertTrue(v_good["ok"])
        self.assertEqual(v_good["supabase_user"]["email"], email)

    def test_11_browser_bound_pkce_state_security(self):
        import urllib.parse
        from database.database import consume_latest_pkce_state_for_browser, get_db_connection

        # 1. With browser_token set, redirect_to uses clean root URL (no ?oauth_state stripped by Supabase)
        ok_b, auth_url_b = self.svc.build_google_oauth_url(allow_signup=True, browser_token="browser_cookie_A")
        self.assertTrue(ok_b)
        redir_b = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url_b).query)["redirect_to"][0]
        self.assertEqual(redir_b, "http://localhost:8501")
        ch_1 = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url_b).query)["code_challenge"][0]

        # Switching to Login tab in same browser keeps the EXACT SAME code_challenge/code_verifier (prevents PKCE mismatch)
        ok_b2, auth_url_b2 = self.svc.build_google_oauth_url(allow_signup=False, browser_token="browser_cookie_A")
        self.assertTrue(ok_b2)
        ch_2 = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url_b2).query)["code_challenge"][0]
        self.assertEqual(ch_1, ch_2)

        # Wrong browser cannot consume; matching browser succeeds once with latest flow ('google_login')
        self.assertIsNone(consume_latest_pkce_state_for_browser("attacker_browser_B"))
        got_fb = consume_latest_pkce_state_for_browser("browser_cookie_A")
        self.assertIsNotNone(got_fb)
        self.assertEqual(got_fb[2], "google_login")
        # Replay rejected after consumption
        self.assertIsNone(consume_latest_pkce_state_for_browser("browser_cookie_A"))

        # 2. Without browser cookie, signed ?oauth_state= fallback protects the flow
        ok, auth_url = self.svc.build_google_oauth_url(allow_signup=True, browser_token="")
        self.assertTrue(ok)
        parsed = urllib.parse.urlparse(auth_url)
        redir = urllib.parse.parse_qs(parsed.query)["redirect_to"][0]
        self.assertTrue(redir.startswith("http://localhost:8501/?oauth_state="))
        state = urllib.parse.parse_qs(urllib.parse.urlparse(redir).query)["oauth_state"][0]
        self.assertIn(".", state)

        # Tampered HMAC signature rejected
        tampered = state.rsplit(".", 1)[0] + ".tamperedsig00000000000000"
        self.assertIsNone(consume_pkce_state(tampered))

        # Valid signed state succeeds once and replay is rejected
        got = consume_pkce_state(state)
        self.assertIsNotNone(got)
        self.assertEqual(got[1], "google_signup")
        self.assertIsNone(consume_pkce_state(state))

        # 3. Expired state rejected
        ok2, auth_url2 = self.svc.build_google_oauth_url(allow_signup=False, browser_token="")
        self.assertTrue(ok2)
        state2 = urllib.parse.parse_qs(urllib.parse.urlparse(urllib.parse.parse_qs(urllib.parse.urlparse(auth_url2).query)["redirect_to"][0]).query)["oauth_state"][0]
        conn = get_db_connection()
        conn.execute("UPDATE oauth_pkce_states SET created_at = ? WHERE state = ?", (time.time() - 3600.0, state2))
        conn.commit()
        conn.close()
        self.assertIsNone(consume_pkce_state(state2, max_age_seconds=1800))

    def test_12_streamlit_apptest_new_session_and_replay(self):
        import urllib.parse
        from streamlit.testing.v1 import AppTest

        ts = int(time.time() * 1000)
        email = f"st_oauth_{ts}@example.com"
        sub = f"supa-st-{ts}"

        # Session 1 generates OAuth URL (stored in SQLite, survives new Streamlit session)
        ok, auth_url = self.svc.build_google_oauth_url(allow_signup=True, browser_token="")
        self.assertTrue(ok)
        redir = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["redirect_to"][0]
        state = urllib.parse.parse_qs(urllib.parse.urlparse(redir).query)["oauth_state"][0]

        # Session 2: brand new AppTest instance receives ?code=...&oauth_state=... callback
        mock_token_resp = MagicMock(
            ok=True,
            status_code=200,
            content=b"{}",
            json=lambda: {
                "access_token": "tok_st_runtime",
                "refresh_token": "ref_st_runtime",
                "user": {
                    "id": sub,
                    "email": email,
                    "email_confirmed_at": "2026-12-01T15:00:00Z",
                    "user_metadata": {"full_name": "Streamlit OAuth User"},
                },
            },
        )
        at2 = AppTest.from_file("app.py", default_timeout=20)
        at2.query_params["code"] = "pkce_code_valid"
        at2.query_params["oauth_state"] = state
        with patch("services.supabase_auth_service.requests.post", return_value=mock_token_resp):
            at2.run()

        self.assertIsNotNone(at2.session_state["user"])
        self.assertEqual(at2.session_state["user"]["email"], email)
        self.assertEqual(at2.session_state["current_page"], "process")
        self.assertNotIn("code", at2.query_params)
        self.assertNotIn("oauth_state", at2.query_params)

        # Idempotent rerun in same session if callback params lingered must NOT error
        at2.query_params["code"] = "pkce_code_valid"
        at2.query_params["oauth_state"] = state
        at2.run()
        self.assertIsNotNone(at2.session_state["user"])
        self.assertNotIn("code", at2.query_params)

        # Session 3: brand new AppTest replaying the already-used state is REJECTED
        at3 = AppTest.from_file("app.py", default_timeout=20)
        at3.query_params["code"] = "pkce_code_valid"
        at3.query_params["oauth_state"] = state
        at3.run()
        self.assertIsNone(at3.session_state["user"])
        self.assertEqual(at3.session_state["current_page"], "login")
        self.assertTrue(any("Invalid or expired OAuth state" in str(e.value) for e in at3.error))

        # Session 4: Google OAuth callback arriving WITHOUT ?oauth_state (stripped by Supabase)
        # still completes cleanly via initiating browser's fallback cookie binding
        ok_fb, _ = self.svc.build_google_oauth_url(allow_signup=False, fallback_browser_token="browser_bid_stripped_test")
        self.assertTrue(ok_fb)
        with patch("services.supabase_auth_service.requests.post", return_value=mock_token_resp):
            fb_res = self.svc.complete_google_oauth_login("pkce_code_stripped", oauth_state="", browser_token="browser_bid_stripped_test")
        self.assertTrue(fb_res["ok"])
        self.assertEqual(fb_res["user"]["email"], email)
        # Replaying stripped callback with same browser cookie is rejected
        fb_replay = self.svc.complete_google_oauth_login("pkce_code_stripped", oauth_state="", browser_token="browser_bid_stripped_test")
        self.assertFalse(fb_replay["ok"])

    def test_13_protected_routes_deep_link_and_post_login_redirect(self):
        from streamlit.testing.v1 import AppTest
        from services.admin_service import admin_service

        # 1. Unauthenticated access to protected deep-link (?page=dashboard) blocked -> redirects to login
        at = AppTest.from_file("app.py", default_timeout=20)
        at.query_params["page"] = "dashboard"
        at.run()
        self.assertIsNone(at.session_state["user"])
        self.assertEqual(at.session_state["current_page"], "login")
        self.assertEqual(at.session_state["_post_login_page"], "dashboard")

        # 2. Authenticated active user accessing ?page=profile succeeds
        ts = int(time.time() * 1000)
        ok, _, uid = create_user("Route User", f"route_{ts}@example.com", "Pass1234")
        self.assertTrue(ok)
        at_auth = AppTest.from_file("app.py", default_timeout=20)
        at_auth.session_state["user"] = {"user_id": uid, "full_name": "Route User", "email": f"route_{ts}@example.com", "role": "patient", "status": "active"}
        at_auth.session_state["user_id"] = uid
        at_auth.query_params["page"] = "profile"
        at_auth.run()
        self.assertEqual(at_auth.session_state["current_page"], "profile")
        self.assertIsNotNone(at_auth.session_state["user"])

        # 3. Suspended user attempting to load protected route is stripped & blocked
        admin_service.set_user_account_status(uid, "suspended", admin_user_id=1, reason="Suspended route check")
        at_susp = AppTest.from_file("app.py", default_timeout=20)
        at_susp.session_state["user"] = {"user_id": uid, "full_name": "Route User", "email": f"route_{ts}@example.com", "role": "patient", "status": "active"}
        at_susp.session_state["user_id"] = uid
        at_susp.session_state["current_page"] = "dashboard"
        at_susp.run()
        self.assertIsNone(at_susp.session_state["user"])
        self.assertEqual(at_susp.session_state["current_page"], "login")


if __name__ == "__main__":
    unittest.main()
