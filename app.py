"""
DOSEWEAVE
AI-Powered Medication Safety, Risk Prediction, Food Interaction and Emergency Support System
Main Application Router and Layout Controller
"""

import os
import sys
import threading
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

# Load environment variables once
load_dotenv()

# Streamlit Page Configuration - collapsed sidebar & DoseWeave D logo
_PAGE_ICON_PATH = os.path.join(os.path.dirname(__file__), "assets", "logo.png")
st.set_page_config(
    page_title="DoseWeave — Medication Safety & Healthcare Support",
    page_icon=_PAGE_ICON_PATH if os.path.exists(_PAGE_ICON_PATH) else "✚",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# High-Performance Cached CSS Loading
@st.cache_data(show_spinner=False)
def load_cached_css() -> str:
    css_path = os.path.join(os.path.dirname(__file__), "styles", "main.css")
    if os.path.exists(css_path):
        with open(css_path, "r", encoding="utf-8") as f:
            return f.read()
    return ""

css_content = load_cached_css()
if css_content:
    # Font import inside <style> block + main CSS
    st.markdown(
        f"<style>@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=Inter:wght@400;500;600;700&display=swap');{css_content}</style>",
        unsafe_allow_html=True,
    )

# High-Performance Cached Database & Reminder Worker Initialization (runs once per process)
from database.database import init_db
from services.reminder_service import reminder_service

def _prewarm_heavy_runtime():
    """Silently warms clinical KB indices, ML model artifacts, and scheduling engine in the background."""
    try:
        from services.clinical_knowledge_service import clinical_knowledge_service
        clinical_knowledge_service.ensure_ready()
        clinical_knowledge_service.get_dataset_metadata()
    except Exception:
        pass
    try:
        from models.predict import risk_predictor
        risk_predictor._ensure_loaded()
    except Exception:
        pass
    try:
        from services.scheduling_engine import scheduling_engine  # noqa: F401
        from services.medicine_service import medicine_service  # noqa: F401
    except Exception:
        pass


@st.cache_resource(show_spinner=False)
def ensure_core_services_ready():
    init_db()
    reminder_service.start_background_worker()
    if "unittest" not in sys.modules and not os.environ.get("PYTEST_CURRENT_TEST"):
        t = threading.Thread(target=_prewarm_heavy_runtime, name="DoseWeavePrewarm", daemon=True)
        t.start()
    return True

ensure_core_services_ready()

# Import Navigation Component (Top Navigation Bar) — lightweight, always needed
from components.top_nav import render_top_nav

# --- LAZY PAGE IMPORTS ---
# Heavy pages (risk_prediction, ai_reminder, nearby_hospitals, dashboard,
# admin_dashboard) pull in scikit-learn, xgboost, pandas, PIL,
# google-generativeai etc.  Importing them all eagerly on every rerun
# adds 3-8 seconds of startup even when the user is on the landing page.
# Instead we import only the page the router actually needs.

from pages.landing_page import render_landing_page   # lightweight — always needed for home
from pages.auth import render_auth_page              # lightweight

def _lazy_import(module_path: str, attr: str):
    """Return a callable that lazily imports *attr* from *module_path* on first call."""
    def _wrapper(*args, **kwargs):
        import importlib
        mod = importlib.import_module(module_path)
        fn = getattr(mod, attr)
        return fn(*args, **kwargs)
    return _wrapper

# Build lazy wrappers for every heavy page
_render_process_flow    = _lazy_import("pages.process_flow",    "render_process_flow")
_render_user_profile    = _lazy_import("pages.user_profile",    "render_user_profile")
_render_patient_info    = _lazy_import("pages.patient_info",    "render_patient_info")
_render_risk_prediction = _lazy_import("pages.risk_prediction", "render_risk_prediction")
_render_ai_reminder     = _lazy_import("pages.ai_reminder",     "render_ai_reminder")
_render_nearby_hospitals= _lazy_import("pages.nearby_hospitals","render_nearby_hospitals")
_render_dashboard       = _lazy_import("pages.dashboard",       "render_dashboard")
_render_notifications   = _lazy_import("pages.notifications",   "render_notifications_page")
_render_admin_dashboard = _lazy_import("pages.admin_dashboard", "render_admin_dashboard")

def main():
    import secrets as _secrets

    # Session state initialization
    if "user" not in st.session_state:
        st.session_state.user = None

    if "current_page" not in st.session_state:
        st.session_state.current_page = "home"

    # Read browser-binding cookie for OAuth state protection
    try:
        _cookie_bid = str(st.context.cookies.get("dw_oauth_bid") or "").strip()
    except Exception:
        _cookie_bid = ""

    # Warn locally if opened on 127.0.0.1 while configured OAuth redirect uses localhost
    if not os.getenv("RENDER_EXTERNAL_URL", "").strip():
        try:
            _cur_url = str(getattr(st.context, "url", "") or "")
            if _cur_url.startswith("http://127.0.0.1:"):
                _redir_cfg = (os.getenv("SUPABASE_REDIRECT_URL") or os.getenv("APP_BASE_URL") or "http://localhost:8501").strip()
                if "localhost" in _redir_cfg:
                    st.warning(f"Local OAuth requires matching origin: please open {_redir_cfg} instead of 127.0.0.1 so browser session cookies match the callback URL.")
        except Exception:
            pass

    # Forward Supabase URL hash fragments (#access_token=...&type=recovery or #error=...)
    # to query params on public landing/auth routes and ensure OAuth binding cookie exists.
    # Skipped once cookie is present on authenticated workflow pages to eliminate per-click iframe overhead.
    _pending_bid = st.session_state.setdefault("_dw_oauth_bid_pending", _secrets.token_urlsafe(24))
    _cur_pg_for_js = st.session_state.get("current_page", "home")
    if not _cookie_bid or _cur_pg_for_js in ("home", "login", "signup"):
        _set_cookie_js = ""
        if not _cookie_bid:
            _safe_bid = _pending_bid.replace("'", "").replace('"', "").replace(";", "")
            _set_cookie_js = (
                f"try {{ (window.top || window).document.cookie = 'dw_oauth_bid={_safe_bid}; path=/; SameSite=Lax; max-age=86400'; }} catch (e) {{}}"
            )

        components.html(
            f"""
            <script>
            (function() {{
                {_set_cookie_js}
                try {{
                    var win = window.top || window.parent || window;
                    var h = win.location.hash || "";
                    if (h && (h.indexOf("access_token=") !== -1 || h.indexOf("error=") !== -1 || h.indexOf("type=recovery") !== -1 || h.indexOf("token_hash=") !== -1)) {{
                        var params = new URLSearchParams(h.substring(1));
                        var qs = new URLSearchParams(win.location.search);
                        params.forEach(function(v, k) {{ qs.set(k, v); }});
                        var target = win.location.pathname + "?" + qs.toString();
                        win.location.replace(target);
                    }}
                }} catch (e) {{}}
            }})();
            </script>
            """,
            height=0,
        )

    # Query param routing support (e.g., ?page=admin) and Supabase OAuth / Recovery callbacks
    query_params = st.query_params
    if "error_description" in query_params or "error" in query_params or "error_code" in query_params:
        err_code_qp = str(query_params.get("error_code") or "").lower()
        err_txt = str(query_params.get("error_description") or query_params.get("error") or "Authentication failed.")
        is_recovery_err = (
            err_code_qp in ("otp_expired", "access_denied")
            or "expired" in err_txt.lower()
            or "one-time token" in err_txt.lower()
            or query_params.get("type") == "recovery"
            or query_params.get("auth_flow") == "recovery"
        )
        if is_recovery_err:
            st.session_state.pop("recovery_access_token", None)
            st.session_state.auth_callback_error = "This password reset link is invalid, expired, or has already been used. Please request a fresh reset link."
            st.session_state.auth_tab = "Reset Password"
        else:
            st.session_state.auth_callback_error = err_txt
        st.session_state.current_page = "login"
        st.query_params.clear()
        st.rerun()
    elif "code" in query_params and "oauth_state" in query_params:
        cb_code = str(query_params["code"])
        cb_state = str(query_params["oauth_state"])
        if st.session_state.get("_completed_oauth_state") == cb_state and st.session_state.get("user"):
            st.query_params.clear()
            st.session_state.current_page = "process"
            st.rerun()

        from services.supabase_auth_service import supabase_auth_service
        res = supabase_auth_service.complete_google_oauth_login(
            auth_code=cb_code,
            oauth_state=cb_state,
            browser_token=_cookie_bid,
        )
        st.session_state.pop("_cached_oauth_google_login", None)
        st.session_state.pop("_cached_oauth_google_signup", None)
        st.query_params.clear()
        if res.get("ok"):
            u = res["user"]
            st.session_state._completed_oauth_state = cb_state
            st.session_state.user = u
            st.session_state.user_id = u["user_id"]
            st.session_state.supabase_access_token = res.get("access_token", "")
            st.session_state.supabase_refresh_token = res.get("refresh_token", "")
            next_page = st.session_state.pop("_post_login_page", None) or "process"
            st.session_state.current_page = next_page
            if next_page == "process":
                st.session_state.process_step = 1
        else:
            st.session_state.auth_callback_error = res.get("error", "Google authentication failed.")
            st.session_state.auth_callback_error_code = res.get("error_code", "")
            st.session_state.current_page = "login"
        st.rerun()
    elif "token_hash" in query_params and (query_params.get("type") == "recovery" or query_params.get("auth_flow") == "recovery"):
        from services.supabase_auth_service import supabase_auth_service
        v_res = supabase_auth_service.verify_recovery_token_hash(str(query_params["token_hash"]))
        st.query_params.clear()
        if v_res.get("ok"):
            st.session_state.recovery_access_token = v_res["access_token"]
            st.session_state.recovery_email = (v_res.get("supabase_user") or {}).get("email", "")
            st.session_state.auth_tab = "Reset Password"
        else:
            st.session_state.pop("recovery_access_token", None)
            st.session_state.auth_callback_error = v_res.get("error", "Invalid or expired password reset link.")
            st.session_state.auth_tab = "Reset Password"
        st.session_state.current_page = "login"
        st.rerun()
    elif "access_token" in query_params and query_params.get("type") == "recovery":
        from services.supabase_auth_service import supabase_auth_service
        v_res = supabase_auth_service.validate_recovery_access_token(str(query_params["access_token"]))
        st.query_params.clear()
        if v_res.get("ok"):
            st.session_state.recovery_access_token = v_res["access_token"]
            st.session_state.recovery_email = (v_res.get("supabase_user") or {}).get("email", "")
        else:
            st.session_state.pop("recovery_access_token", None)
            st.session_state.auth_callback_error = v_res.get("error", "Invalid or expired password reset link.")
        st.session_state.auth_tab = "Reset Password"
        st.session_state.current_page = "login"
        st.rerun()
    elif "code" in query_params and "oauth_state" not in query_params:
        cb_code = str(query_params["code"])
        if st.session_state.get("_completed_oauth_code") == cb_code and st.session_state.get("user"):
            st.query_params.clear()
            st.session_state.current_page = "process"
            st.rerun()

        from services.supabase_auth_service import supabase_auth_service
        res = supabase_auth_service.complete_google_oauth_login(
            auth_code=cb_code,
            oauth_state="",
            browser_token=_cookie_bid,
        )
        st.session_state.pop("_cached_oauth_google_login", None)
        st.session_state.pop("_cached_oauth_google_signup", None)
        st.query_params.clear()
        if res.get("ok"):
            u = res["user"]
            st.session_state._completed_oauth_code = cb_code
            st.session_state.user = u
            st.session_state.user_id = u["user_id"]
            st.session_state.supabase_access_token = res.get("access_token", "")
            st.session_state.supabase_refresh_token = res.get("refresh_token", "")
            next_page = st.session_state.pop("_post_login_page", None) or "process"
            st.session_state.current_page = next_page
            if next_page == "process":
                st.session_state.process_step = 1
        else:
            st.session_state.auth_callback_error = res.get("error", "Invalid or expired OAuth state. Please try signing in again.")
            st.session_state.auth_callback_error_code = res.get("error_code", "")
            st.session_state.auth_tab = "Login"
            st.session_state.current_page = "login"
        st.rerun()

    PROTECTED_PAGES = {"process", "dashboard", "patient_info", "risk_prediction", "ai_reminder", "ai_analysis", "nearby_hospitals", "profile", "notifications"}
    PUBLIC_PAGES = {"home", "login", "signup"}

    if "page" in query_params:
        qp = str(query_params["page"]).strip().lower()
        st.query_params.pop("page", None)
        if qp == "admin" and st.session_state.current_page != "admin":
            st.session_state.current_page = "admin"
        elif qp == "signup":
            st.session_state.auth_tab = "Sign Up"
            st.session_state.current_page = "login"
        elif qp in PUBLIC_PAGES or qp in PROTECTED_PAGES:
            if qp == "login":
                st.session_state.auth_tab = "Login"
            st.session_state.current_page = qp

    current_page = st.session_state.get("current_page", "home")

    # Dedicated Protected Route for Enterprise Admin Management Console
    # Admin interface does not resemble the normal patient dashboard and operates on its own layout
    if current_page == "admin":
        _render_admin_dashboard()
        return

    # Strict authorization rules for Patient Portal:
    # Before login: only 'home' and 'login' allowed.
    # If visitor tries to access protected patient features, redirect to login and preserve intended destination.
    if current_page in PROTECTED_PAGES:
        from database.database import validate_active_user_session
        sess_user = st.session_state.get("user")
        verified_sess = validate_active_user_session(sess_user.get("user_id") if isinstance(sess_user, dict) else None)
        if not verified_sess:
            st.session_state._post_login_page = current_page
            st.session_state.user = None
            st.session_state.pop("user_id", None)
            st.session_state.current_page = "login"
            current_page = "login"
            st.info("🔒 Please log in with a registered, active DoseWeave account to access protected features.")
        else:
            st.session_state.user = verified_sess

    # Render Professional Top Navigation Bar for patient portal
    render_top_nav()

    # Route mapping — uses lazy wrappers so heavy modules load only when visited
    PAGE_ROUTING = {
        "home": render_landing_page,
        "login": render_auth_page,
        "process": _render_process_flow,
        "dashboard": _render_dashboard,
        "profile": _render_user_profile,
        "patient_info": _render_patient_info,
        "risk_prediction": _render_risk_prediction,
        "ai_reminder": _render_ai_reminder,
        "ai_analysis": _render_ai_reminder,  # Seamless backward compatibility
        "nearby_hospitals": _render_nearby_hospitals,
        "notifications": _render_notifications,
    }

    renderer = PAGE_ROUTING.get(current_page, render_landing_page)

    # Deliver any pending global toast notifications right after navigation reruns
    from utils.ui_feedback import consume_feedback
    consume_feedback(scope_key="global", inline=False, toast=True)

    try:
        renderer()
    except Exception as e:
        import traceback
        traceback.print_exc()
        st.error(f"An unexpected error occurred while loading this view: {str(e)}")
        st.info("You can return to the Home page using the navigation bar.")

    # Floating circular chat assistant iframe button (only after user login)
    from components.chat_widget import render_floating_chat_widget
    render_floating_chat_widget(visible=bool(st.session_state.get("user")))

if __name__ == "__main__":
    main()
