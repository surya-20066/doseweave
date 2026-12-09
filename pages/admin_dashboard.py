"""
DoseWeave AI — Admin Dashboard
Simple, clean, professional admin dashboard for managing DoseWeave AI.
"""

import streamlit as st
import pandas as pd
import plotly.express as px
import datetime
import time
import html as html_lib
from typing import Dict, Any, List

from database.database import (
    get_db_connection, get_audit_logs, log_audit_event,
    get_table_data_paginated, get_table_schema_info, change_user_password, DB_PATH
)
from services.admin_service import admin_service, ADMIN_ROLES
from models.predict import risk_predictor
from services.reminder_service import reminder_service


def render_admin_login_portal():
    """Simple admin login form."""
    st.markdown("""
        <style>
        .admin-login-card {
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 16px;
            padding: 2.5rem 3rem;
            max-width: 460px;
            margin: 3rem auto;
            box-shadow: 0 10px 30px -8px rgba(15, 23, 42, 0.08);
        }
        </style>
    """, unsafe_allow_html=True)

    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        st.markdown("""
            <div style="text-align: center; margin-bottom: 1.5rem;">
                <h2 style="font-size: 1.6rem; font-weight: 800; color: #0F172A; margin: 0 0 0.3rem 0;">DoseWeave AI — Admin</h2>
                <p style="color: #64748B; font-size: 0.85rem; margin: 0;">Sign in with your administrator account</p>
            </div>
        """, unsafe_allow_html=True)

        with st.form("admin_login_form"):
            admin_pass = st.text_input("Password", type="password", key="admin_login_pass")

            col_sub1, col_sub2 = st.columns([1.2, 1])
            with col_sub1:
                submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)
            with col_sub2:
                return_home = st.form_submit_button("← Back to Home", use_container_width=True)

        if return_home:
            st.session_state.current_page = "home"
            st.rerun()

        if submitted:
            if not admin_pass:
                st.error("Please enter the admin password.")
                return

            from database.database import verify_user
            user = verify_user("admin@doseweave.ai", admin_pass.strip(), client_ip="127.0.0.1")

            if not user:
                st.error("Invalid admin password.")
                return

            if isinstance(user, dict) and user.get("error") == "ACCOUNT_SUSPENDED":
                st.error("Account suspended. Contact an administrator.")
                return

            role = user.get("role", "")
            if role not in ADMIN_ROLES:
                st.error("Access denied. This account does not have admin privileges.")
                log_audit_event(
                    user_id=user["user_id"],
                    action="UNAUTHORIZED_ADMIN_ATTEMPT",
                    entity_type="admin_portal",
                    entity_id=None,
                    details=f"Non-admin account attempted admin access: {user['email']}",
                    severity="WARNING"
                )
                return

            # Successful admin login
            st.session_state.user = user
            st.session_state.admin_authenticated = True
            st.session_state.admin_nav = "overview"
            log_audit_event(
                user_id=user["user_id"],
                action="ADMIN_SESSION_STARTED",
                entity_type="admin_console",
                entity_id=None,
                details=f"Admin session started for {user['email']}",
                severity="INFO"
            )
            st.rerun()


