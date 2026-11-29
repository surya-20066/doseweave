"""
DOSEWEAVE
AI-Powered Medication Safety, Risk Prediction, Food Interaction and Emergency Support System
Main Application Router and Layout Controller
"""

import os
import streamlit as st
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

@st.cache_resource(show_spinner=False)
def ensure_core_services_ready():
    init_db()
    reminder_service.start_background_worker()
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
    # Session state initialization
    if "user" not in st.session_state:
        st.session_state.user = None

    if "current_page" not in st.session_state:
        st.session_state.current_page = "home"

    # Query param routing support (e.g., ?page=admin)
    query_params = st.query_params
    if "page" in query_params:
        qp = query_params["page"].lower()
        if qp == "admin" and st.session_state.current_page != "admin":
            st.session_state.current_page = "admin"

    current_page = st.session_state.get("current_page", "home")

    # Dedicated Protected Route for Enterprise Admin Management Console
    # Admin interface does not resemble the normal patient dashboard and operates on its own layout
    if current_page == "admin":
        _render_admin_dashboard()
        return

    # Strict authorization rules for Patient Portal:
    # Before login: only 'home' and 'login' allowed.
    # If visitor tries to access protected patient features, redirect to login.
    PROTECTED_PAGES = {"process", "dashboard", "patient_info", "risk_prediction", "ai_reminder", "ai_analysis", "nearby_hospitals", "profile", "notifications"}
    if current_page in PROTECTED_PAGES and not st.session_state.user:
        st.session_state.current_page = "login"
        st.info("🔒 Please log in to access the clinical process and patient safety records.")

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
