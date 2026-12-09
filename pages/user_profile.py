"""
DoseWeave - Professional Healthcare User Profile Page
Displays authenticated user account details, linked clinical patient record,
medical summary, profile completion status, real recent activity, and quick workflow actions.
"""

import os
import streamlit as st
import pandas as pd
from datetime import datetime
from database.database import (
    get_user_by_id,
    get_patient_by_user,
    get_patient_medications,
    get_patient_conditions,
    get_patient_allergies,
    get_patient_assessments,
    update_user_profile,
    change_user_password,
    get_adherence_stats,
    get_adherence_records,
    DB_PATH
)
from utils.ui_feedback import flash_feedback, consume_feedback

def format_member_date(created_at_val) -> str:
    """Formats database created_at timestamp into Month Year."""
    if not created_at_val:
        return "September 2026"
    try:
        dt = datetime.fromisoformat(str(created_at_val).replace("Z", ""))
        return dt.strftime("%B %Y")
    except Exception:
        return str(created_at_val)[:10]

def render_clean_html(html_str: str):
    """Renders HTML cleanly without CommonMark indentation or code block parsing."""
    if hasattr(st, "html"):
        st.html(html_str)
    else:
        cleaned = "\n".join([line.strip() for line in html_str.strip().split("\n")])
        st.markdown(cleaned, unsafe_allow_html=True)

