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
from database.database import (
    get_patient_by_user, get_patient_medications, get_patient_foods,
    get_patient_symptoms, get_assessment_history, get_patient_bundle,
    create_or_update_schedule, get_active_schedule, get_scheduled_doses,
    update_dose_status, get_adherence_stats, get_adherence_records,
    get_reminder_preferences, save_reminder_preferences,
    update_patient_routine, add_medication, delete_medication,
    save_recognition_record, save_prescription_record, log_audit_event
)
from services.scheduling_engine import scheduling_engine
from services.reminder_service import reminder_service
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

    # Main Tab Navigation (Notification Preferences moved to User Profile -> Notification Settings)
    tab1, tab2 = st.tabs([
        "📅 Today's Schedule & Reminders",
        "💊 Multi-Medicine Intake & Recognition"
    ])

    # =========================================================================
    # TAB 1: TODAY'S SCHEDULE & REMINDERS
    # =========================================================================
    with tab1:
        today_data = reminder_service.get_patient_today_schedule(patient_id)
        has_schedule = today_data["has_schedule"]
        doses = today_data["doses"]

        # If no active schedule yet or user requests regeneration
        if not has_schedule or not doses or st.session_state.get("force_regenerate_schedule", False):
            st.session_state.force_regenerate_schedule = False

            if not medications:
                st.info("ℹ️ No active medications found in your profile. Please add your prescribed medications in Tab 2 or Step 1 to generate your personalized schedule.")
            else:
                # Generate proposed schedule via constraint-based engine
                from services.interaction_schema import normalize_interaction_record
                from services.recommendation_service import recommendation_service
                from services.gemini_service import gemini_service
                import html as _html

                proposed = scheduling_engine.generate_schedule(
                    patient=patient,
                    medications=medications,
                    interaction_data=interaction_data,
                )
                st.session_state.proposed_schedule = proposed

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
                            st.success("Medication details saved! Regenerating optimized schedule...")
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
                        import json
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
                            st.success("Medication schedule confirmed and activated! Reminders are now running.")
                            st.rerun()
                        except ValueError as ve:
                            st.error(str(ve))
                elif unresolvable or infeasible_reasons:
                    st.error("🚨 Clinical Safety Protection: Schedule activation is paused because of a serious drug interaction or infeasible spacing constraint. Review the guidance above with your prescriber or pharmacist.")
                elif meds_needing_info:
                    st.info("👆 Complete the highlighted medication details above and click **Save Details & Optimize Schedule** to unlock schedule activation.")

        else:
            # ACTIVE SCHEDULE PRESENT — DISPLAY TODAY'S DASHBOARD & ACTIONS
            next_dose = today_data.get("next_dose")
            adherence_rate = today_data.get("adherence_rate", 100.0)
            taken_today = today_data.get("taken_today", [])
            missed_today = today_data.get("missed_today", [])
            overdue = today_data.get("overdue", [])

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
            total_cnt = len(doses)
            taken_cnt = len(taken_today)
            st.markdown(f"**Daily Medication Completion:** {taken_cnt} of {total_cnt} doses taken today")
            st.progress(float(min(1.0, max(0.0, taken_cnt / total_cnt if total_cnt > 0 else 1.0))))

            st.markdown("<div style='margin-top: 1.25rem;'></div>", unsafe_allow_html=True)
            st.markdown("#### 🕒 Today's Dose Schedule & Adherence Controls")

            # Render Each Scheduled Dose Row with Interactive Buttons
            for idx, d in enumerate(doses):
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

                # Interactive Action Buttons Row
                prefs_user = get_reminder_preferences(user_id)
                snooze_mins = int(prefs_user.get("default_snooze_minutes") or 15)
                btn_c1, btn_c2, btn_c3, btn_c4 = st.columns([1, 1, 1, 1.2])
                with btn_c1:
                    if st.button("✓ Taken", key=f"btn_taken_{d['id']}", use_container_width=True, type="primary" if status != "taken" else "secondary"):
                        reminder_service.mark_dose_taken(d["id"], user_id=user_id, patient_id=patient_id)
                        st.session_state.patient_dirty = True
                        st.rerun()
                with btn_c2:
                    if st.button("✕ Missed", key=f"btn_missed_{d['id']}", use_container_width=True):
                        reminder_service.mark_dose_missed(d["id"], user_id=user_id, patient_id=patient_id)
                        st.session_state.patient_dirty = True
                        st.rerun()
                with btn_c3:
                    if st.button(f"⏸️ Snooze {snooze_mins}m", key=f"btn_snooze_{d['id']}", use_container_width=True):
                        reminder_service.snooze_dose(d["id"], minutes=snooze_mins, user_id=user_id, patient_id=patient_id)
                        st.session_state.patient_dirty = True
                        st.rerun()
                with btn_c4:
                    with st.popover("📖 Details"):
                        mono = medicine_service.get_medicine_details(d["medicine_name"])
                        st.markdown(f"**{mono['drug_name']}** ({mono.get('drug_class', 'Pharmacotherapy')})")
                        st.caption(mono.get("indications", ""))
                        st.markdown(f"**Administration:** {mono.get('administration_guidance', '')}")
                        st.markdown(f"**Common Side Effects:** {mono.get('common_side_effects', '')}")
                        st.caption(f"Source: {mono.get('source_attribution', '')}")

                st.markdown("<div style='margin-bottom: 0.5rem;'></div>", unsafe_allow_html=True)

            # Regenerate / Modify Schedule Control
            st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)
            col_act1, col_act2 = st.columns([1.2, 1.8])
            with col_act1:
                if st.button("🔄 Recalculate / Regenerate Schedule", key="btn_regen_sched", use_container_width=True):
                    st.session_state.force_regenerate_schedule = True
                    st.rerun()

    # =========================================================================
    # TAB 2: MULTI-MEDICINE INTAKE, SEARCH & RECOGNITION
    # =========================================================================
    with tab2:
        from services.intake_validation_service import validate_medicine_text_input
        from services.clinical_knowledge_service import clinical_knowledge_service
        from database.database import archive_medication_for_user

        st.markdown("#### 💊 Multi-Medicine Intake & Recognition")
        st.caption("Identify, verify, and confirm medicines using Search, Image Scan, Prescription Upload, or Existing Medications.")

        entry_mode = st.radio(
            "Intake Method:",
            ["1. Search Medicine", "2. Scan Medicines", "3. Upload Prescription", "4. Existing Medicines"],
            horizontal=True,
            key="radio_med_entry_mode",
        )

        # 1. SEARCH MEDICINE
        if entry_mode.startswith("1."):
            search_q = st.text_input(
                "Search by brand, generic, active ingredient, strength, or RxCUI:",
                placeholder="e.g. Metformin, Dolo 650, Atorvastatin, 6809",
                key="search_med_input",
            )
            if search_q.strip():
                is_valid_q, q_msg = validate_medicine_text_input(search_q)
                if not is_valid_q:
                    st.warning(q_msg)
                    hits = []
                else:
                    hits = medicine_service.search_medicines(search_q)
            else:
                hits = medicine_service.search_medicines("")

            if hits:
                st.caption(f"Showing {len(hits)} verified match(es):")
                for idx_h, h in enumerate(hits):
                    st_tag = h.get("mapping_status", "VERIFIED_MATCH")
                    rxcui_tag = f"RxCUI `{h['rxcui']}`" if h.get("rxcui") else "Unmapped"
                    with st.expander(f"💊 {h['drug_name']} ({h.get('generic_name') or 'N/A'}) — {st_tag} • {rxcui_tag}"):
                        st.write(f"**Generic / Ingredients:** {h.get('generic_name') or 'Unavailable'}")
                        if h.get("strength"):
                            st.write(f"**Strength:** {h.get('strength')} | **Form:** {h.get('dosage_form', 'N/A')}")
                        if h.get("indications"):
                            st.write(f"**Uses:** {str(h.get('indications'))[:320]}")
                        st.caption(f"Source: {h.get('source_attribution', 'Verified Reference')}")

                        with st.form(f"confirm_search_med_{idx_h}_{h['drug_name']}"):
                            sc1, sc2, sc3 = st.columns(3)
                            with sc1:
                                s_str = st.text_input("Strength", value=str(h.get("strength") or ""), placeholder="e.g. 500 mg")
                            with sc2:
                                s_dose = st.text_input("Prescribed Dose *", placeholder="e.g. 1 tablet")
                            with sc3:
                                s_freq = st.text_input("Frequency *", placeholder="e.g. Twice daily")
                            s_food = st.selectbox("Food Timing", ["Independent", "Before Food", "With Food", "After Food", "Empty Stomach"])
                            s_dur = st.text_input("Duration (optional)", placeholder="e.g. 14 days")
                            if st.form_submit_button(f"✓ Confirm & Add {h['drug_name']}"):
                                add_medication(patient_id, {
                                    "medicine_name": h["drug_name"],
                                    "generic_name": h.get("generic_name") or h["drug_name"],
                                    "brand_name": h.get("brand_name") or "",
                                    "active_ingredient": h.get("generic_name") or h["drug_name"],
                                    "rxcui": h.get("rxcui"),
                                    "verification_status": st_tag,
                                    "intake_method": "Manual Search",
                                    "original_input": search_q or h["drug_name"],
                                    "verification_evidence": h.get("source_attribution", ""),
                                    "med_status": "confirmed" if (s_dose.strip() and s_freq.strip()) else "draft",
                                    "strength": s_str.strip(),
                                    "prescribed_dosage": s_dose.strip(),
                                    "actual_dosage": s_dose.strip(),
                                    "frequency": s_freq.strip(),
                                    "duration": s_dur.strip(),
                                    "food_timing": s_food,
                                    "relationship": "Prescribed",
                                })
                                st.session_state.patient_dirty = True
                                st.session_state.force_regenerate_schedule = True
                                st.success(f"Added {h['drug_name']}!")
                                st.rerun()
            elif search_q.strip():
                st.info("No verified matches found. Use '4. Existing Medicines' or manual entry below if needed.")

        # 2. SCAN MEDICINES (Image Upload + Camera + Quality + Multi-Object)
        elif entry_mode.startswith("2."):
            st.caption("Upload or capture a clear photo of a medicine strip, box, bottle, or tablet.")
            ai_consent = st.checkbox("I consent to sending this uploaded medicine image to external Gemini Vision AI for packaging/imprint extraction (when configured).", key="img_ai_consent")
            up_col1, up_col2 = st.columns(2)
            with up_col1:
                photo_file = st.file_uploader("Drag & Drop Medicine Image (JPG, PNG, WEBP)", type=["jpg", "jpeg", "png", "webp"], key="photo_med_uploader")
            with up_col2:
                cam_file = st.camera_input("Or Capture via Camera", key="cam_med_input")

            active_file = photo_file or cam_file
            if active_file:
                from PIL import Image
                f_bytes = active_file.getvalue()
                p_img = Image.open(active_file)
                st.image(p_img, caption="Uploaded Image Preview", width=300)

                if st.button("⚡ VALIDATE & IDENTIFY MEDICINES", key="btn_run_med_rec", type="primary"):
                    with st.spinner("Checking image quality, detecting regions, and extracting medicine details..."):
                        rec_res = medicine_service.recognize_medicine_image(
                            file_bytes=f_bytes,
                            filename=getattr(active_file, "name", "camera.png"),
                            user_id=user_id,
                            patient_id=patient_id,
                            user_consented_ai=ai_consent,
                        )
                        st.session_state.last_rec_result = rec_res

                rec = st.session_state.get("last_rec_result")
                if rec:
                    ocr_info = rec.get("ocr") or {}
                    if ocr_info.get("available") and ocr_info.get("lines"):
                        st.caption(f"Local OCR ({ocr_info.get('engine')}): {' | '.join(ocr_info['lines'][:5])}")
                    if rec.get("evidence_conflict"):
                        st.warning(f"⚠️ Evidence Conflict: {rec['evidence_conflict']}")

                    if rec.get("status") != "SUCCESS":
                        st.error(rec.get("error") or "Recognition unavailable.")
                        for sug in rec.get("suggestions", []):
                            st.caption(f"💡 {sug}")
                        vis_info = rec.get("visual_retrieval") or {}
                        if vis_info.get("candidates"):
                            with st.expander("Top Visual Similarity Candidates (Below Threshold — Reference Only)"):
                                for vc in vis_info["candidates"]:
                                    st.caption(f"- {vc['medicine_name']} (RxCUI `{vc['rxcui']}`, cosine similarity={vc['cosine_similarity']})")
                    else:
                        detections = rec.get("detections", [])
                        st.success(f"Detected {len(detections)} medicine candidate(s). Review and confirm each individually:")
                        for idx_d, det in enumerate(detections):
                            with st.container(border=True):
                                st.markdown(f"**Detected #{idx_d + 1}: {det.get('identified_name')}** — `{det.get('verification_status')}`")
                                st.caption(f"Generic: {det.get('generic_name') or 'Unknown'} | RxCUI: `{det.get('rxcui') or 'Unmapped'}` | Method: {det.get('recognition_method', '')}")
                                if det.get("visual_markers"):
                                    st.caption(f"Evidence: {det.get('visual_markers')}")
                                default_name = det.get("identified_name", "")
                                cand_list = det.get("candidates") or []
                                if cand_list and det.get("verification_status") == "VISUAL_CANDIDATE_CONFIRM_REQUIRED":
                                    vis_raw_cands = (rec.get("visual_retrieval") or {}).get("candidates") or []
                                    if vis_raw_cands:
                                        opt_labels = [f"{c['medicine_name']} (RxCUI {c['rxcui']}, sim={c['cosine_similarity']})" for c in vis_raw_cands]
                                        chosen_opt = st.selectbox("Select Visual Candidate:", opt_labels, key=f"rec_vis_cand_{idx_d}")
                                        chosen_idx = opt_labels.index(chosen_opt)
                                        default_name = vis_raw_cands[chosen_idx]["medicine_name"]
                                c_name = st.text_input("Confirm / Correct Name:", value=default_name, key=f"rec_corr_{idx_d}")
                                rc1, rc2, rc3 = st.columns(3)
                                with rc1:
                                    r_str = st.text_input("Strength", value=det.get("strength", ""), key=f"rec_str_{idx_d}")
                                with rc2:
                                    r_dose = st.text_input("Prescribed Dose *", key=f"rec_dose_{idx_d}")
                                with rc3:
                                    r_freq = st.text_input("Frequency *", key=f"rec_freq_{idx_d}")
                                if st.button(f"✓ Confirm & Add #{idx_d + 1}", key=f"btn_conf_rec_{idx_d}", type="primary"):
                                    ident_new = clinical_knowledge_service.resolve_medicine(c_name)
                                    add_medication(patient_id, {
                                        "medicine_name": c_name.strip(),
                                        "generic_name": ident_new.get("generic_name") or det.get("generic_name") or c_name.strip(),
                                        "rxcui": ident_new.get("rxcui"),
                                        "verification_status": ident_new.get("mapping_status", "USER_CONFIRMED"),
                                        "intake_method": "Image Scan",
                                        "original_input": det.get("identified_name", ""),
                                        "recognition_model_version": det.get("recognition_method", ""),
                                        "strength": r_str.strip(),
                                        "prescribed_dosage": r_dose.strip(),
                                        "actual_dosage": r_dose.strip(),
                                        "frequency": r_freq.strip(),
                                        "med_status": "confirmed" if (r_dose.strip() and r_freq.strip()) else "draft",
                                        "relationship": "Prescribed",
                                    })
                                    st.session_state.patient_dirty = True
                                    st.session_state.force_regenerate_schedule = True
                                    st.success(f"Added {c_name}!")
                                    st.rerun()

        # 3. UPLOAD PRESCRIPTION (Image or Multi-page PDF)
        elif entry_mode.startswith("3."):
            st.caption("Upload a printed or handwritten prescription (JPG, PNG, WEBP, or multi-page PDF).")
            rx_consent = st.checkbox("I consent to sending prescription images to external Gemini Vision AI if embedded PDF text is unavailable.", key="rx_ai_consent")
            rx_file = st.file_uploader("Upload Prescription (Image or PDF)", type=["jpg", "jpeg", "png", "webp", "pdf"], key="rx_sheet_uploader")
            if rx_file:
                rx_bytes = rx_file.getvalue()
                rx_fname = rx_file.name
                if not rx_fname.lower().endswith(".pdf"):
                    from PIL import Image
                    st.image(Image.open(rx_file), caption="Prescription Preview", width=360)

                if st.button("⚡ PARSE PRESCRIPTION", key="btn_parse_rx", type="primary"):
                    with st.spinner("Extracting prescription text and verifying medicines against RxNorm..."):
                        rx_res = medicine_service.parse_prescription_document(
                            file_bytes=rx_bytes,
                            filename=rx_fname,
                            user_id=user_id,
                            patient_id=patient_id,
                            user_consented_ai=rx_consent,
                        )
                        st.session_state.last_rx_result = rx_res

                parsed_rx = st.session_state.get("last_rx_result")
                if parsed_rx:
                    if parsed_rx.get("status") != "SUCCESS":
                        st.error(parsed_rx.get("error") or "Could not extract prescription.")
                    else:
                        rx_meds = parsed_rx.get("medications", [])
                        for uf in parsed_rx.get("uncertain_fields", []):
                            st.warning(uf)
                        st.markdown(f"Extracted **{len(rx_meds)}** medicine(s). Confirm each record:")
                        for idx_r, rm in enumerate(rx_meds):
                            with st.container(border=True):
                                st.markdown(f"**{idx_r + 1}. {rm['medicine_name']}** (`{rm.get('verification_status')}` | RxCUI: `{rm.get('rxcui') or 'Unmapped'}`)")
                                rc1, rc2, rc3, rc4 = st.columns(4)
                                with rc1: e_name = st.text_input("Medicine", value=rm["medicine_name"], key=f"rx_n_{idx_r}")
                                with rc2: e_str = st.text_input("Strength", value=rm.get("strength", ""), key=f"rx_s_{idx_r}")
                                with rc3: e_dose = st.text_input("Dosage", value=rm.get("dosage", ""), key=f"rx_d_{idx_r}")
                                with rc4: e_freq = st.text_input("Frequency", value=rm.get("frequency", ""), key=f"rx_f_{idx_r}")
                                if st.button(f"✓ Confirm & Add #{idx_r + 1}", key=f"btn_add_rx_{idx_r}"):
                                    ident_rx = clinical_knowledge_service.resolve_medicine(e_name)
                                    add_medication(patient_id, {
                                        "medicine_name": e_name.strip(),
                                        "generic_name": ident_rx.get("generic_name") or rm.get("generic_name") or "",
                                        "rxcui": ident_rx.get("rxcui"),
                                        "verification_status": ident_rx.get("mapping_status", "USER_CONFIRMED"),
                                        "intake_method": "Prescription Upload",
                                        "original_input": rm["medicine_name"],
                                        "strength": e_str.strip(),
                                        "prescribed_dosage": e_dose.strip(),
                                        "actual_dosage": e_dose.strip(),
                                        "frequency": e_freq.strip(),
                                        "duration": rm.get("duration", ""),
                                        "food_timing": rm.get("food_timing") or "Independent",
                                        "instructions": rm.get("special_instructions", ""),
                                        "med_status": "confirmed" if (e_dose.strip() and e_freq.strip()) else "draft",
                                        "relationship": "Prescribed",
                                    })
                                    st.session_state.patient_dirty = True
                                    st.session_state.force_regenerate_schedule = True
                                    st.success(f"Added {e_name}!")
                                    st.rerun()

        # 4. EXISTING MEDICINES & MANUAL ADD
        else:
            st.markdown("##### ✍️ Add Medicine Manually")
            with st.form("manual_med_form"):
                m_c1, m_c2, m_c3 = st.columns(3)
                with m_c1:
                    m_name = st.text_input("Medicine Name *", placeholder="e.g. Metformin")
                    m_gen = st.text_input("Generic Name (optional)", placeholder="e.g. Metformin HCl")
                with m_c2:
                    m_str = st.text_input("Strength", placeholder="e.g. 500 mg")
                    m_dose = st.text_input("Prescribed Dose", placeholder="e.g. 1 tablet")
                with m_c3:
                    m_freq = st.text_input("Frequency", placeholder="e.g. Twice daily")
                    m_food = st.selectbox("Food Relation", ["Independent", "Before Food", "With Food", "After Food", "Empty Stomach"])
                m_inst = st.text_input("Special Administration Instructions", placeholder="e.g. Take with a full glass of water")
                m_sub = st.form_submit_button("ADD MEDICATION TO REGIMEN", type="primary", use_container_width=True)

            if m_sub:
                is_v, v_msg = validate_medicine_text_input(m_name)
                if not is_v:
                    st.error(v_msg)
                else:
                    ident_m = clinical_knowledge_service.resolve_medicine(m_name.strip())
                    add_medication(patient_id, {
                        "medicine_name": m_name.strip(),
                        "generic_name": m_gen.strip() or ident_m.get("generic_name") or "",
                        "rxcui": ident_m.get("rxcui"),
                        "verification_status": ident_m.get("mapping_status", "UNMAPPED"),
                        "intake_method": "Manual Entry",
                        "original_input": m_name.strip(),
                        "strength": m_str.strip(),
                        "prescribed_dosage": m_dose.strip(),
                        "actual_dosage": m_dose.strip(),
                        "frequency": m_freq.strip(),
                        "food_timing": m_food,
                        "instructions": m_inst.strip(),
                        "med_status": "confirmed" if (m_dose.strip() and m_freq.strip()) else "draft",
                        "is_prn": 1 if "prn" in m_freq.lower() or "as needed" in m_freq.lower() else 0,
                        "relationship": "Prescribed",
                    })
                    st.session_state.patient_dirty = True
                    st.session_state.force_regenerate_schedule = True
                    st.success(f"Added {m_name}!")
                    st.rerun()

        # Unified Multi-Medicine Review & Active Medications List
        st.markdown("---")
        st.markdown(f"##### 📋 Multi-Medicine Review ({len(medications)} logged)")
        for m in medications:
            c_m1, c_m2, c_m3 = st.columns([3, 2, 1])
            with c_m1:
                st.markdown(f"**{m['medicine_name']}** ({m.get('strength') or 'Strength unspecified'}) • `{m.get('frequency') or 'Frequency unspecified'}`")
                st.caption(f"RxCUI: `{m.get('rxcui') or 'Unmapped'}` | Status: `{m.get('verification_status', 'Unverified')}` | Intake: {m.get('intake_method', 'Manual')}")
            with c_m2:
                st.caption(f"Dose: {m.get('prescribed_dosage') or 'Unspecified'} | Food: {m.get('food_timing', 'Independent')}")
            with c_m3:
                if st.button("🗑️ Archive", key=f"del_med_{m['id']}"):
                    archive_medication_for_user(m["id"], user_id)
                    st.session_state.patient_dirty = True
                    st.session_state.force_regenerate_schedule = True
                    st.rerun()

        if medications:
            if st.button("⚡ Confirm & Analyze Regimen in Clinical Risk Analysis →", key="btn_intake_to_risk", type="primary", use_container_width=True):
                st.session_state.process_step = 2
                st.session_state.current_page = "process"
                st.rerun()

        # Patient Routine & Anchors Editor
        st.markdown("<div style='margin-top: 2rem;'></div>", unsafe_allow_html=True)
        with st.expander("⚙️ Patient Daily Routine & Meal Anchors (Harmonizes Dosing Times)"):
            st.caption("DoseWeave aligns morning, afternoon, and evening medication timings with your individual daily schedule.")
            with st.form("patient_routine_form"):
                r_c1, r_c2, r_c3 = st.columns(3)
                with r_c1:
                    w_time = st.text_input("Wake-up Time (HH:MM)", value=patient.get("wakeup_time") or "07:00")
                    b_time = st.text_input("Bedtime (HH:MM)", value=patient.get("bedtime") or "22:00")
                with r_c2:
                    bf_time = st.text_input("Breakfast Time (HH:MM)", value=patient.get("breakfast_time") or "08:00")
                    lu_time = st.text_input("Lunch Time (HH:MM)", value=patient.get("lunch_time") or "13:00")
                with r_c3:
                    dn_time = st.text_input("Dinner Time (HH:MM)", value=patient.get("dinner_time") or "20:00")
                    tz = st.selectbox("Time Zone", ["UTC", "Asia/Kolkata", "America/New_York", "Europe/London"], index=1)

                r_sub = st.form_submit_button("SAVE ROUTINE ANCHORS", type="primary")
                if r_sub:
                    update_patient_routine(
                        patient_id=patient_id,
                        wakeup_time=w_time.strip(),
                        bedtime=b_time.strip(),
                        breakfast_time=bf_time.strip(),
                        lunch_time=lu_time.strip(),
                        dinner_time=dn_time.strip(),
                        timezone=tz
                    )
                    st.session_state.patient_dirty = True
                    st.session_state.force_regenerate_schedule = True
                    st.success("Routine updated! Schedule will align with your updated meal and sleep times.")
                    st.rerun()

        st.markdown("<div style='margin-top: 1.25rem;'></div>", unsafe_allow_html=True)
        ns1, ns2 = st.columns([2, 1])
        with ns1:
            st.caption("Notification channels, email verification, quiet hours, and reminder lead time are managed in User Profile → Notification Settings.")
        with ns2:
            if st.button("⚙️ Notification Settings", key="btn_airem_to_notif_settings", use_container_width=True):
                st.session_state.current_page = "profile"
                st.rerun()

        with st.expander("📊 Medication Adherence Log & Statistics", expanded=False):
            adh_stats = get_adherence_stats(patient_id)
            sc1, sc2, sc3, sc4 = st.columns(4)
            with sc1:
                st.metric("Adherence Rate", f"{adh_stats['adherence_rate']}%")
            with sc2:
                st.metric("Eligible Doses", adh_stats["total"])
            with sc3:
                st.metric("Confirmed Taken", adh_stats["taken"])
            with sc4:
                st.metric("Missed", adh_stats["missed"])

            adh_records = get_adherence_records(patient_id, limit=10)
            if adh_records:
                st.caption("Recent Patient Adherence Actions:")
                for ar in adh_records:
                    act_badge = "✓ TAKEN" if ar["action"] == "taken" else ("✕ MISSED" if ar["action"] == "missed" else "⏸️ SNOOZED")
                    st.markdown(f"- **{ar['recorded_at']}**: {ar['medicine_name']} ({ar['scheduled_time']}) — `{act_badge}`: *{ar.get('notes', '')}*")

    # Progression to Step 4
    st.markdown("<div style='margin-top: 2.5rem;'></div>", unsafe_allow_html=True)
    c_next1, c_next2, c_next3 = st.columns([1, 1.8, 1])
    with c_next2:
        if st.button("CONTINUE TO NEARBY HEALTHCARE LOCATIONS (STEP 4) →", key="reminder_to_hosp_btn", type="primary", use_container_width=True):
            st.session_state.process_step = 4
            st.session_state.current_page = "process"
            st.rerun()