def render_admin_dashboard():
    """Main Entry Point for DoseWeave AI Admin Dashboard."""
    user = st.session_state.get("user")

    # Server-side access control
    if not user or user.get("role") not in ADMIN_ROLES:
        render_admin_login_portal()
        return

    admin_name = user.get("full_name", "Administrator")
    admin_email = user.get("email", "")

    # Admin CSS
    st.markdown("""
        <style>
        .admin-header-bar {
            background: #0F172A;
            border-radius: 12px;
            padding: 0.9rem 1.5rem;
            margin-bottom: 1.25rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .admin-card {
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 1.1rem 1.3rem;
            box-shadow: 0 1px 4px rgba(15, 23, 42, 0.04);
            margin-bottom: 1rem;
        }
        .admin-metric-val {
            font-size: 1.75rem;
            font-weight: 800;
            color: #0F172A;
            line-height: 1.15;
            margin-top: 0.2rem;
        }
        .admin-metric-label {
            font-size: 0.72rem;
            font-weight: 700;
            color: #64748B;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }
        .admin-metric-sub {
            font-size: 0.76rem;
            color: #94A3B8;
            margin-top: 0.15rem;
        }
        </style>
    """, unsafe_allow_html=True)

    # Header Bar + Visible Top Action Navbar (Logout)
    h_col1, h_col3 = st.columns([4.4, 0.9])
    with h_col1:
        st.markdown(f"""
            <div class="admin-header-bar" style="margin-bottom: 0.5rem;">
                <div>
                    <div style="color: #F8FAFC; font-size: 1.15rem; font-weight: 800; letter-spacing: -0.02em;">
                        DoseWeave AI — Admin Dashboard
                    </div>
                </div>
                <div style="text-align: right;">
                    <div style="color: #F8FAFC; font-weight: 600; font-size: 0.84rem;">{html_lib.escape(admin_name)}</div>
                    <div style="color: #94A3B8; font-size: 0.72rem;">{html_lib.escape(admin_email)}</div>
                </div>
            </div>
        """, unsafe_allow_html=True)
    with h_col3:
        if st.button("🔒 Logout", key="admin_top_logout", use_container_width=True, type="primary"):
            log_audit_event(
                user_id=user["user_id"],
                action="ADMIN_SESSION_ENDED",
                entity_type="admin_console",
                entity_id=None,
                details=f"Admin logout for {admin_email}"
            )
            st.session_state.clear()
            st.session_state.current_page = "home"
            st.rerun()

    # Sidebar Navigation
    NAV_ITEMS = [
        ("📊 Overview", "overview"),
        ("👥 Users", "users"),
        ("📋 Patient Records", "patient_records"),
        ("⚡ Risk Analysis", "risk_analysis"),
        ("💊 Medication Schedules", "schedules"),
        ("🔔 Notifications", "notifications"),
        ("🗄️ Database", "database"),
        ("📝 Activity Logs", "activity_logs"),
    ]

    if "admin_nav" not in st.session_state:
        st.session_state.admin_nav = "overview"

    with st.sidebar:
        st.markdown("### Admin Navigation")
        for label, key in NAV_ITEMS:
            btn_type = "primary" if st.session_state.admin_nav == key else "secondary"
            if st.button(label, key=f"admin_nav_{key}", use_container_width=True, type=btn_type):
                st.session_state.admin_nav = key
                st.rerun()

        st.markdown("---")
        if st.button("🔒 Logout", use_container_width=True, type="secondary"):
            log_audit_event(
                user_id=user["user_id"],
                action="ADMIN_SESSION_ENDED",
                entity_type="admin_console",
                entity_id=None,
                details=f"Admin logout for {admin_email}"
            )
            st.session_state.clear()
            st.session_state.current_page = "home"
            st.rerun()

    # Route to section
    nav = st.session_state.admin_nav
    if nav == "overview":
        _render_overview(user)
    elif nav == "users":
        _render_users(user)
    elif nav == "patient_records":
        _render_patient_records(user)
    elif nav == "risk_analysis":
        _render_risk_analysis(user)
    elif nav == "schedules":
        _render_schedules(user)
    elif nav == "notifications":
        _render_notifications(user)
    elif nav == "database":
        _render_database(user)
    elif nav == "activity_logs":
        _render_activity_logs(user)


