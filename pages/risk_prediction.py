"""
DoseWeave - Clinical Risk Prediction & Detailed Clinical Analysis (Step 2 of 4)
Integrates:
- Independent Clinical Verification Engine (RxNorm, DDInter 2.0, DailyMed, SIDER, FAERS)
- Non-circular Experimental ML Model (explicitly labeled)
- Intelligent Symptom Assessment
- Clean 6-section Detailed Clinical Analysis with inline evidence & unresolved flags
- Automatic reassessment when patient data changes (without repeated rerun inference)
"""

import html as html_lib
import hashlib
import json
import streamlit as st
from database.database import (
    save_risk_assessment,
    get_patient_bundle,
    get_assessment_history,
)
from services.clinical_verification_service import clinical_verification_service
from services.clinical_knowledge_service import clinical_knowledge_service
from services.gemini_service import gemini_service
from components.header import render_header
from components.emergency_alert import render_emergency_alert


def _concern_badge_style(concern: str) -> str:
    c = (concern or "").lower()
    if "critical" in c:
        return "background:#FEE2E2;color:#991B1B;border:1px solid #FCA5A5;"
    if "high" in c:
        return "background:#FFEDD5;color:#9A3412;border:1px solid #FDBA74;"
    if "moderate" in c:
        return "background:#FEF3C7;color:#92400E;border:1px solid #FCD34D;"
    if "insufficient" in c:
        return "background:#F1F5F9;color:#475569;border:1px solid #CBD5E1;"
    return "background:#DCFCE7;color:#166534;border:1px solid #86EFAC;"


def _execute_and_save_assessment(patient_id: int, patient: dict, medications: list, foods: list, symptoms: list) -> dict:
    """Runs full clinical verification + ML prediction and persists full structured snapshot to SQLite."""
    assessment = clinical_verification_service.run_full_clinical_assessment(
        patient=patient,
        medications=medications,
        foods=foods,
        symptoms=symptoms,
    )
    ml = assessment["ml_prediction"]
    dca = assessment["detailed_clinical_analysis"]
    ds_meta = clinical_knowledge_service.get_dataset_metadata()

    concern = assessment["overall_concern"]
    if "Critical" in concern or "High" in concern:
        compat_level = "HIGH RISK"
    elif "Moderate" in concern:
        compat_level = "MODERATE RISK"
    else:
        compat_level = "LOW RISK"

    inter_summary = assessment["interaction_summary"]
    all_alerts = (
        inter_summary.get("drug_drug", [])
        + inter_summary.get("drug_food", [])
        + inter_summary.get("contraindications", [])
        + inter_summary.get("allergies", [])
    )

    rs = assessment.get("risk_scoring") or {}
    save_risk_assessment(
        patient_id=patient_id,
        risk_level=compat_level,
        risk_score=rs.get("overall_risk_score") if rs.get("overall_risk_score") is not None else ml.get("risk_score"),
        model_confidence=ml.get("model_confidence"),
        top_factors=ml.get("top_contributing_factors", []),
        raw_features=ml.get("raw_features", {}),
        emergency_flag=1 if assessment["emergency_assessment"]["is_emergency"] else 0,
        interactions=all_alerts,
        recommendations=assessment["recommendations"],
        model_version=ml.get("model_version", "2.0.0-noncircular"),
        dataset_versions=ds_meta.get("datasets", {}),
        clinical_analysis=dca,
        patient_snapshot={
            "patient": patient,
            "medications": medications,
            "foods": foods,
            "symptoms": symptoms,
        },
        evidence=dca.get("N_clinical_evidence_and_sources", {}).get("medicine_provenance", []),
        unresolved=dca.get("O_unresolved_information", []),
        overall_concern=concern,
        completeness_pct=assessment["completeness_pct"],
    )
    return assessment


