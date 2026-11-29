"""
DoseWeave - Patient Information Collection
Unified intake page collecting patient demographics, medical history (including kidney,
liver, pregnancy/breastfeeding, lab notes), allergies, verified medications (RxNorm),
food & lifestyle factors, and detailed symptoms.
Stored in SQLite connected to the authenticated user and automatically invalidates outdated assessments.
"""

import streamlit as st
from database.database import (
    save_complete_patient_data,
    get_patient_bundle,
)
from services.clinical_knowledge_service import clinical_knowledge_service
from utils.constants import (
    CHRONIC_CONDITIONS, FOOD_CATEGORIES, SYSTEM_SYMPTOMS
)
from utils.helpers import calculate_bmi
from components.header import render_header


def render_patient_info():
    user_id = st.session_state.get("user_id", 1)

    # Retrieve user-specific bundle from SQLite
    bundle = st.session_state.get("patient_bundle")
    if (
        not bundle
        or (bundle.get("patient") and bundle["patient"].get("user_id") != user_id)
        or st.session_state.get("patient_dirty", False)
    ):
        bundle = get_patient_bundle(user_id)
        st.session_state.patient_bundle = bundle
        st.session_state.patient_dirty = False

    patient = bundle.get("patient")
    st.session_state.current_patient = patient

    existing_meds = bundle.get("medications") or []
    existing_foods = bundle.get("foods") or []
    existing_symptoms = bundle.get("symptoms") or []

    render_header(
        title="COLLECT USER DATA",
        subtitle="Step 1 of 4: Enter and securely store patient information, medication details, food & lifestyle, allergies, and symptoms",
        breadcrumb="DoseWeave > Process",
        active_step=1,
    )

    # Initialize session lists from saved DB records (do not invent defaults for new users)
    if "med_list_state" not in st.session_state or st.session_state.get("_loaded_uid") != user_id:
        st.session_state.med_list_state = list(existing_meds) if existing_meds else []
        st.session_state.food_list_state = list(existing_foods) if existing_foods else []
        st.session_state._loaded_uid = user_id

    # -------------------------------------------------------------------------
    # 1. PERSONAL INFORMATION
    # -------------------------------------------------------------------------
    st.markdown("### 👤 1. Personal Information")
    p_c1, p_c2, p_c3 = st.columns(3)
    with p_c1:
        p_name = st.text_input("Patient Full Name *", value=patient["name"] if patient else "")
        p_age = st.number_input("Age (Years)", min_value=0, max_value=125, value=int(patient["age"]) if patient and patient.get("age") is not None else 35)
    with p_c2:
        gender_opts = ["Male", "Female", "Other", "Prefer not to say"]
        g_idx = gender_opts.index(patient["gender"]) if patient and patient.get("gender") in gender_opts else 0
        p_gender = st.selectbox("Gender", options=gender_opts, index=g_idx)
        blood_opts = ["Unknown", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
        b_idx = blood_opts.index(patient["blood_group"]) if patient and patient.get("blood_group") in blood_opts else 0
        p_blood = st.selectbox("Blood Group (if known)", options=blood_opts, index=b_idx)
    with p_c3:
        p_weight = st.number_input("Weight (kg)", min_value=1.0, max_value=350.0, value=float(patient["weight"]) if patient and patient.get("weight") else 70.0, step=0.5)
        p_height = st.number_input("Height (cm)", min_value=10.0, max_value=260.0, value=float(patient["height"]) if patient and patient.get("height") else 170.0, step=0.5)
        bmi, bmi_cat = calculate_bmi(p_weight, p_height)
        st.markdown(f"<div style='font-size: 0.85rem; color: #64748B; margin-top: 0.35rem;'>Calculated BMI: <strong>{bmi or 'N/A'}</strong> ({bmi_cat})</div>", unsafe_allow_html=True)

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 2. MEDICAL HISTORY, ORGAN FUNCTION & SPECIAL POPULATIONS
    # -------------------------------------------------------------------------
    st.markdown("### 🩺 2. Medical Information & History")
    existing_conds = patient.get("conditions", []) if patient else []
    selected_conditions = []

    m_cols = st.columns(2)
    for idx, cond in enumerate(CHRONIC_CONDITIONS):
        with m_cols[idx % 2]:
            checked = cond in existing_conds or any(cond.lower() in ec.lower() for ec in existing_conds)
            if st.checkbox(cond, value=checked, key=f"cond_check_{idx}"):
                selected_conditions.append(cond)

    other_default = ", ".join([ec for ec in existing_conds if ec not in CHRONIC_CONDITIONS])
    other_conds_txt = st.text_input("Other Medical Conditions (comma-separated)", value=other_default, placeholder="e.g. Hypothyroidism, High cholesterol")
    if other_conds_txt.strip():
        for item in other_conds_txt.split(","):
            if item.strip() and item.strip() not in selected_conditions:
                selected_conditions.append(item.strip())

    org_c1, org_c2, org_c3 = st.columns(3)
    with org_c1:
        k_opts = ["Unknown", "None", "Mild impairment", "Chronic kidney disease", "Dialysis"]
        k_val = (patient or {}).get("kidney_condition", "Unknown")
        k_idx = k_opts.index(k_val) if k_val in k_opts else 0
        kidney_cond = st.selectbox("Kidney Condition", options=k_opts, index=k_idx)
    with org_c2:
        l_opts = ["Unknown", "None", "Mild impairment", "Fatty liver / Hepatitis", "Cirrhosis / Severe liver disease"]
        l_val = (patient or {}).get("liver_condition", "Unknown")
        l_idx = l_opts.index(l_val) if l_val in l_opts else 0
        liver_cond = st.selectbox("Liver Condition", options=l_opts, index=l_idx)
    with org_c3:
        preg_opts = ["Not applicable", "No", "Pregnant", "Breastfeeding", "Unknown"]
        preg_val = (patient or {}).get("pregnancy_status", "Not applicable")
        preg_idx = preg_opts.index(preg_val) if preg_val in preg_opts else 0
        preg_status = st.selectbox("Pregnancy / Breastfeeding", options=preg_opts, index=preg_idx)

    lab_notes = st.text_input(
        "Relevant Laboratory Info (optional)",
        value=(patient or {}).get("lab_notes") or "",
        placeholder="e.g. eGFR 55 mL/min, HbA1c 7.1%, INR 2.4"
    )

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 3. KNOWN ALLERGIES & PREVIOUS ADVERSE REACTIONS
    # -------------------------------------------------------------------------
    st.markdown("### ⚠️ 3. Known Allergies & Previous Adverse Drug Reactions")
    existing_med_algs = [a.get("allergen_name", "") for a in (patient or {}).get("allergies", []) if a.get("allergen_type", "Medicine") == "Medicine"]
    existing_food_algs = [a.get("allergen_name", "") for a in (patient or {}).get("allergies", []) if a.get("allergen_type") != "Medicine"]
    al_c1, al_c2 = st.columns(2)
    with al_c1:
        med_allergies = st.text_area(
            "Medicine Allergies / Prior ADRs (comma-separated)",
            value=", ".join(existing_med_algs),
            placeholder="e.g. Penicillin, Aspirin, Sulfa drugs",
            height=70,
        )
    with al_c2:
        food_allergies = st.text_area(
            "Food & Other Allergies (comma-separated)",
            value=", ".join(existing_food_algs),
            placeholder="e.g. Peanuts, Shellfish, Dairy",
            height=70,
        )

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 4. MEDICATION INFORMATION (with RxNorm Verification)
    # -------------------------------------------------------------------------
    st.markdown(f"### 💊 4. Medication Information ({len(st.session_state.med_list_state)} logged)")
    st.caption("Add every prescription or OTC medicine currently taken. Names are verified against RxNorm.")

    for idx, med in enumerate(st.session_state.med_list_state):
        m_title = med.get("medicine_name") or "New Medicine"
        with st.expander(f"Medicine #{idx + 1}: {m_title} ({med.get('strength', '')})", expanded=True):
            mc1, mc2, mc3 = st.columns(3)
            with mc1:
                med["medicine_name"] = st.text_input("Entered Medicine Name *", value=med.get("medicine_name", ""), key=f"m_name_{idx}")
                med["strength"] = st.text_input("Strength", value=med.get("strength", ""), placeholder="e.g. 500 mg", key=f"m_str_{idx}")
                med["route"] = st.selectbox("Route", options=["Oral", "Topical", "Inhalation", "Injection", "Sublingual", "Other"], index=0, key=f"m_route_{idx}")
                rel_opts = ["Prescribed by Physician", "Self-Medicated (OTC)", "Unknown"]
                r_idx = rel_opts.index(med.get("relationship", "Prescribed by Physician")) if med.get("relationship") in rel_opts else 0
                med["relationship"] = st.selectbox("Status", options=rel_opts, index=r_idx, key=f"m_rel_{idx}")
            with mc2:
                med["prescribed_dosage"] = st.text_input("Prescribed Dosage", value=med.get("prescribed_dosage", ""), placeholder="e.g. 1 tablet twice daily", key=f"m_pdose_{idx}")
                med["actual_dosage"] = st.text_input("Actual Dosage Taken", value=med.get("actual_dosage", ""), placeholder="e.g. 1 tablet twice daily", key=f"m_adose_{idx}")
                med["frequency"] = st.text_input("Frequency", value=med.get("frequency", ""), placeholder="e.g. Twice a day", key=f"m_freq_{idx}")
                med["food_timing"] = st.selectbox("Food Instructions", options=["Independent", "Before Food", "With Food", "After Food", "Empty Stomach"], key=f"m_foodt_{idx}")
            with mc3:
                med["reason"] = st.text_input("Reason for Taking (if known)", value=med.get("reason", ""), key=f"m_reason_{idx}")
                med["duration"] = st.text_input("Treatment Duration", value=med.get("duration", ""), placeholder="e.g. Ongoing / 10 days", key=f"m_dur_{idx}")
                med["start_date"] = st.text_input("Start Date (optional)", value=med.get("start_date", "") or "", placeholder="YYYY-MM-DD", key=f"m_sdate_{idx}")
                if st.button(f"🗑️ Remove Medicine #{idx + 1}", key=f"del_med_btn_{idx}"):
                    st.session_state.med_list_state.pop(idx)
                    st.rerun()

            if med["medicine_name"].strip():
                ident = clinical_knowledge_service.resolve_medicine(med["medicine_name"])
                med["generic_name"] = ident.get("generic_name") or med["medicine_name"]
                med["active_ingredient"] = ident.get("generic_name") or med["medicine_name"]
                med["rxcui"] = ident.get("rxcui")
                med["verification_status"] = ident.get("mapping_status", "UNMAPPED")
                if ident["mapping_status"] in ("EXACT", "INGREDIENT_MATCH"):
                    st.caption(f"✓ RxNorm Verified: **{ident['canonical_name']}** (RxCUI: `{ident['rxcui']}`)")
                elif ident["mapping_status"] == "AMBIGUOUS":
                    st.caption(f"⚠️ Ambiguous name — candidates: {', '.join(ident.get('candidates', [])[:3])}")
                else:
                    st.caption("ℹ️ Unmapped in RxNorm — will be flagged for pharmacist verification.")

    if st.button("➕ Add Medicine", key="add_med_row_btn"):
        st.session_state.med_list_state.append({
            "medicine_name": "",
            "strength": "",
            "prescribed_dosage": "",
            "actual_dosage": "",
            "frequency": "",
            "route": "Oral",
            "food_timing": "Independent",
            "duration": "",
            "start_date": "",
            "reason": "",
            "relationship": "Prescribed by Physician",
        })
        st.rerun()

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 5. FOOD & LIFESTYLE INFORMATION
    # -------------------------------------------------------------------------
    st.markdown(f"### 🥗 5. Food & Lifestyle Information ({len(st.session_state.food_list_state)} logged)")
    ls_c1, ls_c2, ls_c3 = st.columns(3)
    with ls_c1:
        alc_opts = ["Unknown", "None", "Occasional", "Regular", "Heavy"]
        alc_val = (patient or {}).get("alcohol_use", "Unknown")
        alcohol_use = st.selectbox("Alcohol Consumption", options=alc_opts, index=alc_opts.index(alc_val) if alc_val in alc_opts else 0)
    with ls_c2:
        smk_opts = ["Unknown", "Never", "Former", "Current"]
        smk_val = (patient or {}).get("smoking_status", "Unknown")
        smoking_status = st.selectbox("Smoking Status", options=smk_opts, index=smk_opts.index(smk_val) if smk_val in smk_opts else 0)
    with ls_c3:
        supplements = st.text_input("Dietary Supplements (optional)", value=(patient or {}).get("supplements") or "", placeholder="e.g. St. John's Wort, Fish Oil, Vitamin D")

    for idx, food in enumerate(st.session_state.food_list_state):
        with st.expander(f"Dietary Item #{idx + 1}: {food.get('food_name', 'Item')}", expanded=True):
            fc1, fc2, fc3 = st.columns(3)
            with fc1:
                food["food_name"] = st.text_input("Food / Drink Name", value=food.get("food_name", ""), key=f"f_name_{idx}")
                cat_idx = FOOD_CATEGORIES.index(food.get("category", "General Food")) if food.get("category") in FOOD_CATEGORIES else 0
                food["category"] = st.selectbox("Category", options=FOOD_CATEGORIES, index=cat_idx, key=f"f_cat_{idx}")
            with fc2:
                food["quantity"] = st.text_input("Quantity / Portion", value=food.get("quantity", ""), key=f"f_qty_{idx}")
                food["time_consumed"] = st.selectbox("Time Consumed", options=["Breakfast", "Lunch", "Dinner", "Evening Snack", "Throughout Day"], key=f"f_time_{idx}")
            with fc3:
                rel_opts = ["Before Medicine", "With Medicine", "After Medicine"]
                r_idx = rel_opts.index(food.get("relationship_to_med", "With Medicine")) if food.get("relationship_to_med") in rel_opts else 1
                food["relationship_to_med"] = st.selectbox("Relationship to Medicine", options=rel_opts, index=r_idx, key=f"f_rel_{idx}")
                if st.button(f"🗑️ Remove Item #{idx + 1}", key=f"del_food_btn_{idx}"):
                    st.session_state.food_list_state.pop(idx)
                    st.rerun()

    if st.button("➕ Add Food / Drink Item", key="add_food_row_btn"):
        st.session_state.food_list_state.append({
            "food_name": "",
            "category": "General Food",
            "quantity": "",
            "time_consumed": "Lunch",
            "relationship_to_med": "With Medicine",
        })
        st.rerun()

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 6. SYMPTOMS (Detailed Clinical Intake)
    # -------------------------------------------------------------------------
    st.markdown("### 🩺 6. Symptoms & Progression")
    st.caption("Select any symptoms experienced and provide severity, duration, onset, and progression.")

    sym_map = {s["symptom_name"]: s for s in existing_symptoms}
    selected_symptoms = []

    s_cols = st.columns(3)
    for idx, sym in enumerate(SYSTEM_SYMPTOMS):
        with s_cols[idx % 3]:
            existing_s = sym_map.get(sym, {})
            is_checked = sym in sym_map
            if st.checkbox(sym, value=is_checked, key=f"sym_chk_{idx}"):
                default_sev = existing_s.get("severity", "Mild")
                sev_idx = ["Mild", "Moderate", "Severe"].index(default_sev) if default_sev in ["Mild", "Moderate", "Severe"] else 0
                sev = st.selectbox(f"Severity ({sym})", options=["Mild", "Moderate", "Severe"], index=sev_idx, key=f"sym_sev_{idx}")
                dur = st.text_input(f"Duration ({sym})", value=existing_s.get("duration") or "", placeholder="e.g. 2 days", key=f"sym_dur_{idx}")
                onset = st.text_input(f"Onset ({sym})", value=existing_s.get("onset") or "", placeholder="e.g. Gradual / Sudden", key=f"sym_onset_{idx}")
                prog_opts = ["Unknown", "Stable", "Improving", "Worsening", "Worsening rapidly"]
                p_val = existing_s.get("progression") or "Unknown"
                prog = st.selectbox(f"Progression ({sym})", options=prog_opts, index=prog_opts.index(p_val) if p_val in prog_opts else 0, key=f"sym_prog_{idx}")
                selected_symptoms.append({
                    "symptom_name": sym,
                    "severity": sev,
                    "duration": dur,
                    "onset": onset,
                    "progression": prog,
                    "time_started": onset or "Recent",
                })

    st.markdown("<div style='margin-top: 2rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 7. SAVE & INVALIDATE OUTDATED ASSESSMENTS
    # -------------------------------------------------------------------------
    if st.button("SAVE AND CONTINUE TO RISK ANALYSIS →", key="save_patient_data_btn", type="primary", use_container_width=True):
        if not p_name.strip():
            st.error("Patient Name is required.")
        else:
            allergies_payload = []
            if med_allergies.strip():
                for a in med_allergies.split(","):
                    if a.strip():
                        allergies_payload.append({"name": a.strip(), "type": "Medicine", "severity": "Major"})
            if food_allergies.strip():
                for fa in food_allergies.split(","):
                    if fa.strip():
                        allergies_payload.append({"name": fa.strip(), "type": "Food", "severity": "Moderate"})

            cleaned_meds = [m for m in st.session_state.med_list_state if m.get("medicine_name", "").strip()]
            cleaned_foods = [f for f in st.session_state.food_list_state if f.get("food_name", "").strip()]

            patient_info = {
                "name": p_name.strip(),
                "age": int(p_age),
                "gender": p_gender,
                "weight": float(p_weight),
                "height": float(p_height),
                "blood_group": p_blood,
                "kidney_condition": kidney_cond,
                "liver_condition": liver_cond,
                "pregnancy_status": preg_status,
                "lab_notes": lab_notes.strip(),
                "alcohol_use": alcohol_use,
                "smoking_status": smoking_status,
                "supplements": supplements.strip(),
            }

            save_complete_patient_data(
                user_id=user_id,
                patient_info=patient_info,
                conditions=selected_conditions,
                allergies=allergies_payload,
                medications=cleaned_meds,
                foods=cleaned_foods,
                symptoms=selected_symptoms,
            )

            # Refresh bundle and mark session assessments as needing reassessment
            st.session_state.patient_bundle = get_patient_bundle(user_id)
            st.session_state.current_patient = st.session_state.patient_bundle.get("patient")
            st.session_state.patient_dirty = False
            st.session_state.last_interaction_data = None
            st.session_state.last_clinical_assessment = None
            st.session_state.risk_analyzed = False

            st.success("Information saved. Previous assessments marked outdated for fresh analysis.")
            st.session_state.process_step = 2
            st.session_state.current_page = "process"
            st.rerun()