def _render_patient_profile_card(dossier: Dict[str, Any]):
    """Renders a complete patient profile view from a dossier dictionary."""
    p = dossier["patient"]
    ua = dossier["user_account"]

    st.markdown(f"""
        <div class="admin-card" style="border-left: 5px solid #2563EB;">
            <h4 style="margin:0; color:#0F172A;">{html_lib.escape(str(p.get('name', 'N/A')))}</h4>
            <div style="color:#64748B; font-size:0.84rem; margin-top:4px;">
                Patient ID: #{p.get('id', 'N/A')} | Age: {p.get('age', 'N/A')} | Gender: {html_lib.escape(str(p.get('gender', 'N/A')))} | Blood Group: {html_lib.escape(str(p.get('blood_group', 'N/A')))} | Weight: {p.get('weight', 'N/A')} kg | Height: {p.get('height', 'N/A')} cm
            </div>
            <div style="color:#64748B; font-size:0.82rem; margin-top:4px;">
                Kidney: {html_lib.escape(str(p.get('kidney_condition', 'Unknown')))} | Liver: {html_lib.escape(str(p.get('liver_condition', 'Unknown')))} | Pregnancy: {html_lib.escape(str(p.get('pregnancy_status', 'Not applicable')))} | Alcohol: {html_lib.escape(str(p.get('alcohol_use', 'Unknown')))} | Smoking: {html_lib.escape(str(p.get('smoking_status', 'Unknown')))}
            </div>
            <div style="color:#64748B; font-size:0.82rem; margin-top:4px;">
                Account Holder: {html_lib.escape(str(ua.get('full_name', 'N/A')))} | Email: {html_lib.escape(str(ua.get('email', 'N/A')))} | Status: {html_lib.escape(str(ua.get('status', 'active')).upper())}
            </div>
        </div>
    """, unsafe_allow_html=True)

    tab_med, tab_risk, tab_dca, tab_sched = st.tabs(["💊 Medications & Allergies", "⚡ Assessment History", "📋 Detailed Clinical Analysis", "📅 Schedules & Adherence"])

    with tab_med:
        mc1, mc2 = st.columns(2)
        with mc1:
            st.markdown("**Medical Conditions**")
            if dossier["conditions"]:
                st.dataframe(pd.DataFrame(dossier["conditions"])[["condition_name"]], use_container_width=True, hide_index=True)
            else:
                st.info("No conditions recorded.")
        with mc2:
            st.markdown("**Allergies**")
            if dossier["allergies"]:
                st.dataframe(pd.DataFrame(dossier["allergies"])[["allergen_name", "allergen_type", "severity"]], use_container_width=True, hide_index=True)
            else:
                st.info("No allergies recorded.")

        st.markdown("**Medications**")
        if dossier["medications"]:
            df_meds = pd.DataFrame(dossier["medications"])
            med_cols = [c for c in ["medicine_name", "strength", "actual_dosage", "frequency", "route", "food_timing", "is_active"] if c in df_meds.columns]
            st.dataframe(df_meds[med_cols], use_container_width=True, hide_index=True)
        else:
            st.info("No medications.")

    with tab_risk:
        if dossier["assessments"]:
            df_a = pd.DataFrame(dossier["assessments"])
            show = [c for c in ["id", "created_at", "status", "overall_concern", "risk_level", "completeness_pct", "model_version", "emergency_flag"] if c in df_a.columns]
            st.dataframe(df_a[show], use_container_width=True, hide_index=True)
        else:
            st.info("No risk assessments.")

    with tab_dca:
        import json as _json
        latest_ass = dossier["assessments"][0] if dossier["assessments"] else None
        dca_raw = latest_ass.get("clinical_analysis_json") if latest_ass else None
        if dca_raw:
            dca = _json.loads(dca_raw) if isinstance(dca_raw, str) else dca_raw
            st.write(f"**Assessment Timestamp:** {latest_ass.get('created_at')} | **Status:** {latest_ass.get('status', 'current')}")
            st.write(f"**Overall Concern:** {dca.get('B_overall_clinical_assessment', {}).get('overall_concern', 'N/A')}")
            dd_items = dca.get("D_drug_drug_interactions", [])
            if dd_items:
                st.markdown("**Drug-Drug Interactions:**")
                st.dataframe(pd.DataFrame(dd_items), use_container_width=True, hide_index=True)
            unres = dca.get("O_unresolved_information", [])
            if unres:
                st.markdown("**Unresolved Information:**")
                for u_item in unres:
                    st.markdown(f"- {u_item}")
        else:
            st.info("No Detailed Clinical Analysis stored for this patient yet.")

    with tab_sched:
        if dossier["doses"]:
            df_d = pd.DataFrame(dossier["doses"])
            show_d = [c for c in ["id", "medicine_name", "scheduled_time", "dose_amount", "meal_relation", "status"] if c in df_d.columns]
            st.dataframe(df_d[show_d], use_container_width=True, hide_index=True)
        else:
            st.info("No scheduled doses.")

        if dossier["adherence"]:
            st.markdown("**Adherence History**")
            st.dataframe(pd.DataFrame(dossier["adherence"]), use_container_width=True, hide_index=True)


