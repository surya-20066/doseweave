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
    add_medication,
    archive_medication_for_user,
    update_patient_routine,
)
from services.clinical_knowledge_service import clinical_knowledge_service
from services.intake_validation_service import validate_medicine_text_input
from services.medicine_service import medicine_service
from utils.constants import (
    CHRONIC_CONDITIONS, FOOD_CATEGORIES, SYSTEM_SYMPTOMS
)
from utils.helpers import calculate_bmi
from components.header import render_header
from utils.ui_feedback import flash_feedback, consume_feedback, fragment_rerun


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
    # 2. MEDICAL HISTORY, ORGAN FUNCTION & SPECIAL POPULATIONS (Fast Fragment)
    # -------------------------------------------------------------------------
    def _med_history_body():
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
        st.session_state["_pi_conditions"] = selected_conditions
        st.session_state["_pi_organs"] = (kidney_cond, liver_cond, preg_status, lab_notes)

    if hasattr(st, "fragment"):
        st.fragment(_med_history_body)()
    else:
        _med_history_body()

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
    # 4. MULTI-MEDICINE INTAKE & RECOGNITION (Moved from AI Reminder)
    # -------------------------------------------------------------------------
    patient_id = patient["id"] if patient else None
    if st.session_state.get("patient_dirty", False) or (patient and not st.session_state.med_list_state and existing_meds):
        st.session_state.med_list_state = list(existing_meds)

    def _add_intake_med(payload: dict):
        if patient_id:
            add_medication(patient_id, payload)
            refreshed = get_patient_bundle(user_id)
            st.session_state.patient_bundle = refreshed
            st.session_state.med_list_state = list(refreshed.get("medications") or [])
            st.session_state.patient_dirty = False
        else:
            st.session_state.med_list_state.append(payload)
            st.session_state.patient_dirty = True
        st.session_state.last_interaction_data = None
        st.session_state.last_clinical_assessment = None
        st.session_state.force_regenerate_schedule = True
        st.session_state.pop("_proposed_sched_sig", None)

    st.markdown("### 💊 4. Multi-Medicine Intake & Recognition")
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
            hits = []
            st.caption("Type a medicine name above to search and add it to your schedule.")

        if hits:
            st.caption(f"Found {len(hits)} matching medicine(s):")
            for idx_h, h in enumerate(hits):
                st_tag = h.get("mapping_status", "VERIFIED_MATCH")
                with st.expander(f"💊 {h['drug_name']} ({h.get('generic_name') or 'N/A'})"):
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
                            _add_intake_med({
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
                            flash_feedback(f"Added {h['drug_name']} to your active regimen!", icon="💊", scope_key="pi_meds")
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
                                _add_intake_med({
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
                                flash_feedback(f"Added {c_name} from scan to your active regimen!", icon="💊", scope_key="pi_meds")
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
                                _add_intake_med({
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
                                flash_feedback(f"Added {e_name} from prescription to your active regimen!", icon="💊", scope_key="pi_meds")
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
                _add_intake_med({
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
                flash_feedback(f"Added {m_name.strip()} to your active regimen!", icon="💊", scope_key="pi_meds")
                st.rerun()

    # Unified Multi-Medicine Review & Active Medications List
    review_meds = st.session_state.med_list_state
    st.markdown("---")
    consume_feedback(scope_key="pi_meds", inline=True, toast=True)
    st.markdown(f"##### 📋 Multi-Medicine Review ({len(review_meds)} logged)")
    for idx_rv, m in enumerate(review_meds):
        c_m1, c_m2, c_m3 = st.columns([3, 2, 1])
        with c_m1:
            st.markdown(f"**{m['medicine_name']}** ({m.get('strength') or 'Strength unspecified'}) • `{m.get('frequency') or 'Frequency unspecified'}`")
            st.caption(f"RxCUI: `{m.get('rxcui') or 'Unmapped'}` | Status: `{m.get('verification_status', 'Unverified')}` | Intake: {m.get('intake_method', 'Manual')}")
        with c_m2:
            st.caption(f"Dose: {m.get('prescribed_dosage') or 'Unspecified'} | Food: {m.get('food_timing', 'Independent')}")
        with c_m3:
            if st.button("🗑️ Archive", key=f"del_med_{m.get('id', idx_rv)}_{idx_rv}"):
                removed_name = m.get("medicine_name", "medication")
                if m.get("id") and patient_id:
                    archive_medication_for_user(m["id"], user_id)
                    refreshed = get_patient_bundle(user_id)
                    st.session_state.patient_bundle = refreshed
                    st.session_state.med_list_state = list(refreshed.get("medications") or [])
                    st.session_state.patient_dirty = False
                else:
                    st.session_state.med_list_state.pop(idx_rv)
                    st.session_state.patient_dirty = True
                st.session_state.last_interaction_data = None
                st.session_state.last_clinical_assessment = None
                st.session_state.force_regenerate_schedule = True
                st.session_state.pop("_proposed_sched_sig", None)
                flash_feedback(f"Archived {removed_name}.", level="info", icon="🗑️", scope_key="pi_meds")
                st.rerun()

    # Patient Routine & Anchors Editor (Fast Partial Fragment)
    if patient_id:
        st.markdown("<div style='margin-top: 1.25rem;'></div>", unsafe_allow_html=True)
        def _routine_anchors_body():
            with st.expander("⚙️ Patient Daily Routine & Meal Anchors (Harmonizes Dosing Times)"):
                consume_feedback(scope_key="pi_routine", inline=True, toast=True)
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
                        tz_opts = ["UTC", "Asia/Kolkata", "America/New_York", "Europe/London"]
                        cur_tz = patient.get("timezone") or "Asia/Kolkata"
                        tz = st.selectbox("Time Zone", tz_opts, index=tz_opts.index(cur_tz) if cur_tz in tz_opts else 1)

                    r_sub = st.form_submit_button("SAVE ROUTINE ANCHORS", type="primary")
                    if r_sub:
                        update_patient_routine(
                            patient_id=patient_id,
                            wakeup_time=w_time.strip(),
                            bedtime=b_time.strip(),
                            breakfast_time=bf_time.strip(),
                            lunch_time=lu_time.strip(),
                            dinner_time=dn_time.strip(),
                            timezone=tz,
                        )
                        patient.update({
                            "wakeup_time": w_time.strip(),
                            "bedtime": b_time.strip(),
                            "breakfast_time": bf_time.strip(),
                            "lunch_time": lu_time.strip(),
                            "dinner_time": dn_time.strip(),
                            "timezone": tz,
                        })
                        st.session_state.patient_dirty = True
                        st.session_state.force_regenerate_schedule = True
                        st.session_state.pop("_proposed_sched_sig", None)
                        flash_feedback("Routine anchors saved! Schedule will align with your updated meal and sleep times.", icon="⏱️", scope_key="pi_routine")
                        fragment_rerun()

        if hasattr(st, "fragment"):
            st.fragment(_routine_anchors_body)()
        else:
            _routine_anchors_body()

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 5. FOOD & LIFESTYLE INFORMATION (Fast Partial Fragment)
    # -------------------------------------------------------------------------
    def _food_lifestyle_body():
        consume_feedback(scope_key="pi_food", inline=True, toast=True)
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
        st.session_state["_pi_lifestyle"] = (alcohol_use, smoking_status, supplements)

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
                        flash_feedback(f"Removed dietary item #{idx + 1}.", level="info", icon="🗑️", scope_key="pi_food")
                        fragment_rerun()

        if st.button("➕ Add Food / Drink Item", key="add_food_row_btn"):
            st.session_state.food_list_state.append({
                "food_name": "",
                "category": "General Food",
                "quantity": "",
                "time_consumed": "Lunch",
                "relationship_to_med": "With Medicine",
            })
            fragment_rerun()

    if hasattr(st, "fragment"):
        st.fragment(_food_lifestyle_body)()
    else:
        _food_lifestyle_body()

    st.markdown("<div style='margin-top: 1.5rem;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 6. SYMPTOMS (Detailed Clinical Intake — Fast Partial Fragment)
    # -------------------------------------------------------------------------
    def _symptoms_body():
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
        st.session_state["_pi_symptoms"] = selected_symptoms

    if hasattr(st, "fragment"):
        st.fragment(_symptoms_body)()
    else:
        _symptoms_body()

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
            frag_conds = st.session_state.get("_pi_conditions", [])
            frag_kid, frag_liv, frag_preg, frag_lab = st.session_state.get(
                "_pi_organs", ("Unknown", "Unknown", "Not applicable", "")
            )
            frag_alc, frag_smk, frag_sup = st.session_state.get(
                "_pi_lifestyle", ("Unknown", "Unknown", "")
            )
            frag_syms = st.session_state.get("_pi_symptoms", [])

            patient_info = {
                "name": p_name.strip(),
                "age": int(p_age),
                "gender": p_gender,
                "weight": float(p_weight),
                "height": float(p_height),
                "blood_group": p_blood,
                "kidney_condition": frag_kid,
                "liver_condition": frag_liv,
                "pregnancy_status": frag_preg,
                "lab_notes": frag_lab.strip(),
                "alcohol_use": frag_alc,
                "smoking_status": frag_smk,
                "supplements": frag_sup.strip(),
            }

            save_complete_patient_data(
                user_id=user_id,
                patient_info=patient_info,
                conditions=frag_conds,
                allergies=allergies_payload,
                medications=cleaned_meds,
                foods=cleaned_foods,
                symptoms=frag_syms,
            )

            # Refresh bundle and mark session assessments as needing reassessment
            st.session_state.patient_bundle = get_patient_bundle(user_id)
            st.session_state.current_patient = st.session_state.patient_bundle.get("patient")
            st.session_state.patient_dirty = False
            st.session_state.last_interaction_data = None
            st.session_state.last_clinical_assessment = None
            st.session_state.last_assessment_input_sig = None
            st.session_state.pop("_proposed_sched_sig", None)
            st.session_state.risk_analyzed = False

            flash_feedback("Patient details & medications saved! Running fresh risk check...", icon="✅", scope_key="global")
            st.session_state.process_step = 2
            st.session_state.current_page = "process"
            st.rerun()