def render_risk_prediction():
    import pandas as pd
    user_id = st.session_state.get("user_id", 1)

    bundle = st.session_state.get("patient_bundle")
    if (
        not bundle
        or not bundle.get("patient")
        or bundle.get("patient", {}).get("user_id") != user_id
        or st.session_state.get("patient_dirty", False)
    ):
        bundle = get_patient_bundle(user_id)
        st.session_state.patient_bundle = bundle
        st.session_state.patient_dirty = False

    patient = bundle.get("patient")
    st.session_state.current_patient = patient

    render_header(
        title="CLINICAL RISK & DETAILED ANALYSIS",
        subtitle="Step 2 of 4: Evidence-based clinical verification, symptom triage, and comprehensive clinical report",
        breadcrumb="DoseWeave > Process",
        active_step=2,
    )

    if not patient:
        st.warning("No patient profile found. Please complete Step 1 (Patient Information) first.")
        if st.button("← Go to Patient Information", type="primary"):
            st.session_state.current_page = "patient_info"
            st.session_state.process_step = 1
            st.rerun()
        return

    patient_id = patient["id"]
    medications = [m for m in (bundle.get("medications") or []) if m]
    foods = [f for f in (bundle.get("foods") or []) if f]
    symptoms = [s for s in (bundle.get("symptoms") or []) if s]
    history = bundle.get("history") or get_assessment_history(patient_id) or []

    # Compact Patient Data Strip
    sc1, sc2, sc3, sc4 = st.columns(4)
    with sc1:
        st.markdown(f"""
            <div class="clean-card" style="padding:1rem !important; min-height:100px;">
                <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">PATIENT</div>
                <div style="font-size:1rem;font-weight:700;color:#0F172A;">{html_lib.escape(str(patient.get('name', '')))}</div>
                <div style="font-size:0.8rem;color:#64748B;">{patient.get('age')}y • {html_lib.escape(str(patient.get('gender')))} • {html_lib.escape(str(patient.get('blood_group') or 'Unknown'))}</div>
            </div>
        """, unsafe_allow_html=True)
    with sc2:
        med_names = ", ".join([m.get("medicine_name", "") for m in medications[:2]]) or "None logged"
        st.markdown(f"""
            <div class="clean-card" style="padding:1rem !important; min-height:100px;">
                <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">MEDICATIONS</div>
                <div style="font-size:1rem;font-weight:700;color:#0F172A;">{len(medications)} Active</div>
                <div style="font-size:0.8rem;color:#64748B;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html_lib.escape(med_names)}</div>
            </div>
        """, unsafe_allow_html=True)
    with sc3:
        food_names = ", ".join([f.get("food_name", "") for f in foods[:2]]) or "None logged"
        st.markdown(f"""
            <div class="clean-card" style="padding:1rem !important; min-height:100px;">
                <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">FOOD & LIFESTYLE</div>
                <div style="font-size:1rem;font-weight:700;color:#0F172A;">{len(foods)} Logged</div>
                <div style="font-size:0.8rem;color:#64748B;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html_lib.escape(food_names)}</div>
            </div>
        """, unsafe_allow_html=True)
    with sc4:
        sym_names = ", ".join([s.get("symptom_name", "") for s in symptoms[:2]]) or "None reported"
        st.markdown(f"""
            <div class="clean-card" style="padding:1rem !important; min-height:100px;">
                <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">SYMPTOMS</div>
                <div style="font-size:1rem;font-weight:700;color:#0F172A;">{len(symptoms)} Reported</div>
                <div style="font-size:0.8rem;color:#64748B;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html_lib.escape(sym_names)}</div>
            </div>
        """, unsafe_allow_html=True)

    st.markdown("<div style='margin-top:0.9rem;'></div>", unsafe_allow_html=True)

    latest_db = history[0] if history else None
    db_is_outdated = bool(latest_db and latest_db.get("status") == "outdated")
    input_sig = hashlib.sha256(
        json.dumps(
            {"patient": patient, "medications": medications, "foods": foods, "symptoms": symptoms},
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    if (
        not db_is_outdated
        and latest_db
        and latest_db.get("clinical_analysis")
        and latest_db.get("patient_snapshot")
        and st.session_state.get("last_assessment_input_sig") is None
    ):
        try:
            snap_sig = hashlib.sha256(
                json.dumps(latest_db["patient_snapshot"], sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
            if snap_sig == input_sig:
                st.session_state.last_assessment_input_sig = input_sig
        except Exception:
            pass

    inputs_changed = st.session_state.get("last_assessment_input_sig") != input_sig
    needs_auto_run = (
        inputs_changed
        or (st.session_state.get("last_clinical_assessment") is None and not (not db_is_outdated and latest_db and latest_db.get("clinical_analysis")))
        or db_is_outdated
        or not (latest_db and latest_db.get("clinical_analysis"))
    )

    bc1, bc2, bc3 = st.columns([1.2, 1.2, 1])
    with bc1:
        reassess_clicked = st.button("⚡ RUN / REFRESH CLINICAL ANALYSIS", type="primary", use_container_width=True)
    with bc2:
        if st.button("📅 GO TO AI REMINDERS →", use_container_width=True):
            st.session_state.process_step = 3
            st.session_state.current_page = "process"
            st.rerun()
    with bc3:
        if st.button("✏️ Edit Patient Data", use_container_width=True):
            st.session_state.process_step = 1
            st.session_state.current_page = "process"
            st.rerun()

    if db_is_outdated:
        st.info("Patient data was updated since the previous assessment. Running fresh clinical analysis automatically...")

    if reassess_clicked or needs_auto_run:
        with st.spinner("Verifying medicines and clinical interactions against RxNorm, DDInter 2.0, DailyMed, SIDER & FAERS..."):
            assessment = _execute_and_save_assessment(patient_id, patient, medications, foods, symptoms)
            st.session_state.last_clinical_assessment = assessment
            st.session_state.last_assessment_input_sig = input_sig
            st.session_state.last_interaction_data = assessment["interaction_summary"]
            st.session_state.risk_analyzed = True
            st.session_state.gemini_clinical_explanation = None
            if "patient_bundle" in st.session_state and st.session_state["patient_bundle"]:
                st.session_state["patient_bundle"]["history"] = get_assessment_history(patient_id) or []
            history = st.session_state["patient_bundle"]["history"] if st.session_state.get("patient_bundle") else []
            if reassess_clicked and hasattr(st, "toast"):
                st.toast("Clinical risk analysis updated ⚡", icon="✅")

    assessment = st.session_state.get("last_clinical_assessment")
    if not assessment and latest_db and latest_db.get("clinical_analysis"):
        dca_saved = latest_db["clinical_analysis"]
        assessment = {
            "assessment_timestamp": latest_db.get("created_at", ""),
            "overall_concern": latest_db.get("overall_concern") or dca_saved.get("B_overall_clinical_assessment", {}).get("overall_concern", "Moderate concern"),
            "contributing_factors": dca_saved.get("B_overall_clinical_assessment", {}).get("contributing_factors", []),
            "completeness_pct": latest_db.get("completeness_pct") or dca_saved.get("B_overall_clinical_assessment", {}).get("completeness_pct", 0),
            "limitations": [
                "Database checks cover RxNorm, DDInter 2.0, DailyMed, SIDER, and FAERS.",
                "Absence of an interaction record does not guarantee safety.",
            ],
            "ml_prediction": dca_saved.get("B_overall_clinical_assessment", {}).get("ml_prediction", {"ml_available": False}),
            "risk_score": latest_db.get("risk_score"),
            "emergency_assessment": {"is_emergency": bool(latest_db.get("emergency_flag")), "emergency_symptoms": []},
            "recommendations": dca_saved.get("M_personalized_recommendations", []),
            "detailed_clinical_analysis": dca_saved,
        }
        st.session_state.last_clinical_assessment = assessment

    if not assessment:
        return

    dca = assessment["detailed_clinical_analysis"]
    concern = assessment["overall_concern"]
    ml = assessment["ml_prediction"]
    emerg = assessment["emergency_assessment"]

    dd_all = dca.get("D_drug_drug_interactions", [])
    documented_dd = [d for d in dd_all if d.get("severity") in ("Major", "Moderate", "Minor")]
    major_dd = [d for d in documented_dd if d.get("severity") == "Major"]
    dis_list = dca.get("E_drug_disease_analysis", [])
    alg_list = dca.get("F_allergy_analysis", [])
    df_list = dca.get("G_drug_food_interactions", [])
    unresolved_list = dca.get("O_unresolved_information", [])

    # -------------------------------------------------------------------------
    # PROMINENT SAFETY WARNINGS (Always visible without expanding)
    # -------------------------------------------------------------------------
    if emerg.get("is_emergency"):
        render_emergency_alert(emerg.get("emergency_symptoms", []))

    if alg_list or major_dd or any(d.get("severity") == "Major" for d in dis_list):
        warn_lines = []
        for a in alg_list:
            warn_lines.append(f"**Allergy Alert:** {a['medicine']} conflicts with recorded allergy '{a['allergen']}' ({a['source']}).")
        for d in major_dd:
            warn_lines.append(f"**Major Drug Interaction:** {d['medicine_1']} + {d['medicine_2']} — {d['description']} ({d['source']}).")
        for c in dis_list:
            if c.get("severity") == "Major":
                warn_lines.append(f"**Condition Contraindication:** {c['medicine']} with {c['condition']} ({c['source']}).")
        st.error("\n\n".join(warn_lines))

    # -------------------------------------------------------------------------
    # DETAILED CLINICAL ANALYSIS (6 Consolidated Sections)
    # -------------------------------------------------------------------------
    st.markdown("---")
    st.markdown("### 📋 Detailed Clinical Analysis")
    st.caption(f"Last assessed: {assessment.get('assessment_timestamp', 'N/A')}  •  Information Completeness: {assessment.get('completeness_pct', 0):.0f}%")

    # =========================================================================
    # 1. OVERALL HEALTH ASSESSMENT
    # =========================================================================
    with st.expander("🩺 1. Overall Health Assessment", expanded=True):
        rs = assessment.get("risk_scoring") or dca.get("B_overall_clinical_assessment", {}).get("risk_scoring") or {}
        overall_score = rs.get("overall_risk_score") if rs.get("overall_risk_score") is not None else (
            ml.get("risk_score") if ml.get("risk_score") is not None else assessment.get("risk_score")
        )
        risk_pct = rs.get("estimated_risk_percentage") if rs.get("estimated_risk_percentage") is not None else overall_score
        risk_lvl = rs.get("risk_level") or concern
        score_val = float(overall_score) if overall_score is not None else 0.0
        gauge_color = "#DC2626" if risk_lvl == "Critical" else ("#EA580C" if risk_lvl == "High" else ("#F59E0B" if risk_lvl == "Moderate" else "#10B981"))

        g_col, cards_col = st.columns([1.05, 2.2])
        with g_col:
            import plotly.graph_objects as go
            fig = go.Figure(go.Indicator(
                mode="gauge+number",
                value=score_val,
                number={"suffix": " / 100", "font": {"size": 24, "color": "#0F172A"}},
                title={"text": f"<b>{html_lib.escape(risk_lvl)} Risk</b><br><span style='font-size:12px;color:#64748B;'>Est. Risk Index: {score_val:.1f}%</span>", "font": {"size": 14}},
                gauge={
                    "axis": {"range": [0, 100], "tickwidth": 1, "tickcolor": "#CBD5E1"},
                    "bar": {"color": gauge_color},
                    "bgcolor": "#F8FAFC",
                    "borderwidth": 1,
                    "bordercolor": "#E2E8F0",
                    "steps": [
                        {"range": [0, 25], "color": "#DCFCE7"},
                        {"range": [25, 55], "color": "#FEF3C7"},
                        {"range": [55, 75], "color": "#FFEDD5"},
                        {"range": [75, 100], "color": "#FEE2E2"},
                    ],
                },
            ))
            fig.update_layout(height=210, margin=dict(l=18, r=18, t=42, b=10), paper_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

        with cards_col:
            score_line_html = (
                f"<div style='font-size:0.86rem;font-weight:700;color:#0F172A;margin-top:0.35rem;'>"
                f"Score: {float(overall_score):.1f}/100 &nbsp;|&nbsp; Est. {float(risk_pct):.1f}%"
                f"</div>"
                if overall_score is not None
                else ""
            )
            oc1, oc2, oc3 = st.columns(3)
            with oc1:
                badge_css = _concern_badge_style(concern)
                st.markdown(f"""
                    <div class="clean-card" style="text-align:center; padding:1.1rem !important; min-height:148px;">
                        <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">VERIFIED CLINICAL CONCERN</div>
                        <div style="margin:0.65rem 0 0.35rem 0;">
                            <span style="{badge_css} font-size:0.95rem; font-weight:800; padding:0.35rem 0.9rem; border-radius:9999px;">{html_lib.escape(concern)}</span>
                        </div>
                        {score_line_html}
                        <div style="font-size:0.74rem;color:#64748B;margin-top:0.2rem;">Evidence score: {rs.get('clinical_evidence_score', 'N/A')}/100</div>
                    </div>
                """, unsafe_allow_html=True)
            with oc2:
                if ml.get("ml_available"):
                    ml_score_val = ml.get("risk_score")
                    ml_score_txt = f"ML Score: {float(ml_score_val):.1f}/100 | " if ml_score_val is not None else ""
                    st.markdown(f"""
                        <div class="clean-card" style="text-align:center; padding:1.1rem !important; min-height:148px;">
                            <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">EXPERIMENTAL ML ESTIMATE</div>
                            <div style="font-size:1.18rem;font-weight:800;color:#1E40AF;margin:0.45rem 0;">{html_lib.escape(str(ml.get('risk_level')))}</div>
                            <div style="font-size:0.75rem;color:#64748B;">{ml_score_txt}Confidence: {ml.get('model_confidence')}%</div>
                            <div style="font-size:0.68rem;color:#94A3B8;margin-top:0.15rem;">Trained ML model (synthetic benchmark only)</div>
                        </div>
                    """, unsafe_allow_html=True)
                else:
                    st.markdown(f"""
                        <div class="clean-card" style="text-align:center; padding:1.1rem !important; min-height:148px;">
                            <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">EXPERIMENTAL ML ESTIMATE</div>
                            <div style="font-size:1.05rem;font-weight:700;color:#64748B;margin:0.6rem 0;">Unavailable</div>
                            <div style="font-size:0.76rem;color:#94A3B8;">{html_lib.escape(str(ml.get('error', 'Model not loaded')))}</div>
                        </div>
                    """, unsafe_allow_html=True)
            with oc3:
                sym_cat = dca.get("I_symptom_assessment", {}).get("category", "Lower concern")
                st.markdown(f"""
                    <div class="clean-card" style="text-align:center; padding:1.1rem !important; min-height:148px;">
                        <div style="font-size:0.72rem;font-weight:800;color:#64748B;text-transform:uppercase;">SYMPTOM TRIAGE & COMPLETENESS</div>
                        <div style="font-size:1.08rem;font-weight:800;color:#0F172A;margin:0.45rem 0;">{html_lib.escape(sym_cat)}</div>
                        <div style="font-size:0.76rem;color:#64748B;">Completeness: {assessment.get('completeness_pct', 0):.0f}% | Unresolved: {len(unresolved_list)}</div>
                    </div>
                """, unsafe_allow_html=True)

        if rs.get("score_breakdown"):
            st.markdown("**Major Risk-Contributing Factors (Dynamic Evidence Breakdown):**")
            for sb in rs["score_breakdown"]:
                st.markdown(f"- **{sb['factor']}** (`{sb['category']}` • **+{sb['impact_points']} pts**): {sb['evidence_detail']}")
        st.caption(rs.get("disclaimer", "Composite decision-support index combining verified clinical findings and experimental ML output; not a clinically validated probability of harm."))

        # Patient Health Summary + Key Risk Factors side by side
        s_a = dca.get("A_patient_health_summary", {})
        k_sec = dca.get("K_risk_factor_explanation", {})
        p_col, f_col = st.columns(2)
        with p_col:
            st.markdown("**Patient Health Summary**")
            st.write(f"- **Demographics:** {s_a.get('age')}y, {s_a.get('gender')} | **BMI:** {s_a.get('bmi')} | **Blood Group:** {s_a.get('blood_group')}")
            st.write(f"- **Conditions:** {', '.join(s_a.get('conditions', [])) or 'None reported'}")
            st.write(f"- **Organ / Special Status:** Kidney: {s_a.get('kidney_condition')} | Liver: {s_a.get('liver_condition')} | Pregnancy: {s_a.get('pregnancy_status')}")
            st.write(f"- **Lifestyle:** Alcohol: {s_a.get('alcohol_use')} | Smoking: {s_a.get('smoking_status')} | Supplements: {s_a.get('supplements') or 'None'}")
        with f_col:
            st.markdown("**Key Contributing Risk Factors**")
            for item in assessment.get("contributing_factors", []):
                st.markdown(f"- {item}")
            for mf in k_sec.get("model_derived_factors", [])[:3]:
                if isinstance(mf, dict):
                    st.markdown(f"- *ML Factor ({mf.get('impact', 'Info')}):* {mf.get('factor')} — {mf.get('description')}")

        if unresolved_list:
            st.warning("**Important Unresolved Information:** " + " • ".join(unresolved_list[:3]) + (f" (+{len(unresolved_list) - 3} more in relevant sections)" if len(unresolved_list) > 3 else ""))

        st.caption("Limitations: " + " ".join(assessment.get("limitations", [])))

    # =========================================================================
    # 2. INDIVIDUAL MEDICINE ANALYSIS
    # =========================================================================
    with st.expander("💊 2. Individual Medicine Analysis", expanded=True):
        meds_c = dca.get("C_individual_medicine_analysis", [])
        if meds_c:
            for vm in meds_c:
                status = vm.get("verification_status", "UNMAPPED")
                badge = "🟢" if status in ("EXACT", "INGREDIENT_MATCH") else ("🟡" if status == "AMBIGUOUS" else "⚪")
                st.markdown(f"**{badge} {vm['input_name']}** — `{status}` | Active Ingredient: **{vm.get('active_ingredient') or vm.get('generic_name')}** | RxCUI: `{vm.get('rxcui') or 'Unmapped'}` | Strength: {vm.get('strength') or 'Not specified'}")

                if status == "AMBIGUOUS" and vm.get("candidates"):
                    st.warning(f"Ambiguous medicine identity. Possible RxNorm matches: {', '.join(vm['candidates'][:3])}")
                elif status in ("UNMAPPED", "UNAVAILABLE"):
                    st.warning(f"Medicine '{vm['input_name']}' could not be mapped in RxNorm; label and interaction coverage may be incomplete.")

                secs = vm.get("dailymed", {}).get("sections", {})
                active_ing = (vm.get("active_ingredient") or vm.get("generic_name") or "").strip()
                inactive_ing = (secs.get("ingredients_list") or "").strip()
                if active_ing and inactive_ing:
                    st.markdown(f"- **Ingredients Used:** **Active:** {active_ing} | **Inactive:** {inactive_ing}")
                elif active_ing:
                    st.markdown(f"- **Ingredients Used:** {active_ing}")

                if secs:
                    if secs.get("indications_usage"):
                        st.markdown(f"- **Uses:** {secs['indications_usage'][:380]}...")
                    if secs.get("contraindications"):
                        st.markdown(f"- **Contraindications:** {secs['contraindications'][:340]}...")
                    w = secs.get("warnings") or secs.get("warnings_and_precautions") or secs.get("precautions")
                    if w:
                        st.markdown(f"- **Precautions:** {w[:340]}...")
                    st.caption(f"Source: RxNorm ({vm.get('rxcui') or 'Unmapped'}) • {vm['dailymed'].get('source')}")
                else:
                    st.caption(f"Source: RxNorm ({vm.get('rxcui') or 'Unmapped'}) • DailyMed label not found in local package.")
                st.markdown("---")
        else:
            st.info("No active medications logged.")

    # =========================================================================
    # 3. MEDICATION SAFETY ANALYSIS
    # =========================================================================
    has_safety_alerts = bool(documented_dd or dis_list or alg_list or any(f.get("severity") != "Info" for f in df_list))
    with st.expander("🛡️ 3. Medication Safety Analysis", expanded=has_safety_alerts):
        st.markdown("**Drug–Drug Interactions**")
        if dd_all:
            st.dataframe(pd.DataFrame(dd_all), use_container_width=True, hide_index=True)
        else:
            st.info("At least two active medicines are required for pairwise interaction analysis.")

        st.markdown("**Drug–Disease & Organ Precautions**")
        if dis_list:
            st.dataframe(pd.DataFrame(dis_list), use_container_width=True, hide_index=True)
        else:
            st.info("No documented drug–disease contraindications found for current conditions.")

        st.markdown("**Allergy & Cross-Reactivity Analysis**")
        if alg_list:
            st.dataframe(pd.DataFrame(alg_list), use_container_width=True, hide_index=True)
        else:
            st.info("No direct or cross-reactive allergy matches identified for verified medicines.")
        unmapped_alg_notes = [u for u in unresolved_list if "Allergy screening" in u]
        for note in unmapped_alg_notes:
            st.warning(note)

        st.markdown("**Drug–Food & Lifestyle Interactions**")
        if df_list:
            st.dataframe(pd.DataFrame(df_list), use_container_width=True, hide_index=True)
        else:
            st.info("No specific food or lifestyle interactions flagged.")

    # =========================================================================
    # 4. SYMPTOMS & SIDE EFFECTS
    # =========================================================================
    with st.expander("🩺 4. Symptoms & Side Effects", expanded=False):
        sa = dca.get("I_symptom_assessment", {})
        st.markdown(f"**Symptom Triage:** `{sa.get('category', 'Lower concern')}` — {sa.get('summary', '')}")
        if sa.get("assessed_symptoms"):
            st.dataframe(pd.DataFrame(sa["assessed_symptoms"]), use_container_width=True, hide_index=True)
        if sa.get("follow_up_questions"):
            st.warning("**Clarification Needed:** " + " | ".join(sa["follow_up_questions"]))

        st.markdown("**Documented Medicine Side Effects & Possible Associations**")
        se_list = dca.get("H_potential_side_effects", [])
        if se_list:
            for item in se_list:
                st.markdown(f"- **{item['medicine']}**")
                if item["possible_symptom_associations"]:
                    st.warning(f"Possible symptom association: {', '.join(item['possible_symptom_associations'])}")
                if item["sider_common_effects"]:
                    st.caption(f"SIDER Documented Effects: {', '.join(item['sider_common_effects'][:12])}")
                if item["faers_top_signals"]:
                    sig_str = ", ".join([f"{s['reaction_pt']} ({s['total_reports']} reports)" for s in item["faers_top_signals"][:5]])
                    st.caption(f"FAERS Pharmacovigilance Signals (reporting counts, not probabilities): {sig_str}")
        else:
            st.info("No medication side-effect profiles available.")

    # =========================================================================
    # 5. MEDICATION & ADMINISTRATION GUIDELINES
    # =========================================================================
    with st.expander("📅 5. Medication & Administration Guidelines", expanded=False):
        dos_list = dca.get("J_dosage_and_administration", [])
        if dos_list:
            dos_table = [
                {
                    "Medicine": d["medicine"],
                    "Strength": d["strength"],
                    "Prescribed Dosage": d["prescribed_dosage"],
                    "Actual Dosage": d["actual_dosage"],
                    "Frequency": d["frequency"],
                    "Route": d["route"],
                    "Food Timing": d["food_timing"],
                    "Concerns": "; ".join(d["concerns"]) if d["concerns"] else "None",
                }
                for d in dos_list
            ]
            st.dataframe(pd.DataFrame(dos_table), use_container_width=True, hide_index=True)
            for d in dos_list:
                if d.get("label_guidance"):
                    st.caption(f"**{d['medicine']} (DailyMed Guidance):** {d['label_guidance']}")
        else:
            st.info("No medications to evaluate.")

        l_sec = dca.get("L_scheduling_considerations", [])
        if l_sec:
            st.markdown("**Scheduling Considerations**")
            for item in l_sec:
                st.markdown(f"- {item}")

    # =========================================================================
    # 6. PERSONALIZED RECOMMENDATIONS
    # =========================================================================
    with st.expander("📌 6. Personalized Recommendations", expanded=True):
        recs = assessment.get("recommendations", [])
        if recs:
            for rec in recs:
                prio = rec.get("priority", "Standard")
                icon = "🚨" if prio == "Critical" else ("⚠️" if prio == "High" else ("🔎" if prio == "Medium" else "ℹ️"))
                st.markdown(f"- {icon} **[{rec.get('category')}]** {rec.get('text')}")
        if unresolved_list:
            st.markdown("**Unresolved Items Requiring Verification:**")
            for u_item in unresolved_list:
                st.markdown(f"- ⚠️ {u_item}")
