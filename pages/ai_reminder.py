"""
DoseWeave - AI REMINDER SYSTEM (Step 3 of 4)
Complete Medication Scheduling, Interaction-Aware Spacing & Reminder Management Suite.

Features:
- Deterministic multi-medicine, multi-dose scheduling harmonized with patient daily routine (meals, wake-up, bedtime).
- Clinically verified pharmacological separation constraints with source citations.
- Today's live schedule timeline with one-click Taken / Missed / Snooze actions.
- Persistent SQLite database adherence tracking and multi-channel notifications.
- Integrated medicine search, photograph recognition, prescription OCR, and clinical Q&A.
"""

import streamlit as st
import datetime
import hashlib
import json
import pandas as pd
from utils.ui_feedback import flash_feedback, consume_feedback, fragment_rerun
from database.database import (
    get_patient_by_user, get_patient_medications, get_patient_foods,
    get_patient_symptoms, get_assessment_history, get_patient_bundle,
    create_or_update_schedule, get_active_schedule, get_scheduled_doses,
    update_dose_status, get_adherence_stats, get_adherence_records,
    get_reminder_preferences, save_reminder_preferences,
    update_patient_routine, add_medication, delete_medication,
    save_recognition_record, save_prescription_record, log_audit_event,
    create_custom_reminder, get_custom_reminders, cancel_custom_reminder,
    get_user_by_id,
)
from services.scheduling_engine import scheduling_engine
from services.recommendation_service import recommendation_service
from services.reminder_service import reminder_service
from services.email_service import email_service
from services.medicine_service import medicine_service
from services.interaction_service import interaction_service
from services.gemini_service import gemini_service
from components.header import render_header

def render_clean_html(html_str: str):
    """Renders HTML cleanly without CommonMark indentation bugs."""
    if hasattr(st, "html"):
        st.html(html_str)
    else:
        cleaned = "\n".join([line.strip() for line in html_str.strip().split("\n")])
        st.markdown(cleaned, unsafe_allow_html=True)