# =============================================================================
# SECTION: OVERVIEW
# =============================================================================
def _render_overview(user):
    st.markdown("### 📊 Overview")
    telemetry = admin_service.get_executive_telemetry()
    u = telemetry["users"]
    c = telemetry["clinical"]
    sys = telemetry["system"]

    # Row 1: Only 3 options — REGISTERED USERS (live users count), CHANGE PASSWORD, SYSTEM STATUS
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown(f"""
            <div class="admin-card" style="border-top: 3px solid #2563EB; min-height: 118px; display: flex; flex-direction: column; justify-content: space-between;">
                <div class="admin-metric-label">REGISTERED USERS</div>
                <div class="admin-metric-val">{u['total']}</div>
                <div class="admin-metric-sub">Active: {u['active']} | New (7d): {u['new_7d']}</div>
            </div>
        """, unsafe_allow_html=True)

    with c2:
        st.markdown("""
            <div class="admin-card" style="border-top: 3px solid #8B5CF6; min-height: 118px; display: flex; flex-direction: column; justify-content: space-between;">
                <div class="admin-metric-label">CHANGE PASSWORD</div>
                <div class="admin-metric-val" style="font-size: 1.25rem; color: #0F172A;">Account Security</div>
                <div class="admin-metric-sub">Update admin password</div>
            </div>
        """, unsafe_allow_html=True)

    with c3:
        ai_color = "#10B981" if sys['ai_status'] == "ONLINE" else "#EF4444"
        st.markdown(f"""
            <div class="admin-card" style="border-top: 3px solid {ai_color}; min-height: 118px; display: flex; flex-direction: column; justify-content: space-between;">
                <div class="admin-metric-label">SYSTEM STATUS</div>
                <div class="admin-metric-val" style="font-size: 1.3rem; color: {ai_color};">{sys['ai_status']}</div>
                <div class="admin-metric-sub">Worker: {sys['reminder_worker_status']} | DB: {sys['db_size_kb']} KB</div>
            </div>
        """, unsafe_allow_html=True)

    # Change Password Quick Panel
    with st.expander("🔑 Change Password", expanded=False):
        with st.form("overview_admin_pw_form"):
            cur_pw = st.text_input("Current Password", type="password")
            new_pw = st.text_input("New Password", type="password")
            conf_pw = st.text_input("Confirm New Password", type="password")
            if st.form_submit_button("Update Admin Password", type="primary"):
                if new_pw != conf_pw:
                    st.error("New passwords do not match.")
                else:
                    ok, msg = change_user_password(user["user_id"], cur_pw, new_pw)
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)

    st.markdown("---")

    # Patient Records Table with Universal Search + Click-to-View Profile
    st.markdown("##### Patient Records")
    search_q = st.text_input(
        "🔍 Search Patients",
        placeholder="Search by Patient ID, name, email, age, gender, blood group, or status...",
        key="overview_patient_search"
    )

    patients, total = admin_service.get_patients_directory(
        search=search_q if search_q else None,
        limit=500,
        offset=0
    )
    st.caption(f"Showing {len(patients)} of {total} patient records. Click any row to view the patient's profile.")

    if patients:
        _render_patient_rows_with_delete(patients, user, prefix="ov_pr")
    else:
        st.info("No patient records match your search.")