def render_user_profile():
    user = st.session_state.get("user")
    if not user:
        st.warning("Please sign in to view your profile.")
        if st.button("Go to Sign In", type="primary"):
            st.session_state.auth_tab = "Login"
            st.session_state.current_page = "login"
            st.rerun()
        return

    user_id = user.get("user_id")
    consume_feedback(scope_key="prof_acct", inline=True, toast=True)
    fresh_user = get_user_by_id(user_id) or user
    patient = get_patient_by_user(user_id)

    # -------------------------------------------------------------------------
    # 1. PAGE HEADER
    # -------------------------------------------------------------------------
    render_clean_html("""
<div style="margin-bottom: 0.5rem;">
    <h1 style="font-size: 2rem; font-weight: 800; color: #0F172A; margin: 0 0 0.25rem 0;">PROFILE</h1>
    <p style="font-size: 0.95rem; color: #64748B; margin: 0;">Manage your account and view your linked patient information.</p>
</div>
""")
    st.divider()

    # -------------------------------------------------------------------------
    # 2. TWO-COLUMN RESPONSIVE LAYOUT
    # -------------------------------------------------------------------------
    col_left, col_right = st.columns([1, 1.25], gap="large")

    # =========================================================================
    # LEFT COLUMN: ACCOUNT INFORMATION & PROFILE STATUS
    # =========================================================================
    with col_left:
        render_clean_html("""
<div style="font-size: 0.82rem; font-weight: 800; color: #2563EB; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.65rem;">
    ACCOUNT INFORMATION
</div>
""")

        user_name = fresh_user.get("full_name", "Clinical User")
        user_email = fresh_user.get("email", "user@doseweave.ai")
        user_initial = user_name[0].upper() if user_name else "U"
        member_since = format_member_date(fresh_user.get("created_at"))
        display_user_id = fresh_user.get("user_id", user_id or 1)

        # Account Card with Avatar
        render_clean_html(f"""
<div class="profile-card-box">
    <div class="profile-avatar-wrapper">
        <div class="profile-avatar-circle">{user_initial}</div>
        <div>
            <div style="font-size: 1.15rem; font-weight: 800; color: #0F172A; line-height: 1.2;">{user_name}</div>
            <div style="font-size: 0.85rem; color: #64748B; margin-top: 2px;">{user_email}</div>
        </div>
    </div>
    <div class="profile-row">
        <span class="profile-row-label">Full Name</span>
        <span class="profile-row-value">{user_name}</span>
    </div>
    <div class="profile-row">
        <span class="profile-row-label">Email Address</span>
        <span class="profile-row-value">{user_email}</span>
    </div>
    <div class="profile-row">
        <span class="profile-row-label">Account Status</span>
        <span class="profile-row-value" style="color: #059669;">● Active</span>
    </div>
    <div class="profile-row">
        <span class="profile-row-label">Member Since</span>
        <span class="profile-row-value">{member_since}</span>
    </div>
    <div class="profile-row">
        <span class="profile-row-label">Account ID</span>
        <span class="profile-row-value">#{display_user_id}</span>
    </div>
</div>
""")

        # Account Actions (Edit Profile & Change Password)
        if "profile_action_mode" not in st.session_state:
            st.session_state.profile_action_mode = None

        c_act1, c_act2 = st.columns(2)
        with c_act1:
            is_editing = (st.session_state.profile_action_mode == "edit")
            if st.button("✏️ EDIT PROFILE", key="btn_edit_prof", use_container_width=True, type="primary" if is_editing else "secondary"):
                st.session_state.profile_action_mode = None if is_editing else "edit"
                st.rerun()
        with c_act2:
            is_pwd = (st.session_state.profile_action_mode == "password")
            if st.button("🔑 CHANGE PASSWORD", key="btn_change_pwd", use_container_width=True, type="primary" if is_pwd else "secondary"):
                st.session_state.profile_action_mode = None if is_pwd else "password"
                st.rerun()

        # ==================== EDIT PROFILE FORM ==================== #
        if st.session_state.profile_action_mode == "edit":
            st.markdown("<div style='margin-top: 0.75rem;'></div>", unsafe_allow_html=True)
            with st.form("edit_profile_form"):
                st.markdown("<div style='font-size: 0.95rem; font-weight: 800; color: #0F172A; margin-bottom: 0.5rem;'>Edit Account Details</div>", unsafe_allow_html=True)
                new_name = st.text_input("Full Name", value=user_name)
                new_email = st.text_input("Email Address", value=user_email)
                
                c_save, c_cancel = st.columns([1.2, 1])
                with c_save:
                    save_prof_submit = st.form_submit_button("SAVE CHANGES", type="primary", use_container_width=True)
                with c_cancel:
                    cancel_prof = st.form_submit_button("CANCEL", type="secondary", use_container_width=True)

            if cancel_prof:
                st.session_state.profile_action_mode = None
                st.rerun()

            if save_prof_submit:
                success, msg = update_user_profile(user_id, new_name, new_email)
                if success:
                    st.session_state.user["full_name"] = new_name.strip()
                    st.session_state.user["email"] = new_email.strip().lower()
                    st.session_state.profile_action_mode = None
                    flash_feedback("Profile updated successfully!", icon="✅", scope_key="prof_acct")
                    st.rerun()
                else:
                    st.error(msg)

        # ==================== CHANGE PASSWORD FORM ==================== #
        elif st.session_state.profile_action_mode == "password":
            st.markdown("<div style='margin-top: 0.75rem;'></div>", unsafe_allow_html=True)
            with st.form("change_password_form"):
                st.markdown("<div style='font-size: 0.95rem; font-weight: 800; color: #0F172A; margin-bottom: 0.5rem;'>Change Account Password</div>", unsafe_allow_html=True)
                curr_pwd = st.text_input("Current Password", type="password", placeholder="Enter current password")
                new_pwd = st.text_input("New Password", type="password", placeholder="At least 6 characters")
                confirm_new_pwd = st.text_input("Confirm New Password", type="password", placeholder="Repeat new password")
                
                c_save_pwd, c_cancel_pwd = st.columns([1.2, 1])
                with c_save_pwd:
                    save_pwd_submit = st.form_submit_button("UPDATE PASSWORD", type="primary", use_container_width=True)
                with c_cancel_pwd:
                    cancel_pwd = st.form_submit_button("CANCEL", type="secondary", use_container_width=True)

            if cancel_pwd:
                st.session_state.profile_action_mode = None
                st.rerun()

            if save_pwd_submit:
                if not curr_pwd:
                    st.error("Please enter your current password.")
                elif len(new_pwd) < 6:
                    st.error("New password must be at least 6 characters long.")
                elif new_pwd != confirm_new_pwd:
                    st.error("New passwords do not match.")
                else:
                    success, msg = change_user_password(user_id, curr_pwd, new_pwd)
                    if success:
                        st.session_state.profile_action_mode = None
                        flash_feedback("Password changed successfully!", icon="🔑", scope_key="prof_acct")
                        st.rerun()
                    else:
                        st.error(msg)

        st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

        # ---------------------------------------------------------------------
        # PROFILE STATUS (Based on Real SQLite Data)
        # ---------------------------------------------------------------------
        render_clean_html("""
<div style="font-size: 0.82rem; font-weight: 800; color: #2563EB; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.65rem;">
    PROFILE STATUS
</div>
""")

        patient_exists = patient is not None
        meds = (get_patient_medications(patient["id"]) if patient_exists else []) or []
        conds = (get_patient_conditions(patient["id"]) if patient_exists else []) or []
        allergies = (get_patient_allergies(patient["id"]) if patient_exists else []) or []
        assessments = (get_patient_assessments(patient["id"]) if patient_exists else []) or []

        med_info_complete = bool(meds or conds or allergies)
        risk_available = len(assessments) > 0

        render_clean_html(f"""
<div class="profile-card-box">
    <div class="profile-status-item">
        <span style="color: #334155; font-weight: 600;">Account</span>
        <span style="color: #059669; font-weight: 700;">✓ Complete</span>
    </div>
    <div class="profile-status-item">
        <span style="color: #334155; font-weight: 600;">Patient Information</span>
        <span style="color: {'#059669' if patient_exists else '#D97706'}; font-weight: 700;">
            {'✓ Complete' if patient_exists else '⚠️ Incomplete'}
        </span>
    </div>
    <div class="profile-status-item">
        <span style="color: #334155; font-weight: 600;">Medical Information</span>
        <span style="color: {'#059669' if med_info_complete else '#D97706'}; font-weight: 700;">
            {'✓ Complete' if med_info_complete else '⚠️ Incomplete'}
        </span>
    </div>
    <div class="profile-status-item">
        <span style="color: #334155; font-weight: 600;">Risk Assessment</span>
        <span style="color: {'#059669' if risk_available else '#64748B'}; font-weight: 700;">
            {'✓ Available' if risk_available else 'Not Available'}
        </span>
    </div>
</div>
""")

        # Logout Action
        if st.button("LOGOUT", key="btn_profile_logout", use_container_width=True):
            st.session_state.clear()
            st.session_state.current_page = "home"
            st.rerun()

    # =========================================================================
    # RIGHT COLUMN: LINKED PATIENT RECORD & MEDICAL SUMMARY
    # =========================================================================
    with col_right:
        render_clean_html("""
<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.65rem;">
    <div style="font-size: 0.82rem; font-weight: 800; color: #2563EB; letter-spacing: 0.06em; text-transform: uppercase;">
        LINKED PATIENT RECORD
    </div>
    <span style="background: #EFF6FF; color: #2563EB; font-weight: 700; font-size: 0.72rem; padding: 3px 10px; border-radius: 9999px; border: 1px solid #DBEAFE;">
        PRIMARY PROFILE
    </span>
</div>
""")

        if patient_exists:
            # 2-Column Responsive Grid for Patient Demographics
            p_name = patient.get("name", "Unknown Patient")
            p_age = f"{patient.get('age', 0)} Years"
            p_gender = patient.get("gender", "Not Specified")
            p_blood = patient.get("blood_group", "Not Specified")
            p_weight = f"{patient.get('weight', 0)} kg"
            p_height = f"{patient.get('height', 0)} cm"

            render_clean_html(f"""
<div class="profile-card-box">
    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 0.5rem;">
        <div class="patient-info-box">
            <div class="patient-info-label">PATIENT NAME</div>
            <div class="patient-info-value">{p_name}</div>
        </div>
        <div class="patient-info-box">
            <div class="patient-info-label">AGE</div>
            <div class="patient-info-value">{p_age}</div>
        </div>
        <div class="patient-info-box">
            <div class="patient-info-label">GENDER</div>
            <div class="patient-info-value">{p_gender}</div>
        </div>
        <div class="patient-info-box">
            <div class="patient-info-label">BLOOD GROUP</div>
            <div class="patient-info-value">{p_blood}</div>
        </div>
        <div class="patient-info-box">
            <div class="patient-info-label">WEIGHT</div>
            <div class="patient-info-value">{p_weight}</div>
        </div>
        <div class="patient-info-box">
            <div class="patient-info-label">HEIGHT</div>
            <div class="patient-info-value">{p_height}</div>
        </div>
    </div>
</div>
""")

            # -----------------------------------------------------------------
            # MEDICAL SUMMARY (Conditions, Allergies, Medications)
            # -----------------------------------------------------------------
            render_clean_html("""
<div style="font-size: 0.82rem; font-weight: 800; color: #0F172A; letter-spacing: 0.04em; text-transform: uppercase; margin: 1.25rem 0 0.65rem 0;">
    MEDICAL SUMMARY
</div>
""")

            with st.container():
                # Medical Conditions
                render_clean_html("<div style='font-size: 0.78rem; font-weight: 700; color: #64748B; text-transform: uppercase; margin-bottom: 0.35rem;'>Medical Conditions</div>")
                if conds:
                    cond_html = "".join([f'<span class="clinical-tag tag-condition">{c}</span>' for c in conds])
                    render_clean_html(f"<div>{cond_html}</div>")
                else:
                    st.caption("No information available.")

                st.markdown("<div style='margin-top: 0.75rem;'></div>", unsafe_allow_html=True)

                # Allergies
                render_clean_html("<div style='font-size: 0.78rem; font-weight: 700; color: #64748B; text-transform: uppercase; margin-bottom: 0.35rem;'>Allergies</div>")
                if allergies:
                    allergy_tags = []
                    for alg in allergies:
                        a_name = alg.get("allergen_name") if isinstance(alg, dict) else alg
                        allergy_tags.append(f'<span class="clinical-tag tag-allergy">{a_name}</span>')
                    render_clean_html(f"<div>{''.join(allergy_tags)}</div>")
                else:
                    st.caption("No information available.")

                st.markdown("<div style='margin-top: 0.75rem;'></div>", unsafe_allow_html=True)

                # Current Medications
                render_clean_html("<div style='font-size: 0.78rem; font-weight: 700; color: #64748B; text-transform: uppercase; margin-bottom: 0.35rem;'>Current Medications</div>")
                if meds:
                    med_data = []
                    for m in meds:
                        med_data.append({
                            "Medicine Name": m.get("medicine_name", "N/A"),
                            "Dosage": m.get("prescribed_dosage") or m.get("strength") or "As Prescribed",
                            "Frequency": m.get("frequency", "Daily")
                        })
                    med_df = pd.DataFrame(med_data)
                    st.dataframe(med_df, use_container_width=True, hide_index=True)
                else:
                    st.caption("No information available.")

            # -----------------------------------------------------------------
            # RECENT ACTIVITY (Real data from SQLite)
            # -----------------------------------------------------------------
            st.markdown("<div style='margin-top: 1.25rem;'></div>", unsafe_allow_html=True)
            render_clean_html("""
<div style="font-size: 0.82rem; font-weight: 800; color: #0F172A; letter-spacing: 0.04em; text-transform: uppercase; margin-bottom: 0.5rem;">
    RECENT ACTIVITY
</div>
""")

            if assessments:
                latest_ast = assessments[0]
                ast_date = latest_ast.get("created_at", "Recently")[:16]
                ast_level = latest_ast.get("risk_level", "Assessed")
                ast_score = latest_ast.get("risk_score", 0.0)

                level_color = "#10B981" if "LOW" in str(ast_level).upper() else "#F59E0B" if "MED" in str(ast_level).upper() else "#EF4444"

                render_clean_html(f"""
<div style="background: #F8FAFC; border: 1px solid #E2E8F0; border-left: 4px solid {level_color}; border-radius: 10px; padding: 0.75rem 1rem;">
    <div style="display: flex; justify-content: space-between; align-items: center;">
        <span style="font-weight: 700; color: #0F172A; font-size: 0.88rem;">Risk Assessment Completed</span>
        <span style="font-size: 0.75rem; color: #64748B;">{ast_date}</span>
    </div>
    <div style="font-size: 0.82rem; color: #475569; margin-top: 4px;">
        Evaluated as <strong style="color: {level_color};">{ast_level}</strong> (Score: {ast_score:.1f})
    </div>
</div>
""")
            else:
                st.caption("No recent activity available.")

        else:
            # Empty State for User with No Linked Patient Record
            render_clean_html("""
<div class="profile-card-box" style="text-align: center; padding: 2.25rem 1.5rem;">
    <div style="font-size: 2.2rem; margin-bottom: 0.5rem;">📋</div>
    <div style="font-size: 1.1rem; font-weight: 800; color: #0F172A; margin-bottom: 0.35rem;">
        No Patient Profile Created Yet
    </div>
    <p style="color: #64748B; font-size: 0.88rem; max-width: 380px; margin: 0 auto 1.25rem auto;">
        No patient information has been added yet. Add your clinical profile to enable automated risk prediction and AI safety intelligence.
    </p>
</div>
""")
            if st.button("ADD PATIENT INFORMATION", type="primary", use_container_width=True):
                st.session_state.current_page = "patient_info"
                st.session_state.process_step = 1
                st.rerun()

    # -------------------------------------------------------------------------
    # 3. QUICK ACTIONS
    # -------------------------------------------------------------------------
    st.divider()
    render_clean_html("""
<div style="font-size: 0.82rem; font-weight: 800; color: #2563EB; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.75rem;">
    QUICK ACTIONS
</div>
""")

    qa1, qa2, qa3, qa4 = st.columns(4)
    with qa1:
        if st.button("UPDATE PATIENT DATA", key="qa_update_patient", use_container_width=True):
            st.session_state.current_page = "patient_info"
            st.session_state.process_step = 1
            st.rerun()
    with qa2:
        if st.button("VIEW RISK ANALYSIS", key="qa_view_risk", use_container_width=True):
            st.session_state.current_page = "risk_prediction"
            st.session_state.process_step = 2
            st.rerun()
    with qa3:
        if st.button("AI RECOMMENDATIONS", key="qa_ai_recs", use_container_width=True):
            st.session_state.current_page = "ai_analysis"
            st.session_state.process_step = 3
            st.rerun()
    with qa4:
        if st.button("FIND NEARBY HOSPITALS", key="qa_nearby_hosp", use_container_width=True):
            st.session_state.current_page = "nearby_hospitals"
            st.session_state.process_step = 4
            st.rerun()

    # -------------------------------------------------------------------------
    # 4. PATIENT ROUTINE & SCHEDULING PREFERENCES
    # -------------------------------------------------------------------------
    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)
    with st.expander("⏰ Daily Routine & Medication Timing Anchors", expanded=False):
        st.caption("These lifestyle anchors determine the automatic calculation of morning, afternoon, and evening medication dose times.")
        if patient:
            p_r1, p_r2, p_r3 = st.columns(3)
            with p_r1:
                st.markdown(f"**Wake-up Time:** `{patient.get('wakeup_time') or '07:00'}`")
                st.markdown(f"**Bedtime:** `{patient.get('bedtime') or '22:00'}`")
            with p_r2:
                st.markdown(f"**Breakfast Time:** `{patient.get('breakfast_time') or '08:00'}`")
                st.markdown(f"**Lunch Time:** `{patient.get('lunch_time') or '13:00'}`")
            with p_r3:
                st.markdown(f"**Dinner Time:** `{patient.get('dinner_time') or '20:00'}`")
                st.markdown(f"**Time Zone:** `{patient.get('timezone') or 'UTC'}`")
        else:
            st.info("No patient profile created yet. Complete Step 1 to set your routine.")

    # -------------------------------------------------------------------------
    # 4B. MEDICATION ADHERENCE LOG & STATISTICS (Moved from AI Reminder)
    # -------------------------------------------------------------------------
    st.markdown("<div style='margin-top: 0.75rem;'></div>", unsafe_allow_html=True)
    with st.expander("📊 Medication Adherence Log & Statistics", expanded=False):
        if patient:
            adh_stats = get_adherence_stats(patient["id"])
            sc1, sc2, sc3, sc4 = st.columns(4)
            with sc1:
                st.metric("Adherence Rate", f"{adh_stats['adherence_rate']}%")
            with sc2:
                st.metric("Eligible Doses", adh_stats["total"])
            with sc3:
                st.metric("Confirmed Taken", adh_stats["taken"])
            with sc4:
                st.metric("Missed", adh_stats["missed"])

            adh_records = get_adherence_records(patient["id"], limit=10)
            if adh_records:
                st.caption("Recent Patient Adherence Actions:")
                for ar in adh_records:
                    act_badge = "✓ TAKEN" if ar["action"] == "taken" else ("✕ MISSED" if ar["action"] == "missed" else "⏸️ SNOOZED")
                    st.markdown(f"- **{ar['recorded_at']}**: {ar['medicine_name']} ({ar['scheduled_time']}) — `{act_badge}`: *{ar.get('notes', '')}*")
        else:
            st.info("Complete Step 1 to view medication adherence statistics.")

    # -------------------------------------------------------------------------
    # 5. NOTIFICATION SETTINGS (Moved from AI Reminder)
    # -------------------------------------------------------------------------
    st.divider()
    render_clean_html("""
<div style="font-size: 0.82rem; font-weight: 800; color: #2563EB; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.5rem;">
    NOTIFICATION SETTINGS
</div>
""")
    st.caption("Configure notification channels, lead time, categories, timezone, quiet hours, and email verification.")

    from database.database import (
        get_reminder_preferences, save_reminder_preferences,
        create_in_app_notification, log_audit_event
    )
    from services.reminder_service import reminder_service
    from services.email_service import email_service

    prefs = get_reminder_preferences(user_id)
    is_email_verified = bool(fresh_user.get("email_verified"))
    registered_email = fresh_user.get("email", "")

    with st.form("profile_notification_prefs_form"):
        np1, np2 = st.columns(2)
        with np1:
            st.markdown("**Notification Channels**")
            in_app_en = st.checkbox("In-App Notifications & Bell Center", value=bool(prefs.get("in_app_enabled", 1)))
            email_en = st.checkbox("Email Notifications (Explicit Opt-In)", value=bool(prefs.get("email_enabled", 0)))
            browser_en = st.checkbox("Browser Alerts (when tab is active)", value=bool(prefs.get("browser_enabled", 1)))
            sound_en = st.checkbox("Audio Notification Chime", value=bool(prefs.get("sound_enabled", 1)))

            lead_opts = [0, 5, 10, 15, 30, 60]
            cur_lead = int(prefs.get("reminder_lead_minutes") or 0)
            lead_idx = lead_opts.index(cur_lead) if cur_lead in lead_opts else 0
            lead_mins = st.selectbox(
                "Medication Reminder Lead Time",
                options=lead_opts,
                index=lead_idx,
                format_func=lambda m: "At scheduled medication time" if m == 0 else f"{m} minutes before",
            )

            snooze_opts = [5, 10, 15, 30, 60]
            cur_snz = int(prefs.get("default_snooze_minutes") or 15)
            snz_idx = snooze_opts.index(cur_snz) if cur_snz in snooze_opts else 2
            def_snooze = st.selectbox("Default Snooze Duration", options=snooze_opts, index=snz_idx, format_func=lambda m: f"{m} minutes")

        with np2:
            st.markdown("**Timezone, Quiet Hours & Privacy**")
            tz_opts = ["UTC", "Asia/Kolkata", "America/New_York", "America/Chicago", "America/Los_Angeles", "Europe/London", "Europe/Berlin"]
            cur_tz = prefs.get("timezone") or (patient.get("timezone") if patient else "UTC") or "UTC"
            if cur_tz not in tz_opts:
                tz_opts.insert(0, cur_tz)
            pref_tz = st.selectbox("Timezone", options=tz_opts, index=tz_opts.index(cur_tz))

            lang_opts = ["en", "hi", "es"]
            cur_lang = prefs.get("preferred_language") or "en"
            pref_lang = st.selectbox("Preferred Language", options=lang_opts, index=lang_opts.index(cur_lang) if cur_lang in lang_opts else 0)

            freq_opts = ["minimal", "standard", "persistent"]
            cur_freq = prefs.get("reminder_frequency") or "standard"
            rem_freq = st.selectbox("Reminder Frequency", options=freq_opts, index=freq_opts.index(cur_freq) if cur_freq in freq_opts else 1)

            missed_fu = st.checkbox("Missed-Dose Follow-Up Notifications", value=bool(prefs.get("missed_dose_followup_enabled", 1)))
            daily_sum = st.checkbox("Daily Medication Summary", value=bool(prefs.get("daily_summary_enabled", 0)))
            priv_opts = ["private", "detailed"]
            cur_priv = prefs.get("email_privacy_mode") or "private"
            email_priv = st.selectbox(
                "Email Privacy Mode",
                options=priv_opts,
                index=priv_opts.index(cur_priv) if cur_priv in priv_opts else 0,
                format_func=lambda m: "Private (no medicine names in email)" if m == "private" else "Detailed (include confirmed medicine & dose)",
            )

        st.markdown("**Quiet Hours** *(Does not alter prescribed medication timings or imply delayed dosing is clinically safe)*")
        qh1, qh2, qh3 = st.columns(3)
        with qh1:
            qh_en = st.checkbox("Enable Quiet Hours", value=bool(prefs.get("quiet_hours_enabled", 0)))
        with qh2:
            qh_start = st.text_input("Quiet Start (HH:MM)", value=prefs.get("quiet_hours_start") or "22:00")
        with qh3:
            qh_end = st.text_input("Quiet End (HH:MM)", value=prefs.get("quiet_hours_end") or "07:00")

        st.markdown("**Notification Categories**")
        cc1, cc2, cc3 = st.columns(3)
        with cc1:
            cat_med = st.checkbox("Medication Reminders", value=bool(prefs.get("cat_medication_reminders", 1)))
            cat_clin = st.checkbox("Clinical Alerts", value=bool(prefs.get("cat_clinical_alerts", 1)))
        with cc2:
            cat_sched = st.checkbox("Schedule Updates", value=bool(prefs.get("cat_schedule_updates", 1)))
            cat_health = st.checkbox("Health Assessments", value=bool(prefs.get("cat_health_assessments", 1)))
        with cc3:
            cat_refill = st.checkbox("Medication Refill Reminders", value=bool(prefs.get("cat_refill_reminders", 1)))
            cat_acct = st.checkbox("Account Notifications", value=bool(prefs.get("cat_account_notifications", 1)))

        save_notif_prefs = st.form_submit_button("SAVE NOTIFICATION SETTINGS", type="primary", use_container_width=True)

    consume_feedback(scope_key="prof_notif", inline=True, toast=True)

    if save_notif_prefs:
        ok_save = save_reminder_preferences(
            user_id=user_id,
            in_app_enabled=in_app_en,
            email_enabled=email_en,
            email_address=registered_email,
            browser_enabled=browser_en,
            sound_enabled=sound_en,
            reminder_lead_minutes=lead_mins,
            timezone=pref_tz,
            preferred_language=pref_lang,
            quiet_hours_enabled=qh_en,
            quiet_hours_start=qh_start,
            quiet_hours_end=qh_end,
            reminder_frequency=rem_freq,
            missed_dose_followup_enabled=missed_fu,
            daily_summary_enabled=daily_sum,
            default_snooze_minutes=def_snooze,
            email_privacy_mode=email_priv,
            cat_medication_reminders=cat_med,
            cat_clinical_alerts=cat_clin,
            cat_schedule_updates=cat_sched,
            cat_health_assessments=cat_health,
            cat_refill_reminders=cat_refill,
            cat_account_notifications=cat_acct,
        )
        if ok_save:
            reminder_service.sync_user_preferences_queue(user_id)
            if cat_acct:
                create_in_app_notification(
                    user_id=user_id,
                    patient_id=patient["id"] if patient else None,
                    category="account",
                    event_type="preferences_updated",
                    title="Notification Preferences Updated",
                    message="Your notification channel, timing, and privacy preferences were saved.",
                    priority="low",
                    action_page="profile",
                    action_label="Notification Settings",
                )
            log_audit_event(user_id, "NOTIFICATION_PREFS_UPDATED", "reminder_preferences", user_id, "Updated notification preferences")
            flash_feedback("Notification settings saved!", icon="🔔", scope_key="prof_notif")
            st.rerun()
        else:
            st.error("Failed to save notification settings.")

    # Account Security & Password Setup (allows Google-registered users to establish a password)
    if user and user.get("role") != "admin":
        with st.expander("🔐 Account Security & DoseWeave Password", expanded=False):
            from services.supabase_auth_service import supabase_auth_service
            auth_prov = user.get("auth_provider") or "local"
            st.caption(
                f"Signed-in provider: **{auth_prov.upper()}**. "
                "You can establish or update your DoseWeave password here so you can sign in with either Google or Email + Password without creating a duplicate account."
            )
            supa_tok = st.session_state.get("supabase_access_token", "")
            if supa_tok:
                show_prof_pw = st.checkbox("Show passwords", key="prof_show_pw")
                pw_type_prof = "default" if show_prof_pw else "password"
                with st.form("profile_set_password_form"):
                    p_new = st.text_input("New Password", type=pw_type_prof, placeholder="Min 8 chars, include letter & number")
                    p_conf = st.text_input("Confirm Password", type=pw_type_prof, placeholder="Repeat new password")
                    p_sub = st.form_submit_button("Save DoseWeave Password", type="primary", use_container_width=True)
                if p_sub:
                    ok_p, msg_p = supabase_auth_service.complete_password_reset(supa_tok, p_new, p_conf)
                    if ok_p:
                        st.success(msg_p)
                    else:
                        st.error(msg_p)
            else:
                st.info("Your current session does not hold an active Supabase token (e.g., local login). Use the button below to request a password setup/reset link via Supabase.")
                if st.button("Send Password Setup / Reset Link", key="btn_prof_send_pw_link", use_container_width=True):
                    ok_rp, msg_rp = supabase_auth_service.request_password_reset(registered_email)
                    if ok_rp:
                        st.success(msg_rp)
                    else:
                        st.error(msg_rp)

    # Email Verification & Test Delivery
    with st.expander("📧 Email Verification & Test Delivery", expanded=False):
        consume_feedback(scope_key="prof_verify", inline=True, toast=True)
        smtp_ok, smtp_msg = email_service.is_configured()
        st.markdown(f"**Registered Email:** `{registered_email}` &nbsp;|&nbsp; **Verification Status:** `{'VERIFIED' if is_email_verified else 'UNVERIFIED'}`")
        st.caption("Verification codes, test emails, and email notifications are sent directly to your registered email address.")

        ev1, ev2 = st.columns(2)
        with ev1:
            if not is_email_verified:
                if st.button("📨 Send Verification Code", key="btn_send_email_verify", use_container_width=True):
                    if not smtp_ok:
                        st.warning(f"Email delivery is not configured on the server yet ({smtp_msg}).")
                    else:
                        ok_v, msg_v = reminder_service.request_email_verification(user_id, registered_email)
                        if ok_v:
                            if hasattr(st, "toast"): st.toast(msg_v, icon="📨")
                            st.success(msg_v)
                        else:
                            st.error(msg_v)
                v_code = st.text_input("Enter 6-digit Verification Code", key="inp_email_verify_code")
                if st.button("✓ Verify Email", key="btn_confirm_email_verify", use_container_width=True, type="primary"):
                    ok_c, msg_c = reminder_service.confirm_email_verification(user_id, v_code)
                    if ok_c:
                        flash_feedback(msg_c, icon="✅", scope_key="prof_verify")
                        st.rerun()
                    else:
                        st.error(msg_c)
            else:
                st.success("Email address is verified for DoseWeave notifications.")
        with ev2:
            if st.button("📤 Send Test Email", key="btn_prof_test_email", use_container_width=True, disabled=not is_email_verified):
                if not smtp_ok:
                    st.warning(f"Email delivery is not configured on the server yet ({smtp_msg}).")
                else:
                    ok_t, msg_t = reminder_service.send_test_email(user_id, registered_email)
                    if ok_t:
                        if hasattr(st, "toast"): st.toast(msg_t, icon="📤")
                        st.success(msg_t)
                    else:
                        st.error(msg_t)
            if not is_email_verified:
                st.caption("Verify your email address first to enable test email delivery.")

    # Protected link to Admin Dashboard if user has administrative rights
    if user and user.get("role") == "admin":
        st.markdown("<div style='margin-top: 1rem;'></div>", unsafe_allow_html=True)
        if st.button("🛡️ Open System Administration Dashboard", key="btn_prof_to_admin", type="primary", use_container_width=True):
            st.session_state.current_page = "admin"
            st.rerun()