def render_ai_reminder():
    user = st.session_state.get("user")
    user_id = user.get("user_id", st.session_state.get("user_id", 1)) if user else st.session_state.get("user_id", 1)

    # 1. Fetch live patient bundle
    bundle = st.session_state.get("patient_bundle")
    if not bundle or not bundle.get("patient") or st.session_state.get("patient_dirty", False):
        bundle = get_patient_bundle(user_id)
        st.session_state.patient_bundle = bundle
        st.session_state.patient_dirty = False

    patient = bundle.get("patient")
    st.session_state.current_patient = patient

    # 2. Render Header
    render_header(
        title="AI REMINDER SYSTEM",
        subtitle="Step 3 of 4: Interaction-aware multi-medicine scheduling, clinical timing recommendations, and personalized reminder management",
        breadcrumb="DoseWeave > Process",
        active_step=3
    )

    if not patient:
        st.warning("⚠️ Please complete Step 1 (Collect User Data) before creating your medication schedule.")
        if st.button("← Go to Step 1: Collect User Data", type="primary"):
            st.session_state.process_step = 1
            st.session_state.current_page = "process"
            st.rerun()
        return

    patient_id = patient["id"]
    medications = bundle.get("medications") or []
    foods = bundle.get("foods") or []
    symptoms = bundle.get("symptoms") or []

    # Get interaction analysis for scheduling constraints
    if "last_interaction_data" in st.session_state and st.session_state.last_interaction_data:
        interaction_data = st.session_state.last_interaction_data
    else:
        interaction_data = interaction_service.analyze_all(
            medications=medications,
            foods=foods,
            conditions=patient.get("conditions", []),
            allergies=patient.get("allergies", [])
        )
        st.session_state.last_interaction_data = interaction_data

    # =========================================================================
    # TODAY'S SCHEDULE & REMINDERS
    # =========================================================================
    st.markdown("#### 📅 Today's Schedule & Reminders")
    consume_feedback(scope_key="ai_rem_setup", inline=True, toast=True)

    if True:
        today_data = reminder_service.get_patient_today_schedule(patient_id)
        has_schedule = today_data["has_schedule"]
        doses = today_data["doses"]

        # If no active schedule yet or user requests regeneration
        if not has_schedule or not doses or st.session_state.get("force_regenerate_schedule", False):
            force_regen = bool(st.session_state.get("force_regenerate_schedule", False))
            st.session_state.force_regenerate_schedule = False

            if not medications:
                st.info("ℹ️ No active medications found in your profile. Please add your prescribed medications in Step 1: Collect User Data to generate your personalized schedule.")
            else:
                # Generate proposed schedule via constraint-based engine (cached by patient/meds signature)
                from services.interaction_schema import normalize_interaction_record
                import html as _html

                sched_sig = hashlib.sha256(
                    json.dumps(
                        {
                            "pid": patient_id,
                            "wakeup": patient.get("wakeup_time"),
                            "bedtime": patient.get("bedtime"),
                            "breakfast": patient.get("breakfast_time"),
                            "lunch": patient.get("lunch_time"),
                            "dinner": patient.get("dinner_time"),
                            "tz": patient.get("timezone"),
                            "meds": medications,
                        },
                        sort_keys=True,
                        default=str,
                    ).encode("utf-8")
                ).hexdigest()

                if (
                    not force_regen
                    and st.session_state.get("_proposed_sched_sig") == sched_sig
                    and st.session_state.get("proposed_schedule")
                ):
                    proposed = st.session_state.proposed_schedule
                else:
                    proposed = scheduling_engine.generate_schedule(
                        patient=patient,
                        medications=medications,
                        interaction_data=interaction_data,
                    )
                    st.session_state.proposed_schedule = proposed
                    st.session_state._proposed_sched_sig = sched_sig

                outcome = proposed.get("outcome", "FULLY_SCHEDULABLE")
                status_label = proposed.get("status_label", "Schedule Optimized")
                optimization_summary = proposed.get("optimization_summary", "")
                auto_allowed = bool(proposed.get("auto_activate_allowed", False))
                unresolvable = [normalize_interaction_record(u) for u in proposed.get("unresolvable_conflicts", [])]
                constraints = proposed.get("applied_timing_constraints", [])
                adjustments = proposed.get("timing_adjustments", [])
                meds_needing_info = proposed.get("medications_needing_info", [])
                unresolved_info = proposed.get("unresolved_information", [])
                infeasible_reasons = proposed.get("infeasible_reasons", [])
                proposed_doses = proposed.get("scheduled_doses", [])

                # Top Context-Specific Status Banner
                if outcome in ("CLINICAL_REVIEW_REQUIRED", "PARTIALLY_SCHEDULABLE"):
                    banner_bg, banner_border, banner_txt = "#FEF2F2", "#EF4444", "#991B1B"
                    banner_icon = "🚨"
                elif outcome == "INSUFFICIENT_INFORMATION":
                    banner_bg, banner_border, banner_txt = "#EFF6FF", "#2563EB", "#1E40AF"
                    banner_icon = "📝"
                elif outcome == "SCHEDULABLE_WITH_ADJUSTMENTS":
                    banner_bg, banner_border, banner_txt = "#ECFDF5", "#059669", "#065F46"
                    banner_icon = "⏱️"
                else:
                    banner_bg, banner_border, banner_txt = "#ECFDF5", "#10B981", "#065F46"
                    banner_icon = "✅"

                sub_line = (
                    optimization_summary
                    if optimization_summary
                    else f"Evaluated <strong>{len(medications)} active medication(s)</strong> against your daily routine, prescription details, and clinical evidence."
                )

                st.markdown(f"""
                    <div style="background: {banner_bg}; border: 1px solid {banner_border}; border-left: 5px solid {banner_border}; border-radius: 12px; padding: 1.15rem 1.4rem; margin-bottom: 1.25rem;">
                        <div style="font-weight: 800; color: {banner_txt}; font-size: 1.05rem; margin-bottom: 0.25rem;">
                            {banner_icon} {_html.escape(status_label)}
                        </div>
                        <div style="color: #334155; font-size: 0.9rem; line-height: 1.45;">
                            {sub_line}
                        </div>
                    </div>
                """, unsafe_allow_html=True)

                # 0. INLINE MISSING INFORMATION COMPLETION (no step navigation or redundant doctor referrals)
                if meds_needing_info:
                    from database.database import update_medication
                    st.markdown("##### 📝 Complete Medication Details to Generate Schedule")
                    st.caption("Confirm your prescribed frequency or details below. DoseWeave will immediately optimize your timing without leaving this page.")
                    freq_choices = [
                        "Once daily",
                        "Twice daily",
                        "Three times daily",
                        "Four times daily",
                        "At bedtime",
                        "Every 8 hours",
                        "Every 12 hours",
                        "As needed (PRN)",
                    ]
                    with st.form("inline_complete_med_info_form"):
                        edits = []
                        for idx_m, mi in enumerate(meds_needing_info):
                            st.markdown(f"**{mi['medicine_name']}** (`{mi.get('generic_name') or mi['medicine_name']}`)")
                            if mi.get("documented_timing_hint"):
                                st.caption(f"Clinical Timing Reference: {mi['documented_timing_hint']}")

                            ic1, ic2, ic3 = st.columns(3)
                            with ic1:
                                sel_freq = mi.get("frequency") or "Once daily"
                                if sel_freq not in freq_choices:
                                    freq_opts = [sel_freq] + freq_choices
                                else:
                                    freq_opts = freq_choices
                                chosen_freq = st.selectbox(
                                    "Prescribed Frequency *",
                                    options=freq_opts,
                                    index=freq_opts.index(sel_freq) if sel_freq in freq_opts else 0,
                                    key=f"inline_freq_{mi.get('medication_id')}_{idx_m}",
                                )
                            with ic2:
                                avail_s = mi.get("available_strengths") or []
                                cur_s = mi.get("strength") or ""
                                if avail_s and not cur_s:
                                    s_opts = avail_s + ["Custom / Other"]
                                    chosen_str_sel = st.selectbox("Strength", options=s_opts, key=f"inline_str_{mi.get('medication_id')}_{idx_m}")
                                    chosen_str = "" if chosen_str_sel == "Custom / Other" else chosen_str_sel
                                else:
                                    chosen_str = st.text_input("Strength", value=cur_s, placeholder="e.g. 20 mg", key=f"inline_str_t_{mi.get('medication_id')}_{idx_m}")
                            with ic3:
                                chosen_dose = st.text_input(
                                    "Prescribed Dose",
                                    value=mi.get("prescribed_dosage") or (chosen_str or "1 capsule/tablet"),
                                    key=f"inline_dose_{mi.get('medication_id')}_{idx_m}",
                                )

                            chosen_name = mi["medicine_name"]
                            if "ambiguous_identity" in mi.get("missing_fields", []) and mi.get("candidates"):
                                chosen_name = st.selectbox(
                                    "Confirm Exact Verified Medicine:",
                                    options=mi["candidates"],
                                    key=f"inline_cand_{mi.get('medication_id')}_{idx_m}",
                                )

                            edits.append((mi.get("medication_id"), chosen_name, chosen_freq, chosen_str, chosen_dose))

                        if st.form_submit_button("✓ Save Details & Optimize Schedule", type="primary", use_container_width=True):
                            for mid, nm, fq, st_val, ds_val in edits:
                                if mid:
                                    update_medication(mid, {
                                        "medicine_name": nm,
                                        "frequency": fq,
                                        "strength": st_val,
                                        "prescribed_dosage": ds_val,
                                        "actual_dosage": ds_val,
                                        "med_status": "confirmed",
                                    })
                            st.session_state.patient_dirty = True
                            st.session_state.force_regenerate_schedule = True
                            st.session_state.pop("_proposed_sched_sig", None)
                            flash_feedback("Medication details saved! Schedule regenerated.", icon="✅", scope_key="ai_rem_setup")
                            st.rerun()

                # 1. Genuine Clinical Safety Conflicts (only shown when blocking/infeasible conflicts exist)
                if unresolvable or infeasible_reasons:
                    st.markdown("##### 🚨 Clinical Safety Conflicts")
                    for uc in unresolvable:
                        st.markdown(f"""
                            <div style="background: #FEF2F2; border: 1px solid #FCA5A5; border-left: 4px solid #EF4444; border-radius: 8px; padding: 0.85rem 1.15rem; margin-bottom: 0.65rem;">
                                <div style="font-weight: 800; color: #991B1B; font-size: 0.92rem;">
                                    ⛔ {_html.escape(uc['pair'])} — {_html.escape(uc['severity'])} ({_html.escape(uc['classification'].replace('_', ' ').title())})
                                </div>
                                <div style="font-size: 0.84rem; color: #7F1D1D; margin: 0.25rem 0;">
                                    <strong>Mechanism & Consequences:</strong> {_html.escape(uc['mechanism'])} {_html.escape(uc['consequences'])}
                                </div>
                                <div style="font-size: 0.8rem; color: #B91C1C; font-weight: 600;">
                                    {_html.escape(uc['management'])} <span style="color:#64748B;font-weight:400;">(Source: {_html.escape(uc['evidence'])})</span>
                                </div>
                            </div>
                        """, unsafe_allow_html=True)
                    for inf in infeasible_reasons:
                        st.error(inf)

                # 2. Timing Constraints Applied
                if constraints or adjustments:
                    st.markdown("##### ⏱️ Applied Timing Constraints & Optimizations")
                    for c in constraints:
                        st.markdown(f"""
                            <div style="background: white; border: 1px solid #A7F3D0; border-left: 4px solid #10B981; border-radius: 8px; padding: 0.85rem 1.15rem; margin-bottom: 0.65rem;">
                                <div style="font-weight: 700; color: #065F46; font-size: 0.92rem;">
                                    ✓ {_html.escape(str(c.get('drug_primary', '')))} ⇄ {_html.escape(str(c.get('drug_secondary', '')))} ({c.get('min_separation_hours')}h Separation Applied)
                                </div>
                                <div style="font-size: 0.84rem; color: #475569; margin: 0.25rem 0;">
                                    <strong>Rationale:</strong> {_html.escape(str(c.get('mechanism', '')))}
                                </div>
                                <div style="font-size: 0.78rem; color: #64748B;">
                                    <strong>Evidence:</strong> {_html.escape(str(c.get('evidence', '')))}
                                </div>
                            </div>
                        """, unsafe_allow_html=True)
                    if adjustments:
                        st.dataframe(pd.DataFrame(adjustments), use_container_width=True, hide_index=True)

                # 3. Medication Schedule Output
                if proposed_doses:
                    st.markdown("##### ⏰ Optimized Medication Schedule" + (" (Provisional Preview — Conflicting Combination Requires Prescriber Review)" if outcome == "PARTIALLY_SCHEDULABLE" else ""))
                    p_cols = st.columns([1.0, 1.8, 1.1, 1.2, 2.3])
                    with p_cols[0]: st.markdown("**Time**")
                    with p_cols[1]: st.markdown("**Medicine & Strength**")
                    with p_cols[2]: st.markdown("**Dose / Freq**")
                    with p_cols[3]: st.markdown("**Meal Relation**")
                    with p_cols[4]: st.markdown("**Instructions & Timing Rationale**")

                    for d in proposed_doses:
                        c1, c2, c3, c4, c5 = st.columns([1.0, 1.8, 1.1, 1.2, 2.3])
                        with c1:
                            st.markdown(f"<span style='background: #EFF6FF; color: #2563EB; font-weight: 800; padding: 3px 8px; border-radius: 6px; font-size: 0.85rem;'>{_html.escape(d['scheduled_time_display'])}</span>", unsafe_allow_html=True)
                        with c2:
                            flag_txt = " ⚠️" if d.get("has_conflict") else ""
                            st_str = f" {d['strength']}" if d.get("strength") and d["strength"].lower() not in d["medicine_name"].lower() else ""
                            st.markdown(f"**{_html.escape(d['medicine_name'])}{_html.escape(st_str)}{flag_txt}**")
                            if d.get("separation_constraints") and d["separation_constraints"] != "None required":
                                st.caption(f"Spacing: {d['separation_constraints']}")
                        with c3:
                            st.markdown(f"<span style='font-size: 0.84rem; color: #1E293B;'>{_html.escape(str(d.get('prescribed_dose') or d.get('dose_amount')))}<br><span style='color:#64748B;font-size:0.78rem;'>{_html.escape(str(d.get('frequency') or ''))}</span></span>", unsafe_allow_html=True)
                        with c4:
                            st.markdown(f"<span style='font-size: 0.85rem; color: #475569;'>{_html.escape(d['meal_relation'])}</span>", unsafe_allow_html=True)
                        with c5:
                            st.markdown(f"<span style='font-size: 0.82rem; color: #334155;'>{_html.escape(d['instructions'])}</span>", unsafe_allow_html=True)
                            if d.get("timing_reason"):
                                st.caption(f"Why this time: {d['timing_reason']}")
                        st.markdown("<hr style='margin: 0.35rem 0; border: none; border-top: 1px solid #E2E8F0;'>", unsafe_allow_html=True)
                elif not meds_needing_info:
                    st.info("No fixed daily dose timings generated for this regimen.")

                # 4. Dynamic Clinical Recommendations (shown for genuine interactions/conflicts; never repeated)
                sched_recs = recommendation_service.generate_scheduling_recommendations(
                    schedule_result=proposed,
                    patient=patient,
                    medications=medications,
                    symptoms=bundle.get("symptoms") or [],
                )
                # Avoid repeating time-resolvable constraints already rendered in Section 2
                filtered_recs = [sr for sr in sched_recs if sr.get("urgency") != "Resolved via Timing Adjustment"]
                if filtered_recs:
                    st.markdown("##### 📌 Clinical Safety Guidance & Monitoring")
                    for sr in filtered_recs:
                        st.markdown(f"**{sr['pair']}** ({sr['urgency']}) — {sr['summary']}")
                        st.caption(f"Mechanism/Context: {sr['why_timing_insufficient']} | Management: {sr['management_options']} | Monitoring: {sr['monitoring']} | Source: {sr['evidence']}")
                        if sr.get("questions_for_doctor"):
                            st.caption("Questions for clinician: " + " / ".join(sr["questions_for_doctor"]))

                # 5. Unmapped Medicine Identity Notes (only when RxNorm identity itself is unknown)
                rxnorm_only_notes = [
                    u for u in unresolved_info
                    if "missing prescribed frequency" not in str(u).lower()
                    and "needs its prescribed frequency" not in str(u).lower()
                ]
                if rxnorm_only_notes and not meds_needing_info:
                    st.markdown("##### ℹ️ Medicine Verification Notes")
                    for u_item in rxnorm_only_notes:
                        st.info(u_item)

                # 6. Schedule Confirmation
                st.markdown("<div style='margin-top: 1.25rem;'></div>", unsafe_allow_html=True)
                if auto_allowed and proposed_doses:
                    if st.button("✓ CONFIRM & ACTIVATE MEDICATION REMINDER SCHEDULE", key="btn_confirm_sched", type="primary", use_container_width=True):
                        try:
                            sched_id = create_or_update_schedule(
                                patient_id=patient_id,
                                user_id=user_id,
                                schedule_name=proposed.get("schedule_name", "Active Regimen"),
                                status="active",
                                schedule_data_json=json.dumps(proposed),
                                conflict_warnings_json=json.dumps(unresolvable),
                                doses=proposed_doses,
                                horizon_days=7,
                            )
                            from database.database import create_in_app_notification
                            create_in_app_notification(
                                user_id=user_id,
                                patient_id=patient_id,
                                category="schedule_update",
                                event_type="schedule_activated",
                                title="Medication Schedule Activated",
                                message=f"Activated schedule '{proposed.get('schedule_name', 'Active Regimen')}' with {len(proposed_doses)} daily dose(s) over a 7-day rolling horizon.",
                                priority="standard",
                                action_page="ai_reminder",
                                action_label="View Schedule",
                                related_schedule_id=sched_id,
                            )
                            log_audit_event(user_id, "SCHEDULE_ACTIVATED", "medication_schedules", sched_id, f"Activated schedule with {len(proposed_doses)} daily doses")
                            st.session_state.patient_dirty = True
                            flash_feedback("Medication schedule confirmed & activated! Reminders are now running.", icon="📅", scope_key="ai_rem_today")
                            st.rerun()
                        except ValueError as ve:
                            st.error(str(ve))
                elif unresolvable or infeasible_reasons:
                    st.error("🚨 Clinical Safety Protection: Schedule activation is paused because of a serious drug interaction or infeasible spacing constraint. Review the guidance above with your prescriber or pharmacist.")
                elif meds_needing_info:
                    st.info("👆 Complete the highlighted medication details above and click **Save Details & Optimize Schedule** to unlock schedule activation.")

        else:
            # ACTIVE SCHEDULE PRESENT — DISPLAY TODAY'S DASHBOARD & ACTIONS INSIDE PARTIAL FRAGMENT
            def _today_sched_body():
                consume_feedback(scope_key="ai_rem_today", inline=True, toast=True)
                td_live = reminder_service.get_patient_today_schedule(patient_id)
                doses_live = td_live.get("doses") or []
                next_dose = td_live.get("next_dose")
                adherence_rate = td_live.get("adherence_rate", 100.0)
                taken_today = td_live.get("taken_today", [])

                # Hero Banner: Next Scheduled Dose
                if next_dose:
                    n_time = next_dose.get("scheduled_time_display") or next_dose.get("scheduled_time")
                    is_ov = next_dose.get("is_overdue", False)
                    border_c = "#EF4444" if is_ov else "#2563EB"
                    bg_c = "#FEF2F2" if is_ov else "#EFF6FF"
                    status_badge = "🚨 OVERDUE DOSE" if is_ov else "⏱️ NEXT SCHEDULED DOSE"

                    st.markdown(f"""
                        <div style="background: {bg_c}; border: 1px solid #CBD5E1; border-left: 6px solid {border_c}; border-radius: 14px; padding: 1.35rem 1.75rem; margin-bottom: 1.5rem; box-shadow: 0 4px 12px rgba(0,0,0,0.03);">
                            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
                                <div>
                                    <span style="font-size: 0.76rem; font-weight: 800; color: {border_c}; text-transform: uppercase; letter-spacing: 0.06em;">{status_badge}</span>
                                    <div style="font-size: 1.5rem; font-weight: 800; color: #0F172A; margin: 0.25rem 0;">
                                        {next_dose['medicine_name']} — {next_dose['dose_amount']}
                                    </div>
                                    <div style="font-size: 0.88rem; color: #475569;">
                                        🕒 <strong>{n_time}</strong> &nbsp;•&nbsp; 🍽️ {next_dose.get('meal_relation', 'With water')}
                                    </div>
                                </div>
                                <div style="text-align: right;">
                                    <div style="font-size: 0.8rem; color: #64748B;">Today's Adherence Rate</div>
                                    <div style="font-size: 1.8rem; font-weight: 800; color: #059669;">{adherence_rate}%</div>
                                </div>
                            </div>
                        </div>
                    """, unsafe_allow_html=True)

                # Adherence Progress Bar
                total_cnt = len(doses_live)
                taken_cnt = len(taken_today)
                st.markdown(f"**Daily Medication Completion:** {taken_cnt} of {total_cnt} doses taken today")
                st.progress(float(min(1.0, max(0.0, taken_cnt / total_cnt if total_cnt > 0 else 1.0))))

                st.markdown("<div style='margin-top: 1.25rem;'></div>", unsafe_allow_html=True)
                st.markdown("#### 🕒 Today's Dose Schedule & Adherence Controls")

                prefs_user = get_reminder_preferences(user_id)
                snooze_mins = int(prefs_user.get("default_snooze_minutes") or 15)

                # Render Each Scheduled Dose Row with Interactive Buttons
                for d in doses_live:
                    status = d.get("status", "scheduled")
                    is_ov = d.get("is_overdue", False)
                    t_display = d.get("scheduled_time_display") or d.get("scheduled_time")

                    if status == "taken":
                        badge_style = "background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0;"
                        badge_text = "✓ TAKEN"
                    elif status == "missed":
                        badge_style = "background: #FEF2F2; color: #B91C1C; border: 1px solid #FCA5A5;"
                        badge_text = "✕ MISSED"
                    elif status == "snoozed":
                        badge_style = "background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A;"
                        badge_text = "⏸️ SNOOZED"
                    elif is_ov:
                        badge_style = "background: #FEF2F2; color: #DC2626; border: 1px solid #F87171;"
                        badge_text = "⚠️ OVERDUE"
                    else:
                        badge_style = "background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE;"
                        badge_text = "⏱️ SCHEDULED"

                    st.markdown(f"""
                        <div style="background: white; border: 1px solid #E2E8F0; border-radius: 10px; padding: 1rem 1.25rem; margin-bottom: 0.65rem; box-shadow: 0 1px 4px rgba(0,0,0,0.02);">
                            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
                                <div style="flex: 1; min-width: 260px;">
                                    <div style="display: flex; align-items: center; gap: 8px;">
                                        <span style="font-size: 1.05rem; font-weight: 800; color: #0F172A;">{t_display}</span>
                                        <span style="{badge_style} font-size: 0.72rem; font-weight: 800; padding: 2px 7px; border-radius: 9999px;">{badge_text}</span>
                                    </div>
                                    <div style="font-size: 1rem; font-weight: 700; color: #1E293B; margin-top: 0.2rem;">
                                        {d['medicine_name']} <span style="font-weight: 500; font-size: 0.88rem; color: #64748B;">({d['dose_amount']})</span>
                                    </div>
                                    <div style="font-size: 0.82rem; color: #64748B; margin-top: 0.15rem;">
                                        🍽️ {d.get('meal_relation', 'With water')} &nbsp;•&nbsp; ℹ️ {d.get('instructions', '')}
                                    </div>
                                </div>
                            </div>
                        </div>
                    """, unsafe_allow_html=True)

                    btn_c1, btn_c2, btn_c3, btn_c4 = st.columns([1, 1, 1, 1.2])
                    with btn_c1:
                        if st.button("✓ Taken", key=f"btn_taken_{d['id']}", use_container_width=True, type="primary" if status != "taken" else "secondary"):
                            reminder_service.mark_dose_taken(d["id"], user_id=user_id, patient_id=patient_id)
                            st.session_state.patient_dirty = True
                            flash_feedback(f"Marked {d['medicine_name']} ({t_display}) as Taken.", icon="✅", scope_key="ai_rem_today")
                            fragment_rerun()
                    with btn_c2:
                        if st.button("✕ Missed", key=f"btn_missed_{d['id']}", use_container_width=True):
                            reminder_service.mark_dose_missed(d["id"], user_id=user_id, patient_id=patient_id)
                            st.session_state.patient_dirty = True
                            flash_feedback(f"Marked {d['medicine_name']} ({t_display}) as Missed.", level="warning", icon="⚠️", scope_key="ai_rem_today")
                            fragment_rerun()
                    with btn_c3:
                        if st.button(f"⏸️ Snooze {snooze_mins}m", key=f"btn_snooze_{d['id']}", use_container_width=True):
                            reminder_service.snooze_dose(d["id"], minutes=snooze_mins, user_id=user_id, patient_id=patient_id)
                            st.session_state.patient_dirty = True
                            flash_feedback(f"Snoozed {d['medicine_name']} for {snooze_mins} minutes.", level="info", icon="⏸️", scope_key="ai_rem_today")
                            fragment_rerun()
                    with btn_c4:
                        with st.popover("📖 Details"):
                            mono = medicine_service.get_medicine_details(d["medicine_name"])
                            st.markdown(f"**{mono['drug_name']}** ({mono.get('drug_class', 'Pharmacotherapy')})")
                            st.caption(mono.get("indications", ""))
                            st.markdown(f"**Administration:** {mono.get('administration_guidance', '')}")
                            st.markdown(f"**Common Side Effects:** {mono.get('common_side_effects', '')}")
                            st.caption(f"Source: {mono.get('source_attribution', '')}")

                    st.markdown("<div style='margin-bottom: 0.5rem;'></div>", unsafe_allow_html=True)

            if hasattr(st, "fragment"):
                st.fragment(_today_sched_body)()
            else:
                _today_sched_body()

            # Regenerate / Modify Schedule Control (full page switch back to optimizer view)
            st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)
            col_act1, col_act2 = st.columns([1.2, 1.8])
            with col_act1:
                if st.button("🔄 Recalculate / Regenerate Schedule", key="btn_regen_sched", use_container_width=True):
                    st.session_state.force_regenerate_schedule = True
                    st.session_state.pop("_proposed_sched_sig", None)
                    st.rerun()

    # =========================================================================
    # SMART CUSTOM DATE, TIME & MESSAGE REMINDERS (CONNECTED TO USER EMAIL)
    # =========================================================================
    st.markdown("---")
    st.markdown("#### 🗓️ Smart Custom Schedule & Email Reminders")
    st.caption("Schedule custom date, time, and personalized reminder messages delivered to your registered DoseWeave email & In-App Notification Bell.")

    def _custom_rem_body():
        live_user = get_user_by_id(user_id) or user or {}
        reg_email = (live_user.get("email") or "").strip()
        is_email_ver = bool(live_user.get("email_verified"))
        prefs_now = get_reminder_preferences(user_id)
        email_srv_ok, email_srv_msg = email_service.is_configured()

        with st.container(border=True):
            st.markdown(
                f"**Recipient Account Email:** `{reg_email or 'Not set'}` &nbsp;|&nbsp; "
                f"**Status:** `{'Verified ✓' if is_email_ver else 'Unverified (verify in Profile to unlock email)'}` &nbsp;|&nbsp; "
                f"**Sender:** `{'Active (' + email_srv_msg + ')' if email_srv_ok else email_srv_msg}`"
            )
            if not is_email_ver:
                st.warning("Your email address is not verified yet. In-app reminders will still work immediately; verify your email in **Profile → Email Verification** (or sign in with Google) to enable email reminders.")

            tz_choices = ["Asia/Kolkata", "UTC", "America/New_York", "America/Chicago", "America/Los_Angeles", "Europe/London", "Europe/Berlin"]
            cur_tz = prefs_now.get("timezone") or (patient.get("timezone") if patient else "Asia/Kolkata") or "Asia/Kolkata"
            if cur_tz not in tz_choices:
                tz_choices.insert(0, cur_tz)

            try:
                from zoneinfo import ZoneInfo
                local_now_dt = datetime.datetime.now(datetime.timezone.utc).astimezone(ZoneInfo(cur_tz))
            except Exception:
                local_now_dt = datetime.datetime.now()

            med_names_list = [m.get("medicine_name", "").strip() for m in medications if m.get("medicine_name")]

            with st.form("smart_custom_reminder_form"):
                cr_c1, cr_c2 = st.columns([1.4, 1])
                with cr_c1:
                    cr_title = st.text_input(
                        "Reminder Title *",
                        placeholder="e.g. Evening Metformin 500mg or Blood Pressure Check",
                    )
                with cr_c2:
                    cr_med_pick = st.selectbox(
                        "Link Active Medicine (Optional)",
                        options=["Custom / General Reminder"] + med_names_list,
                    )

                dt_c1, dt_c2, dt_c3 = st.columns(3)
                with dt_c1:
                    cr_date = st.date_input("Reminder Date *", value=local_now_dt.date(), min_value=local_now_dt.date() - datetime.timedelta(days=1))
                with dt_c2:
                    default_t = (local_now_dt + datetime.timedelta(minutes=5)).time().replace(second=0, microsecond=0)
                    cr_time = st.time_input("Reminder Time *", value=default_t)
                with dt_c3:
                    cr_tz = st.selectbox("Timezone", options=tz_choices, index=tz_choices.index(cur_tz))

                opt_c1, opt_c2, opt_c3 = st.columns(3)
                with opt_c1:
                    repeat_map = {
                        "once": "Once (Exact Date & Time)",
                        "daily": "Daily (7 days)",
                        "every_12h": "Every 12 Hours (7 days)",
                        "weekly": "Weekly (4 weeks)",
                    }
                    cr_repeat = st.selectbox("Repeat Schedule", options=list(repeat_map.keys()), format_func=lambda k: repeat_map[k])
                with opt_c2:
                    ch_map = {
                        "both": "Email + In-App Bell",
                        "in_app": "In-App Bell Only",
                        "email": "Email Only",
                    }
                    cr_channel = st.selectbox("Delivery Channel", options=list(ch_map.keys()), format_func=lambda k: ch_map[k])
                with opt_c3:
                    cr_include_note = st.checkbox("Include custom message inside email", value=True)

                cr_msg = st.text_area(
                    "Reminder Message *",
                    placeholder="e.g. Take 1 tablet after dinner with a full glass of water.",
                    height=85,
                )
                submit_custom_rem = st.form_submit_button("📅 Schedule Smart Reminder", type="primary", use_container_width=True)

            if submit_custom_rem:
                eff_title = cr_title.strip() or (f"{cr_med_pick} Reminder" if cr_med_pick != "Custom / General Reminder" else "")
                if not eff_title or not cr_msg.strip():
                    st.error("Please enter both a Reminder Title (or select a medicine) and a Reminder Message.")
                elif cr_channel == "email" and not is_email_ver:
                    st.error("Email-only reminders require a verified email address. Select 'Email + In-App Bell' or verify your email in Profile.")
                else:
                    med_link = None if cr_med_pick == "Custom / General Reminder" else cr_med_pick
                    ids_created = create_custom_reminder(
                        user_id=user_id,
                        title=eff_title,
                        message=cr_msg.strip(),
                        scheduled_date=cr_date.isoformat(),
                        scheduled_time=cr_time.strftime("%H:%M"),
                        timezone=cr_tz,
                        repeat_rule=cr_repeat,
                        channel=cr_channel,
                        patient_id=patient_id,
                        medicine_name=med_link,
                        include_message_in_email=cr_include_note,
                    )
                    if ids_created:
                        log_audit_event(user_id, "CUSTOM_REMINDER_CREATED", "custom_reminders", ids_created[0], f"Scheduled {len(ids_created)} reminder(s) starting {cr_date.isoformat()} {cr_time.strftime('%H:%M')} ({cr_tz})")
                        flash_feedback(
                            f"Smart reminder '{eff_title}' scheduled ({len(ids_created)} occurrence(s)) for {cr_date.isoformat()} at {cr_time.strftime('%H:%M')} ({cr_tz}).",
                            icon="🗓️",
                            scope_key="ai_rem_custom",
                        )
                        fragment_rerun()
                    else:
                        st.error("Unable to create reminder. Please try again.")

        # List & Manage Scheduled Custom Reminders
        consume_feedback(scope_key="ai_rem_custom", inline=True, toast=True)
        my_custom_rems = get_custom_reminders(user_id, limit=20)
        if my_custom_rems:
            st.markdown("##### 📋 Your Scheduled & Recent Custom Reminders")
            for cr in my_custom_rems:
                cr_id = cr["id"]
                st_val = str(cr.get("status", "scheduled")).upper()
                e_st = cr.get("email_delivery_status") or "-"
                in_st = cr.get("in_app_delivery_status") or "-"
                with st.container(border=True):
                    rc1, rc2, rc3 = st.columns([2.6, 0.9, 0.9])
                    with rc1:
                        st.markdown(f"**{cr['title']}** &nbsp;•&nbsp; `{cr['scheduled_date']} {cr['scheduled_time']} ({cr.get('timezone', 'UTC')})` &nbsp;•&nbsp; Status: **{st_val}**")
                        st.caption(f"{cr['message']}  |  Channel: `{cr.get('channel')}` (Email queue: `{e_st}`, In-app queue: `{in_st}`)")
                        if cr.get("last_error"):
                            st.caption(f"⚠️ {cr['last_error']}")
                    with rc2:
                        if cr.get("status") == "scheduled":
                            if st.button("⚡ Send Now", key=f"btn_cr_send_{cr_id}", use_container_width=True):
                                ok_now, msg_now = reminder_service.send_custom_reminder_now(cr_id, user_id)
                                if ok_now:
                                    flash_feedback(msg_now, icon="📨", scope_key="ai_rem_custom")
                                    fragment_rerun()
                                else:
                                    st.error(msg_now)
                    with rc3:
                        if cr.get("status") == "scheduled":
                            if st.button("✕ Cancel", key=f"btn_cr_cancel_{cr_id}", use_container_width=True):
                                cancel_custom_reminder(cr_id, user_id)
                                flash_feedback(f"Cancelled reminder '{cr['title']}'.", level="info", icon="🗑️", scope_key="ai_rem_custom")
                                fragment_rerun()

    if hasattr(st, "fragment"):
        st.fragment(_custom_rem_body)()
    else:
        _custom_rem_body()

    # Progression to Step 4
    st.markdown("<div style='margin-top: 2.5rem;'></div>", unsafe_allow_html=True)
    c_next1, c_next2, c_next3 = st.columns([1, 1.8, 1])
    with c_next2:
        if st.button("CONTINUE TO NEARBY HEALTHCARE LOCATIONS (STEP 4) →", key="reminder_to_hosp_btn", type="primary", use_container_width=True):
            st.session_state.process_step = 4
            st.session_state.current_page = "process"
            st.rerun()
