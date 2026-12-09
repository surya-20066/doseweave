"""
DoseWeave - Authentication Interface (Login, Sign-Up, Google OAuth & Password Recovery)
Uses Supabase Authentication for regular-user Google OAuth & password recovery,
with secure SQLite user linking and local offline/demo fallback.
Admin authentication remains strictly separate in the Admin Portal (?page=admin).
"""

import html as _html
import time as _time
import streamlit as st
from services.supabase_auth_service import supabase_auth_service, validate_password_strength


def _render_google_oauth_button(label: str = "Continue with Google", allow_signup: bool = False):
    try:
        cookie_bid = str(st.context.cookies.get("dw_oauth_bid") or "").strip()
    except Exception:
        cookie_bid = ""

    flow = "google_signup" if allow_signup else "google_login"
    fallback_bid = str(st.session_state.get("_dw_oauth_bid_pending") or "").strip()
    cache_key = f"_cached_oauth_{flow}"
    cached = st.session_state.get(cache_key)
    now_ts = _time.time()

    if (
        isinstance(cached, dict)
        and cached.get("ok")
        and (now_ts - float(cached.get("ts", 0))) < 1500.0
        and cached.get("bid", "") == cookie_bid
    ):
        ok, oauth_url_or_msg = True, cached["url"]
        eff_bid = cookie_bid or fallback_bid
        if eff_bid:
            from database.database import touch_active_pkce_flow_for_browser
            touch_active_pkce_flow_for_browser(eff_bid, flow)
    else:
        ok, oauth_url_or_msg = supabase_auth_service.build_google_oauth_url(
            allow_signup=allow_signup,
            browser_token=cookie_bid,
            fallback_browser_token=fallback_bid,
        )
        if ok:
            st.session_state[cache_key] = {"ok": True, "url": oauth_url_or_msg, "ts": now_ts, "bid": cookie_bid}
        else:
            st.session_state.pop(cache_key, None)
    if ok:
        safe_url = _html.escape(oauth_url_or_msg, quote=True)
        st.markdown(
            f"""
            <a href="{safe_url}" target="_self" style="
                display: flex; align-items: center; justify-content: center; gap: 10px;
                width: 100%; padding: 0.62rem 1rem; border-radius: 10px;
                background: #FFFFFF; border: 1px solid #CBD5E1; color: #0F172A;
                font-weight: 700; font-size: 0.92rem; text-decoration: none;
                box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05); margin-bottom: 0.75rem;
            ">
                <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
                    <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>
                    <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>
                    <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>
                    <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>
                </svg>
                <span>{_html.escape(label)}</span>
            </a>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.caption(f"Google Sign-In unavailable: {oauth_url_or_msg}")


def render_auth_page():
    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    auth_col1, auth_col2, auth_col3 = st.columns([1.2, 1.6, 1.2])

    with auth_col2:
        with st.container(border=True):
            # Portal Header
            st.markdown("""
                <div style="text-align: center; margin-bottom: 1.35rem;">
                    <div class="brand-logo-icon" style="background: linear-gradient(135deg, #2563EB 0%, #1D4ED8 100%); color: white; width: 48px; height: 48px; border-radius: 14px; display: inline-flex; align-items: center; justify-content: center; font-weight: 800; font-size: 1.6rem; margin-bottom: 0.85rem; box-shadow: 0 4px 14px rgba(37, 99, 235, 0.32);">
                        ✚
                    </div>
                    <h2 style="font-size: 1.95rem; font-weight: 800; color: #0F172A; margin: 0; letter-spacing: -0.03em;">DoseWeave Portal</h2>
                    <p style="color: #64748B; font-size: 0.88rem; margin-top: 0.35rem; margin-bottom: 0.75rem;">Secure Access to Medication Risk & Clinical Safety Intelligence</p>
                    <div style="display: inline-flex; align-items: center; gap: 6px; background: #EFF6FF; border: 1px solid #DBEAFE; color: #2563EB; font-size: 0.72rem; font-weight: 700; padding: 0.25rem 0.75rem; border-radius: 9999px;">
                        <span class="pulse-dot"></span> Clinical Decision Support
                    </div>
                </div>
            """, unsafe_allow_html=True)

            if st.session_state.get("auth_success_message"):
                st.success(st.session_state.pop("auth_success_message"))

            if st.session_state.get("auth_callback_error"):
                err_code = st.session_state.pop("auth_callback_error_code", "")
                st.error(st.session_state.pop("auth_callback_error"))
                if err_code == "ACCOUNT_NOT_FOUND":
                    if st.button("Go to Registration (Create Account) →", key="btn_err_goto_signup", type="primary", use_container_width=True):
                        st.session_state.auth_tab = "Sign Up"
                        st.rerun()

            active_tab = st.session_state.get("auth_tab", "Login")
            if active_tab not in ("Login", "Sign Up", "Forgot Password", "Reset Password"):
                active_tab = "Login"

            if active_tab in ("Login", "Sign Up"):
                col_t1, col_t2 = st.columns(2)
                with col_t1:
                    is_login = (active_tab == "Login")
                    if st.button("LOG IN", key="auth_tab_login", use_container_width=True, type="primary" if is_login else "secondary"):
                        st.session_state.auth_tab = "Login"
                        st.rerun()
                with col_t2:
                    is_signup = (active_tab == "Sign Up")
                    if st.button("CREATE ACCOUNT", key="auth_tab_signup", use_container_width=True, type="primary" if is_signup else "secondary"):
                        st.session_state.auth_tab = "Sign Up"
                        st.rerun()
                st.markdown("<div style='margin-top: 1rem;'></div>", unsafe_allow_html=True)

            # =========================================================================
            # VIEW 1: LOGIN
            # =========================================================================
            if active_tab == "Login":
                st.markdown("""
                    <div style="margin-bottom: 0.85rem;">
                        <div style="font-size: 1.12rem; font-weight: 800; color: #0F172A;">Log in to your account</div>
                        <div style="font-size: 0.84rem; color: #64748B;">Access your medication safety and patient workspace.</div>
                    </div>
                """, unsafe_allow_html=True)

                _render_google_oauth_button("Continue with Google", allow_signup=False)
                st.markdown(
                    "<div style='text-align:center;color:#94A3B8;font-size:0.78rem;margin:0.35rem 0 0.75rem 0;'>or sign in with email</div>",
                    unsafe_allow_html=True,
                )

                with st.form("login_form"):
                    email = st.text_input("Email address", placeholder="name@example.com")
                    password = st.text_input("Password", type="password", placeholder="Enter your password")
                    st.markdown("<div style='margin-top: 0.5rem;'></div>", unsafe_allow_html=True)
                    submit_login = st.form_submit_button("LOG IN", use_container_width=True, type="primary")

                if submit_login:
                    res = supabase_auth_service.sign_in_regular_user(email.strip(), password)
                    if res.get("ok"):
                        user = res["user"]
                        st.session_state.user = user
                        st.session_state.user_id = user["user_id"]
                        st.session_state.supabase_access_token = res.get("access_token", "")
                        st.session_state.supabase_refresh_token = res.get("refresh_token", "")
                        next_page = st.session_state.pop("_post_login_page", None) or "process"
                        st.session_state.current_page = next_page
                        if next_page == "process":
                            st.session_state.process_step = 1
                        st.success(f"Welcome back, {user['full_name']}!")
                        st.rerun()
                    else:
                        st.error(res.get("error", "Invalid email or password. Please check credentials or create an account."))

                c_fp1, c_fp2 = st.columns([1.2, 1])
                with c_fp1:
                    if st.button("Forgot Password?", key="btn_forgot_password", use_container_width=True):
                        st.session_state.auth_tab = "Forgot Password"
                        st.rerun()
                with c_fp2:
                    if st.button("Create Account →", key="switch_to_signup", use_container_width=True):
                        st.session_state.auth_tab = "Sign Up"
                        st.rerun()

            # =========================================================================
            # VIEW 2: SIGN UP
            # =========================================================================
            elif active_tab == "Sign Up":
                st.markdown("""
                    <div style="margin-bottom: 0.85rem;">
                        <div style="font-size: 1.12rem; font-weight: 800; color: #0F172A;">Create a new account</div>
                        <div style="font-size: 0.84rem; color: #64748B;">Set up a secure account for your clinical care team.</div>
                    </div>
                """, unsafe_allow_html=True)

                _render_google_oauth_button("Continue with Google", allow_signup=True)
                st.markdown(
                    "<div style='text-align:center;color:#94A3B8;font-size:0.78rem;margin:0.35rem 0 0.75rem 0;'>or register with email</div>",
                    unsafe_allow_html=True,
                )

                with st.form("signup_form"):
                    full_name = st.text_input("Full name", placeholder="e.g. Sarah Jenkins")
                    reg_email = st.text_input("Email address", placeholder="name@example.com")
                    reg_password = st.text_input("Password", type="password", placeholder="Min 8 chars, include letter & number")
                    confirm_password = st.text_input("Confirm password", type="password", placeholder="Repeat password")
                    st.markdown("<div style='margin-top: 0.5rem;'></div>", unsafe_allow_html=True)
                    submit_signup = st.form_submit_button("CREATE ACCOUNT", use_container_width=True, type="primary")

                if submit_signup:
                    if not full_name.strip() or not reg_email.strip() or not reg_password:
                        st.error("All fields are required.")
                    elif reg_password != confirm_password:
                        st.error("Passwords do not match.")
                    else:
                        strong, pw_msg = validate_password_strength(reg_password)
                        if not strong:
                            st.error(pw_msg)
                        else:
                            res = supabase_auth_service.sign_up_regular_user(full_name, reg_email, reg_password)
                            if res.get("ok"):
                                if res.get("confirmation_required"):
                                    st.success(res.get("message", "Please confirm your email address before logging in."))
                                    st.session_state.auth_tab = "Login"
                                else:
                                    user = res["user"]
                                    st.session_state.user = user
                                    st.session_state.user_id = user["user_id"]
                                    st.session_state.supabase_access_token = res.get("access_token", "")
                                    st.session_state.supabase_refresh_token = res.get("refresh_token", "")
                                    next_page = st.session_state.pop("_post_login_page", None) or "process"
                                    st.session_state.current_page = next_page
                                    if next_page == "process":
                                        st.session_state.process_step = 1
                                    st.success("Account created successfully!")
                                    st.rerun()
                            else:
                                st.error(res.get("error", "Registration failed."))

                st.markdown("<div style='margin-top: 1rem;'></div>", unsafe_allow_html=True)
                c_sw1, c_sw2 = st.columns([1.3, 1])
                with c_sw1:
                    st.markdown("<div style='font-size: 0.84rem; color: #64748B; padding-top: 0.5rem;'>Already have an account?</div>", unsafe_allow_html=True)
                with c_sw2:
                    if st.button("Log In →", key="switch_to_login", use_container_width=True):
                        st.session_state.auth_tab = "Login"
                        st.rerun()

            # =========================================================================
            # VIEW 3: FORGOT PASSWORD
            # =========================================================================
            elif active_tab == "Forgot Password":
                st.markdown("""
                    <div style="margin-bottom: 0.85rem;">
                        <div style="font-size: 1.12rem; font-weight: 800; color: #0F172A;">Reset your password</div>
                        <div style="font-size: 0.84rem; color: #64748B;">Enter your registered email address to receive a secure reset link.</div>
                    </div>
                """, unsafe_allow_html=True)

                with st.form("forgot_password_form"):
                    fp_email = st.text_input("Registered Email Address", placeholder="name@example.com")
                    send_reset = st.form_submit_button("SEND RESET LINK", use_container_width=True, type="primary")

                if send_reset:
                    ok_r, msg_r = supabase_auth_service.request_password_reset(fp_email)
                    if ok_r:
                        st.success(msg_r)
                    else:
                        st.error(msg_r)

                if st.button("← Back to Log In", key="fp_back_login", use_container_width=True):
                    st.session_state.auth_tab = "Login"
                    st.rerun()

            # =========================================================================
            # VIEW 4: RESET PASSWORD (FROM RECOVERY LINK)
            # =========================================================================
            else:
                st.markdown("""
                    <div style="margin-bottom: 0.85rem;">
                        <div style="font-size: 1.2rem; font-weight: 800; color: #0F172A;">Reset Your Password</div>
                        <div style="font-size: 0.84rem; color: #64748B;">Choose a strong password (at least 8 characters, including a letter and a number).</div>
                    </div>
                """, unsafe_allow_html=True)

                rec_tok = st.session_state.get("recovery_access_token", "")
                rec_email = st.session_state.get("recovery_email", "")
                if not rec_tok:
                    st.error("Your password reset link is missing, invalid, expired, or already used. Please request a fresh link.")
                    if st.button("Request New Reset Link", key="rp_req_new", use_container_width=True, type="primary"):
                        st.session_state.auth_tab = "Forgot Password"
                        st.rerun()
                else:
                    if rec_email:
                        st.caption(f"Verified recovery session for **{rec_email}**")
                    show_pw = st.checkbox("Show passwords", key="rp_show_passwords")
                    pw_type = "default" if show_pw else "password"
                    with st.form("reset_password_form"):
                        new_pw = st.text_input("New Password", type=pw_type, placeholder="Min 8 chars, include letter & number")
                        conf_pw = st.text_input("Confirm Password", type=pw_type, placeholder="Repeat new password")
                        upd_pw = st.form_submit_button("Reset Password", use_container_width=True, type="primary")

                    if upd_pw:
                        ok_u, msg_u = supabase_auth_service.complete_password_reset(rec_tok, new_pw, conf_pw)
                        if ok_u:
                            st.session_state.pop("recovery_access_token", None)
                            st.session_state.pop("recovery_email", None)
                            st.session_state.auth_success_message = msg_u
                            st.session_state.auth_tab = "Login"
                            st.rerun()
                        else:
                            st.error(msg_u)

                if st.button("← Back to Login", key="rp_back_login", use_container_width=True):
                    st.session_state.pop("recovery_access_token", None)
                    st.session_state.pop("recovery_email", None)
                    st.session_state.auth_tab = "Login"
                    st.rerun()

        # Bottom Trust & Security Badges
        st.markdown("""
            <div style="text-align: center; margin-top: 1.25rem; color: #94A3B8; font-size: 0.74rem; display: flex; align-items: center; justify-content: center; gap: 12px;">
                <span>🔒 256-Bit SSL Encrypted</span>
                <span>•</span>
                <span>🛡️ HIPAA-Conformant</span>
                <span>•</span>
                <span>⚕️ Decision Support Only</span>
            </div>
        """, unsafe_allow_html=True)