def _render_patient_rows_with_delete(patients: List[Dict[str, Any]], user: Dict[str, Any], prefix: str):
    """Renders patient rows with click-to-view profile and per-row Delete + Confirmation."""
    h_cols = st.columns([0.6, 1.45, 0.75, 1.7, 0.65, 0.95, 0.85, 1.05])
    headers = ["ID", "Patient", "Age/Sex", "Email", "Meds", "Risk", "Profile", "Action"]
    for col, lbl in zip(h_cols, headers):
        col.markdown(f"**{lbl}**")
    st.markdown("<hr style='margin:0.25rem 0 0.5rem 0;border:none;border-top:1px solid #CBD5E1;'>", unsafe_allow_html=True)

    confirm_key = f"{prefix}_confirm_delete_pid"
    view_key = f"{prefix}_view_pid"

    for p in patients:
        pid = int(p["patient_id"])
        pname = str(p.get("patient_name") or "N/A")
        age_sex = f"{p.get('age', 'N/A')}y / {str(p.get('gender', '') or '')[:1]}"
        email = str(p.get("email") or "N/A")
        meds_c = int(p.get("active_meds_count") or 0)
        risk_lvl = str(p.get("latest_risk_level") or "N/A")

        r_cols = st.columns([0.6, 1.45, 0.75, 1.7, 0.65, 0.95, 0.85, 1.05])
        r_cols[0].write(f"#{pid}")
        r_cols[1].write(pname)
        r_cols[2].write(age_sex)
        r_cols[3].write(email)
        r_cols[4].write(f"{meds_c}")
        r_cols[5].write(risk_lvl)
        if r_cols[6].button("View", key=f"{prefix}_view_{pid}", use_container_width=True):
            st.session_state[view_key] = pid
        if r_cols[7].button("🗑️ Delete", key=f"{prefix}_del_{pid}", help=f"Delete patient #{pid}", use_container_width=True):
            st.session_state[confirm_key] = pid

        if st.session_state.get(confirm_key) == pid:
            c_msg, c_yes, c_no = st.columns([3, 1.1, 0.9])
            c_msg.warning(f"Confirm permanent deletion of patient profile **#{pid} — {pname}**?")
            if c_yes.button("Confirm Delete", key=f"{prefix}_conf_yes_{pid}", type="primary", use_container_width=True):
                ok, msg = admin_service.delete_patient_profile(pid, admin_user_id=user["user_id"])
                st.session_state.pop(confirm_key, None)
                if st.session_state.get(view_key) == pid:
                    st.session_state.pop(view_key, None)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
            if c_no.button("Cancel", key=f"{prefix}_conf_no_{pid}", use_container_width=True):
                st.session_state.pop(confirm_key, None)
                st.rerun()

        st.markdown("<hr style='margin:0.2rem 0;border:none;border-top:1px solid #F1F5F9;'>", unsafe_allow_html=True)

    sel_view = st.session_state.get(view_key)
    if sel_view is not None and any(int(p["patient_id"]) == sel_view for p in patients):
        dossier = admin_service.get_patient_dossier(sel_view, admin_user_id=user["user_id"])
        if dossier:
            st.markdown("#### Selected Patient Profile")
            _render_patient_profile_card(dossier)


# =============================================================================
# SECTION: USERS
# =============================================================================
def _render_users(user):
    st.markdown("### 👥 Users")

    # Search & Filter
    fc1, fc2, fc3 = st.columns([2, 1.2, 1])
    with fc1:
        search_kw = st.text_input("🔍 Search by name, email, or ID", placeholder="Search...", key="u_search")
    with fc2:
        status_flt = st.selectbox("Status", options=["ALL", "Active", "Suspended"], key="u_status")
    with fc3:
        page_size = st.selectbox("Page Size", options=[15, 30, 50], index=0, key="u_page_size")

    if "user_page_offset" not in st.session_state:
        st.session_state.user_page_offset = 0

    # Fetch all users (not just patients)
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        base = """
            SELECT user_id, full_name, email,
                   CASE WHEN LOWER(COALESCE(auth_provider, 'local')) = 'google' THEN 'Google' ELSE 'Email' END AS auth_method,
                   role, status, is_verified, last_login, created_at
            FROM users WHERE 1=1
        """
        params = []
        if status_flt != "ALL":
            base += " AND status = ?"
            params.append(status_flt.lower())
        if search_kw:
            term = f"%{search_kw.strip()}%"
            base += " AND (full_name LIKE ? OR email LIKE ? OR CAST(user_id AS TEXT) LIKE ?)"
            params.extend([term, term, term])

        count_q = f"SELECT COUNT(*) FROM ({base})"
        cur.execute(count_q, tuple(params))
        total = cur.fetchone()[0]

        base += " ORDER BY user_id ASC LIMIT ? OFFSET ?"
        params.extend([page_size, st.session_state.user_page_offset])
        cur.execute(base, tuple(params))
        users_list = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    st.markdown(f"**{total} users found** (Showing {len(users_list)})")

    if users_list:
        df = pd.DataFrame(users_list)
        st.dataframe(df, use_container_width=True, hide_index=True)

        # Pagination
        pg1, pg2, pg3 = st.columns([1, 2, 1])
        with pg1:
            if st.session_state.user_page_offset > 0:
                if st.button("← Previous"):
                    st.session_state.user_page_offset = max(0, st.session_state.user_page_offset - page_size)
                    st.rerun()
        with pg3:
            if st.session_state.user_page_offset + page_size < total:
                if st.button("Next →"):
                    st.session_state.user_page_offset += page_size
                    st.rerun()

        # Account Actions
        st.markdown("---")
        st.markdown("#### Account Actions")
        sel_uid = st.selectbox(
            "Select User:",
            options=[u["user_id"] for u in users_list],
            format_func=lambda uid: f"#{uid} — {next(u['email'] for u in users_list if u['user_id'] == uid)} ({next(u['status'] for u in users_list if u['user_id'] == uid).upper()})"
        )

        target_user = next(u for u in users_list if u["user_id"] == sel_uid)
        ac1, ac2 = st.columns(2)

        with ac1:
            with st.expander("🛡️ Change Account Status"):
                cur_status = target_user.get("status", "active")
                new_st = "suspended" if cur_status == "active" else "active"
                st.info(f"Current status: **{cur_status.upper()}**")
                reason = st.text_input("Reason:", key=f"status_reason_{sel_uid}")
                if st.button(f"Set to {new_st.upper()}", type="primary"):
                    if not reason:
                        st.error("Reason is required.")
                    else:
                        ok, msg = admin_service.set_user_account_status(sel_uid, new_st, user["user_id"], reason)
                        if ok:
                            from utils.ui_feedback import flash_feedback
                            flash_feedback(msg, icon="🛡️", scope_key="global")
                            st.rerun()
                        else:
                            st.error(msg)

        with ac2:
            with st.expander("🔑 Reset Password"):
                st.caption("Generates a secure random temporary password.")
                reset_reason = st.text_input("Reason:", key=f"pwd_reason_{sel_uid}")
                if st.button("Generate & Reset Password", type="primary"):
                    if not reset_reason:
                        st.error("Reason is required.")
                    else:
                        ok, msg = admin_service.admin_reset_password(sel_uid, user["user_id"], reset_reason)
                        if ok:
                            st.success(msg)
                        else:
                            st.error(msg)
    else:
        st.info("No users match the filter.")


# =============================================================================
# SECTION: PATIENT RECORDS
# =============================================================================
def _render_patient_records(user):
    st.markdown("### 📋 Patient Records")

    fc1, fc2 = st.columns([2, 1])
    with fc1:
        search = st.text_input("🔍 Search patients", placeholder="Name, email, blood group...", key="pr_search")
    with fc2:
        status_flt = st.selectbox("Account Status", ["ALL", "Active", "Suspended"], key="pr_status")

    if "pr_offset" not in st.session_state:
        st.session_state.pr_offset = 0

    patients, total = admin_service.get_patients_directory(
        search=search if search else None,
        status_filter=status_flt,
        limit=20,
        offset=st.session_state.pr_offset
    )

    st.markdown(f"**{total} patients** (Showing {len(patients)})")

    if patients:
        _render_patient_rows_with_delete(patients, user, prefix="tab_pr")

        # Pagination
        pg1, _, pg3 = st.columns([1, 2, 1])
        with pg1:
            if st.session_state.pr_offset > 0 and st.button("← Previous", key="pr_prev"):
                st.session_state.pr_offset = max(0, st.session_state.pr_offset - 20)
                st.rerun()
        with pg3:
            if st.session_state.pr_offset + 20 < total and st.button("Next →", key="pr_next"):
                st.session_state.pr_offset += 20
                st.rerun()
    else:
        st.info("No patients found.")


# =============================================================================
# SECTION: RISK ANALYSIS
# =============================================================================
def _render_risk_analysis(user):
    st.markdown("### ⚡ Risk Analysis")

    if "ra_offset" not in st.session_state:
        st.session_state.ra_offset = 0

    assessments, total = admin_service.get_all_risk_assessments(limit=30, offset=st.session_state.ra_offset)
    st.markdown(f"**{total} risk assessments** (Showing {len(assessments)})")

    if assessments:
        df = pd.DataFrame(assessments)
        st.dataframe(df, use_container_width=True, hide_index=True)

        # Distribution chart
        risk_dist = admin_service.get_risk_distribution()
        if risk_dist:
            st.markdown("##### Risk Level Distribution")
            df_r = pd.DataFrame(risk_dist)
            fig = px.bar(df_r, x="risk_level", y="count", color="risk_level",
                         color_discrete_map={"Low Risk": "#10B981", "Moderate Risk": "#F59E0B", "High Risk": "#EF4444"})
            fig.update_layout(margin=dict(t=10, b=10, l=10, r=10), height=280, showlegend=False)
            st.plotly_chart(fig, use_container_width=True)

        pg1, _, pg3 = st.columns([1, 2, 1])
        with pg1:
            if st.session_state.ra_offset > 0 and st.button("← Previous", key="ra_prev"):
                st.session_state.ra_offset = max(0, st.session_state.ra_offset - 30)
                st.rerun()
        with pg3:
            if st.session_state.ra_offset + 30 < total and st.button("Next →", key="ra_next"):
                st.session_state.ra_offset += 30
                st.rerun()
    else:
        st.info("No risk assessments yet.")


# =============================================================================
# SECTION: MEDICATION SCHEDULES
# =============================================================================
def _render_schedules(user):
    st.markdown("### 💊 Medication Schedules")

    if "ms_offset" not in st.session_state:
        st.session_state.ms_offset = 0

    schedules, total = admin_service.get_all_schedules(limit=30, offset=st.session_state.ms_offset)
    st.markdown(f"**{total} schedules** (Showing {len(schedules)})")

    if schedules:
        st.dataframe(pd.DataFrame(schedules), use_container_width=True, hide_index=True)

        pg1, _, pg3 = st.columns([1, 2, 1])
        with pg1:
            if st.session_state.ms_offset > 0 and st.button("← Previous", key="ms_prev"):
                st.session_state.ms_offset = max(0, st.session_state.ms_offset - 30)
                st.rerun()
        with pg3:
            if st.session_state.ms_offset + 30 < total and st.button("Next →", key="ms_next"):
                st.session_state.ms_offset += 30
                st.rerun()
    else:
        st.info("No medication schedules.")


# =============================================================================
# SECTION: NOTIFICATIONS
# =============================================================================
def _render_notifications(user):
    st.markdown("### 🔔 Notifications & Worker Operations")

    from database.database import get_admin_notification_metrics
    metrics = get_admin_notification_metrics()

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Pending / Snoozed", metrics["pending_reminders"])
    m2.metric("Emails Accepted by Provider", metrics["accepted_submissions"])
    m3.metric("Confirmed Deliveries", metrics["confirmed_deliveries"])
    m4.metric("Failed Emails / Attempts", f"{metrics['failed_events']} / {metrics['failed_attempts']}")

    m5, m6, m7, m8 = st.columns(4)
    m5.metric("Retry Queue / Attempts", f"{metrics['retry_queue']} / {metrics['retry_attempts']}")
    m6.metric("Total Reminder Events", metrics["total_reminder_events"])
    m7.metric("Active Schedules", metrics["active_reminder_schedules"])
    m8.metric("Email Opt-Ins / Verified", f"{metrics['email_opt_ins']} / {metrics['verified_emails']}")

    st.markdown("##### ⚙️ Reminder Worker Status & Last Execution")
    hbs = metrics.get("worker_heartbeats") or []
    if hbs:
        latest_hb = hbs[0]
        st.caption(
            f"Latest Worker: `{latest_hb.get('worker_id')}` | Status: **{str(latest_hb.get('status', 'unknown')).upper()}** | "
            f"Last Heartbeat: `{latest_hb.get('last_heartbeat_at') or 'N/A'}` | Processed: `{latest_hb.get('processed_count', 0)}`"
        )
        st.dataframe(pd.DataFrame(hbs), use_container_width=True, hide_index=True)
    else:
        st.info("No external reminder worker heartbeat recorded yet. Run `python workers/reminder_worker.py`.")

    st.markdown("---")
    fc1, _ = st.columns([1, 3])
    with fc1:
        st_filter = st.selectbox("Status:", options=["ALL", "pending", "due", "processing", "available_in_app", "email_accepted", "sent", "retry_scheduled", "failed", "cancelled"])

    notifs, total = admin_service.get_notification_queue(status_filter=st_filter, limit=50)
    st.markdown(f"**{total} notifications**")

    if notifs:
        df = pd.DataFrame(notifs)
        cols = [c for c in ["id", "created_at", "user_email", "channel", "medicine_name",
                            "scheduled_time", "delivery_status", "error_message"] if c in df.columns]
        st.dataframe(df[cols] if cols else df, use_container_width=True, hide_index=True)

        # Retry failed
        failed_ids = [n["id"] for n in notifs if n.get("delivery_status") == "failed"]
        if failed_ids:
            st.markdown("---")
            st.markdown("##### Retry Failed Notifications")
            retry_id = st.selectbox("Select Notification ID:", options=failed_ids)
            if st.button(f"Retry #{retry_id}", type="primary"):
                ok, msg = admin_service.retry_notification(retry_id, user["user_id"])
                if ok:
                    from utils.ui_feedback import flash_feedback
                    flash_feedback(msg, icon="🔄", scope_key="global")
                    st.rerun()
                else:
                    st.error(msg)
    else:
        st.info("No notifications match the filter.")


# =============================================================================
# SECTION: DATABASE
# =============================================================================
def _render_database(user):
    st.markdown("### 🗄️ Database Inspector")

    c1, c2 = st.columns([3, 1])
    with c2:
        if st.button("Run Integrity Check"):
            rep = admin_service.run_database_integrity_check()
            if rep["integrity_ok"]:
                st.success(f"Database OK — {rep['table_count']} tables, {rep['index_count']} indexes")
            else:
                st.error(f"Issues: {rep['integrity_details']}")

    TABLES = [
        ("Users", "users"),
        ("Patients", "patients"),
        ("Medications", "medications"),
        ("Schedules", "medication_schedules"),
        ("Scheduled Doses", "scheduled_doses"),
        ("Adherence", "medication_adherence"),
        ("Notifications", "reminder_notifications"),
        ("Risk Assessments", "risk_assessments"),
        ("Prescriptions", "prescription_records"),
        ("Allergies", "allergies"),
        ("Medical Conditions", "medical_conditions"),
        ("Food Entries", "food_entries"),
        ("Audit Logs", "audit_logs"),
        ("Drug Info Cache", "drug_information_cache"),
    ]

    tbl_map = {lbl: tbl for lbl, tbl in TABLES}
    sel = st.selectbox("Select Table:", options=[lbl for lbl, _ in TABLES], key="db_table_sel")
    table_name = tbl_map[sel]

    # Schema
    schema = get_table_schema_info(table_name)
    with st.expander(f"Schema: `{table_name}` ({len(schema)} columns)"):
        st.dataframe(pd.DataFrame(schema)[["cid", "name", "type", "notnull", "dflt_value", "pk"]], use_container_width=True, hide_index=True)

    # Data
    rows, total = get_table_data_paginated(table_name, limit=50, offset=0)
    st.markdown(f"**{total} records** (Showing {len(rows)})")

    if rows:
        df = pd.DataFrame(rows)
        # Never show password hashes
        if "password_hash" in df.columns:
            df["password_hash"] = "[HIDDEN]"
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info(f"Table `{table_name}` is empty.")


# =============================================================================
# SECTION: ACTIVITY LOGS
# =============================================================================
def _render_activity_logs(user):
    st.markdown("### 📝 Activity Logs")

    fc1, fc2, fc3 = st.columns([1.5, 1, 1])
    with fc1:
        search = st.text_input("Search:", placeholder="Action, email, details...", key="log_search")
    with fc2:
        severity = st.selectbox("Severity:", ["ALL", "INFO", "WARNING", "CRITICAL"], key="log_sev")
    with fc3:
        limit = st.selectbox("Limit:", [25, 50, 100], index=1, key="log_limit")

    logs = get_audit_logs(
        limit=limit,
        severity=severity if severity != "ALL" else None,
        search_query=search if search else None
    )

    if logs:
        df = pd.DataFrame(logs)
        cols = [c for c in ["id", "created_at", "severity", "user_id", "action", "entity_type", "details", "ip_address"] if c in df.columns]
        st.dataframe(df[cols], use_container_width=True, hide_index=True)

        csv = df.to_csv(index=False).encode("utf-8")
        st.download_button(
            "📥 Export Logs (CSV)",
            data=csv,
            file_name=f"doseweave_audit_{datetime.date.today()}.csv",
            mime="text/csv"
        )
    else:
        st.info("No logs match the filter.")
