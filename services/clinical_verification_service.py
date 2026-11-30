"""
DoseWeave - Independent Clinical Verification Engine
Operates independently of the ML model and Gemini AI.
Uses verified datasets (RxNorm, DDInter 2.0, DailyMed, SIDER, FAERS) via
ClinicalKnowledgeService and curated pharmacology rules to perform:
- Medicine identity verification
- All n(n-1)/2 unique drug-drug interaction checks
- Drug-disease & organ-function contraindication/precaution analysis
- Drug-food & lifestyle interaction analysis
- Drug-allergy & cross-reactivity analysis
- Dosage & administration evaluation
- Therapeutic duplication detection
- Side-effect comparison (SIDER + DailyMed + FAERS)
- Intelligent symptom assessment (avoiding false-positive emergencies on mild symptoms)
- Dynamic Overall Clinical Concern classification & 15-section Detailed Clinical Analysis (A-O)
"""

import re
import math
import datetime
from typing import Dict, Any, List, Optional, Tuple
from services.clinical_knowledge_service import clinical_knowledge_service
from services.interaction_service import interaction_service
from utils.constants import EMERGENCY_SYMPTOMS
from utils.helpers import calculate_bmi


# Common synonym map for DDInter lookup when user enters US/common name
_DRUG_SYNONYMS = {
    "aspirin": "acetylsalicylic acid",
    "acetaminophen": "paracetamol",
    "tylenol": "paracetamol",
    "advil": "ibuprofen",
    "motrin": "ibuprofen",
    "aleve": "naproxen",
    "coumadin": "warfarin",
    "glucophage": "metformin",
    "lipitor": "atorvastatin",
    "zocor": "simvastatin",
    "norvasc": "amlodipine",
    "prinivil": "lisinopril",
    "zestril": "lisinopril",
    "lasix": "furosemide",
    "prilosec": "omeprazole",
    "synthroid": "levothyroxine",
    "plavix": "clopidogrel",
}

# Concern levels
CONCERN_LOW = "Low concern"
CONCERN_MODERATE = "Moderate concern"
CONCERN_HIGH = "High concern"
CONCERN_CRITICAL = "Critical warning"
CONCERN_INSUFFICIENT = "Insufficient information"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()


def _extract_relevant_excerpt(text: str, keywords: List[str], max_len: int = 380) -> str:
    """Extracts a concise excerpt from DailyMed label text matching any keyword."""
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    matched = [s.strip() for s in sentences if any(k in s.lower() for k in keywords) and len(s.strip()) > 10]
    if matched:
        joined = " ".join(matched[:2])
        return joined[:max_len] + ("..." if len(joined) > max_len else "")
    return ""


class ClinicalVerificationService:
    """Independent, evidence-grounded clinical verification engine."""

    def verify_medications(self, medications: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
        """
        Verifies each active medication against RxNorm, DailyMed, SIDER, and FAERS.
        Returns (verified_med_profiles, unresolved_notes).
        """
        verified = []
        unresolved = []
        for idx, med in enumerate(medications or []):
            if not isinstance(med, dict):
                continue
            raw_name = (med.get("medicine_name") or "").strip()
            if not raw_name:
                continue

            # Check synonym if needed for knowledge lookup
            syn = _DRUG_SYNONYMS.get(_norm(raw_name), raw_name)
            profile = clinical_knowledge_service.get_medicine_profile(raw_name)
            ident = profile["identity"]

            if ident["mapping_status"] in ("UNMAPPED", "UNAVAILABLE") and syn != raw_name:
                syn_profile = clinical_knowledge_service.get_medicine_profile(syn)
                if syn_profile["identity"]["mapping_status"] in ("EXACT", "INGREDIENT_MATCH"):
                    profile = syn_profile
                    ident = profile["identity"]
                    ident["input_name"] = raw_name

            status = ident.get("mapping_status", "UNMAPPED")
            if status == "UNMAPPED":
                unresolved.append(f"Unrecognized medicine '{raw_name}': not found in RxNorm/Drug Master. Interaction and label checks for this item are incomplete.")
            elif status == "AMBIGUOUS":
                cands = ", ".join(ident.get("candidates", [])[:3])
                unresolved.append(f"Ambiguous medicine '{raw_name}': multiple possible matches ({cands or 'none'}). Verify exact product/strength.")
            elif status == "UNAVAILABLE":
                unresolved.append(f"Clinical knowledge index unavailable while verifying '{raw_name}'.")

            verified.append({
                "index": idx,
                "input_name": raw_name,
                "brand_name": med.get("brand_name") or raw_name,
                "generic_name": med.get("generic_name") or ident.get("generic_name") or raw_name,
                "canonical_name": ident.get("canonical_name") or raw_name,
                "active_ingredient": med.get("active_ingredient") or ident.get("generic_name") or raw_name,
                "rxcui": med.get("rxcui") or ident.get("rxcui"),
                "term_type": ident.get("term_type"),
                "verification_status": status,
                "candidates": ident.get("candidates", []),
                "strength": (med.get("strength") or "").strip(),
                "prescribed_dosage": (med.get("prescribed_dosage") or "").strip(),
                "actual_dosage": (med.get("actual_dosage") or "").strip(),
                "frequency": (med.get("frequency") or "").strip(),
                "route": (med.get("route") or "Oral").strip(),
                "duration": (med.get("duration") or "").strip(),
                "start_date": (med.get("start_date") or "").strip(),
                "food_timing": (med.get("food_timing") or "").strip(),
                "reason": (med.get("reason") or "").strip(),
                "relationship": (med.get("relationship") or "Prescribed").strip(),
                "dailymed": profile["dailymed"],
                "sider": profile["sider"],
                "faers": profile["faers"],
                "raw_record": med,
            })

        return verified, unresolved

    def check_drug_drug_pairs(self, verified_meds: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
        """
        Evaluates all n(n-1)/2 unique pairs of confirmed medicines against DDInter 2.0
        and curated pharmacology rules. Never evaluates duplicate or reversed pairs.
        """
        results = []
        unresolved = []
        n = len(verified_meds)

        for i in range(n):
            for j in range(i + 1, n):
                m1 = verified_meds[i]
                m2 = verified_meds[j]
                name1 = m1["input_name"]
                name2 = m2["input_name"]

                # If either is unmapped, note that DDInter coverage is uncertain
                if m1["verification_status"] in ("UNMAPPED", "UNAVAILABLE") or m2["verification_status"] in ("UNMAPPED", "UNAVAILABLE"):
                    unresolved.append(f"Pair ({name1} + {name2}): one or both medicines are unmapped; absence of interaction cannot be assumed.")

                # Candidate lookup names (input, generic, synonym)
                names_a = list({x for x in [m1["input_name"], m1["generic_name"], m1["canonical_name"], _DRUG_SYNONYMS.get(_norm(m1["input_name"]), "")] if x})
                names_b = list({x for x in [m2["input_name"], m2["generic_name"], m2["canonical_name"], _DRUG_SYNONYMS.get(_norm(m2["input_name"]), "")] if x})

                dd_hit = None
                for na in names_a:
                    for nb in names_b:
                        dd_hit = clinical_knowledge_service.get_drug_drug_interaction(na, nb)
                        if dd_hit:
                            break
                    if dd_hit:
                        break

                # Also check curated pharmacology rules (provides mechanism & management)
                curated_hits = interaction_service.check_drug_drug([m1["raw_record"], m2["raw_record"]])
                curated = curated_hits[0] if curated_hits else None

                if dd_hit or curated:
                    severity = (dd_hit or {}).get("severity") or (curated or {}).get("severity") or "Moderate"
                    desc = (curated or {}).get("description") or f"Documented {severity.lower()} interaction between {name1} and {name2} in DDInter 2.0."
                    mechanism = (curated or {}).get("mechanism") or "Pharmacokinetic or pharmacodynamic interaction documented in DDInter 2.0."
                    management = (curated or {}).get("management") or "Review concurrent use with a prescribing clinician or pharmacist; monitor for clinical toxicity or altered efficacy."
                    sources = []
                    if dd_hit:
                        sources.append(f"DDInter 2.0 ({dd_hit.get('ddinter_id_a', '')} / {dd_hit.get('ddinter_id_b', '')})")
                    if curated:
                        sources.append(curated.get("evidence", "Curated Clinical Reference"))

                    results.append({
                        "medicine_1": name1,
                        "medicine_2": name2,
                        "severity": severity,
                        "description": desc,
                        "mechanism": mechanism,
                        "consequences": desc,
                        "management": management,
                        "source": "; ".join(sources),
                        "verification_status": "Documented Interaction",
                    })
                else:
                    # Record explicitly as not found in checked sources (not guaranteed safe)
                    results.append({
                        "medicine_1": name1,
                        "medicine_2": name2,
                        "severity": "None Documented",
                        "description": "No interaction record found in DDInter 2.0 or curated reference.",
                        "mechanism": "N/A",
                        "consequences": "None documented in checked datasets.",
                        "management": "Absence of a database record does not guarantee safety; verify with a pharmacist if uncertain.",
                        "source": "DDInter 2.0 & Curated Reference",
                        "verification_status": "Unresolved (Unmapped)" if (m1["verification_status"] == "UNMAPPED" or m2["verification_status"] == "UNMAPPED") else "Not Documented in Checked Sources",
                    })

        return results, unresolved

    def check_drug_disease(self, verified_meds: List[Dict[str, Any]], patient: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Checks conditions, kidney/liver status, pregnancy/breastfeeding against curated rules & DailyMed."""
        findings = []
        conditions = list(patient.get("conditions") or [])
        if patient.get("kidney_condition") and str(patient["kidney_condition"]).lower() not in ("none", "no", "unknown", ""):
            conditions.append(f"Kidney Condition: {patient['kidney_condition']}")
        if patient.get("liver_condition") and str(patient["liver_condition"]).lower() not in ("none", "no", "unknown", ""):
            conditions.append(f"Liver Condition: {patient['liver_condition']}")
        if patient.get("pregnancy_status") and str(patient["pregnancy_status"]).lower() not in ("none", "no", "not applicable", "unknown", ""):
            conditions.append(f"Pregnancy/Breastfeeding: {patient['pregnancy_status']}")

        if not conditions or not verified_meds:
            return findings

        # 1. Curated rules
        raw_meds = [m["raw_record"] for m in verified_meds]
        curated = interaction_service.check_disease_contraindications(raw_meds, conditions)
        for c in curated:
            findings.append({
                "condition": c["item2"],
                "medicine": c["item1"],
                "severity": c["severity"],
                "finding_type": "Contraindication / Precaution",
                "details": c["description"],
                "source": c["evidence"],
            })

        # 2. DailyMed contraindications / warnings / special populations
        for vm in verified_meds:
            secs = vm.get("dailymed", {}).get("sections", {})
            if not secs:
                continue
            label_src = vm["dailymed"].get("source", "DailyMed")
            for cond in conditions:
                cond_tokens = [t for t in _norm(cond).split() if len(t) >= 4 and t not in ("condition", "disease", "chronic", "status")]
                if not cond_tokens:
                    continue
                for sec_key in ("contraindications", "warnings", "warnings_and_precautions", "precautions", "pregnancy"):
                    txt = secs.get(sec_key, "")
                    excerpt = _extract_relevant_excerpt(txt, cond_tokens)
                    if excerpt:
                        # Avoid duplicating if identical medicine+condition already added from curated
                        already = any(f["medicine"] == vm["input_name"] and _norm(f["condition"]) == _norm(cond) for f in findings)
                        if not already:
                            findings.append({
                                "condition": cond,
                                "medicine": vm["input_name"],
                                "severity": "Major" if sec_key == "contraindications" else "Moderate",
                                "finding_type": sec_key.replace("_", " ").title(),
                                "details": excerpt,
                                "source": label_src,
                            })
                        break

        return findings

    def check_allergies(self, verified_meds: List[Dict[str, Any]], allergies: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Checks medicine ingredients against recorded allergies and cross-reactivity."""
        findings = []
        unresolved = []
        if not allergies:
            return findings, unresolved

        raw_meds = [m["raw_record"] for m in verified_meds]
        curated = interaction_service.check_allergies(raw_meds, allergies)
        for a in curated:
            findings.append({
                "allergen": a["item2"],
                "medicine": a["item1"],
                "severity": a["severity"],
                "alert_type": a["type"],
                "details": a["description"],
                "source": a["evidence"],
                "verification_status": "Confirmed Match",
            })

        for vm in verified_meds:
            if vm["verification_status"] == "UNMAPPED":
                unresolved.append(f"Allergy screening for '{vm['input_name']}' is incomplete because its active ingredients could not be mapped in RxNorm.")

        return findings, unresolved

    def check_drug_food_lifestyle(
        self,
        verified_meds: List[Dict[str, Any]],
        foods: List[Dict[str, Any]],
        patient: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Analyzes food entries, alcohol, smoking, supplements, and DailyMed food instructions."""
        findings = []
        augmented_foods = list(foods or [])

        alc = str(patient.get("alcohol_use", "")).strip()
        if alc and alc.lower() not in ("none", "no", "never", "unknown", ""):
            augmented_foods.append({"food_name": f"Alcohol ({alc})", "category": "Alcohol", "relationship_to_med": "Lifestyle"})

        supps = str(patient.get("supplements", "")).strip()
        if supps:
            augmented_foods.append({"food_name": supps, "category": "Herbal / Dietary Supplement", "relationship_to_med": "Concurrent"})

        raw_meds = [m["raw_record"] for m in verified_meds]
        curated_df = interaction_service.check_drug_food(raw_meds, augmented_foods)
        for df in curated_df:
            findings.append({
                "medicine": df["item1"],
                "substance": df["item2"],
                "severity": df["severity"],
                "details": df["description"],
                "source": df["evidence"],
            })

        # DailyMed food / meal administration instructions
        for vm in verified_meds:
            secs = vm.get("dailymed", {}).get("sections", {})
            for sec_key in ("dosage_administration", "patient_information", "drug_interactions"):
                excerpt = _extract_relevant_excerpt(secs.get(sec_key, ""), ["food", "meal", "empty stomach", "grapefruit", "alcohol", "milk"])
                if excerpt:
                    findings.append({
                        "medicine": vm["input_name"],
                        "substance": "Label Food/Administration Guidance",
                        "severity": "Info",
                        "details": excerpt,
                        "source": vm["dailymed"].get("source", "DailyMed"),
                    })
                    break

        return findings

    def check_dosage_and_administration(self, verified_meds: List[Dict[str, Any]], patient: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Evaluates dosage completeness, prescribed vs actual discrepancies, and organ/age precautions."""
        findings = []
        unresolved = []
        age = patient.get("age")
        has_renal = bool(patient.get("kidney_condition") and str(patient["kidney_condition"]).lower() not in ("none", "no", "unknown", "")) or any("kidney" in str(c).lower() or "renal" in str(c).lower() for c in (patient.get("conditions") or []))
        has_hepatic = bool(patient.get("liver_condition") and str(patient["liver_condition"]).lower() not in ("none", "no", "unknown", "")) or any("liver" in str(c).lower() or "hepatic" in str(c).lower() for c in (patient.get("conditions") or []))

        for vm in verified_meds:
            p_dose = vm["prescribed_dosage"]
            a_dose = vm["actual_dosage"]
            freq = vm["frequency"]
            strength = vm["strength"]
            concerns = []
            missing_fields = []

            if not strength:
                missing_fields.append("strength")
            if not p_dose:
                missing_fields.append("prescribed dosage")
            if not freq:
                missing_fields.append("frequency")

            if missing_fields:
                unresolved.append(f"Medicine '{vm['input_name']}' is missing: {', '.join(missing_fields)}.")

            if p_dose and a_dose and p_dose.lower() != a_dose.lower():
                concerns.append(f"Reported taken dosage ('{a_dose}') differs from prescribed dosage ('{p_dose}'). Verify with prescriber before any change.")

            if has_renal:
                concerns.append("Renal impairment noted: verify whether renal dose adjustment is required per prescribing label.")
            if has_hepatic:
                concerns.append("Hepatic condition noted: verify hepatic clearance precautions per prescribing label.")
            if age is not None and (int(age) >= 75 or int(age) < 18):
                concerns.append(f"Age ({age}y) warrants verification of age-appropriate dosing.")

            dm_dosage = vm.get("dailymed", {}).get("sections", {}).get("dosage_administration", "")
            dm_excerpt = dm_dosage[:350] + ("..." if len(dm_dosage) > 350 else "") if dm_dosage else "DailyMed dosage section not available for this entry."

            findings.append({
                "medicine": vm["input_name"],
                "strength": strength or "Not specified",
                "prescribed_dosage": p_dose or "Not specified",
                "actual_dosage": a_dose or "Not specified",
                "frequency": freq or "Not specified",
                "route": vm["route"] or "Oral",
                "food_timing": vm["food_timing"] or "Not specified",
                "label_guidance": dm_excerpt,
                "concerns": concerns,
                "missing_fields": missing_fields,
            })

        return findings, unresolved

    def check_therapeutic_duplication(self, verified_meds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Detects duplicate active ingredients / RxCUIs without assuming intentional therapy is an error."""
        dups = []
        seen: Dict[str, str] = {}
        for vm in verified_meds:
            raw_norm = _norm(vm["input_name"])
            gen_norm = _norm(vm.get("generic_name") or "")
            canonical_ing = _DRUG_SYNONYMS.get(gen_norm) or _DRUG_SYNONYMS.get(raw_norm) or gen_norm or raw_norm
            key = canonical_ing or vm.get("rxcui")
            if not key:
                continue
            if key in seen:
                dups.append({
                    "medicine_1": seen[key],
                    "medicine_2": vm["input_name"],
                    "shared_ingredient": canonical_ing,
                    "severity": "Moderate",
                    "description": f"Both entries share active ingredient ({canonical_ing}). Confirm whether both are intentionally prescribed.",
                    "source": "RxNorm Canonical Identity Check",
                })
            else:
                seen[key] = vm["input_name"]
        return dups

    def check_side_effects(self, verified_meds: List[Dict[str, Any]], symptoms: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Compares SIDER/DailyMed/FAERS side effects with patient-reported symptoms."""
        comparisons = []
        sym_names = [s.get("symptom_name", "") for s in (symptoms or []) if s.get("symptom_name")]
        for vm in verified_meds:
            sider_list = vm.get("sider", {}).get("side_effects", [])
            faers_list = vm.get("faers", {}).get("signals", [])
            dm_adv = vm.get("dailymed", {}).get("sections", {}).get("adverse_reactions", "")

            possible_matches = []
            for sym in sym_names:
                sn = _norm(sym)
                if not sn:
                    continue
                if any(sn in _norm(se) or _norm(se) in sn for se in sider_list):
                    possible_matches.append(f"{sym} (listed in SIDER)")
                elif dm_adv and sn in dm_adv.lower():
                    possible_matches.append(f"{sym} (mentioned in DailyMed Adverse Reactions)")

            comparisons.append({
                "medicine": vm["input_name"],
                "sider_common_effects": sider_list[:15],
                "faers_top_signals": faers_list[:6],
                "dailymed_adverse_excerpt": dm_adv[:400] + ("..." if len(dm_adv) > 400 else "") if dm_adv else "",
                "possible_symptom_associations": possible_matches,
                "note": "Possible associations do not prove causation; clinical evaluation is required to determine cause.",
            })
        return comparisons

    def assess_symptoms(
        self,
        symptoms: List[Dict[str, Any]],
        patient: Dict[str, Any],
        verified_meds: List[Dict[str, Any]],
        side_effect_comparisons: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Intelligent symptom triage that avoids classifying mild/ordinary symptoms as emergencies,
        while strictly escalating genuine red-flag symptoms.
        Categories:
        - Lower concern
        - Monitoring required
        - Medical review required
        - Urgent medical attention
        - Potential emergency
        - Insufficient information
        """
        symptoms = [s for s in (symptoms or []) if s and s.get("symptom_name")]
        if not symptoms:
            return {
                "category": "Lower concern",
                "emergency_detected": False,
                "emergency_symptoms": [],
                "assessed_symptoms": [],
                "follow_up_questions": [],
                "summary": "No active symptoms reported.",
            }

        assessed = []
        emergency_flags = []
        follow_ups = []
        highest_rank = 0  # 0=Lower, 1=Monitoring, 2=Review, 3=Urgent, 4=Emergency

        for s in symptoms:
            name = s.get("symptom_name", "").strip()
            sev = (s.get("severity") or "").strip() or "Unspecified"
            dur = (s.get("duration") or "").strip()
            onset = (s.get("onset") or "").strip()
            prog = (s.get("progression") or "").strip()
            assoc = (s.get("associated_symptoms") or "").strip()

            is_red_flag = name in EMERGENCY_SYMPTOMS or any(
                k in name.lower() for k in ("chest pain", "difficulty breathing", "shortness of breath", "loss of consciousness", "seizure", "anaphylaxis", "severe swelling")
            )

            # Check possible medication association from SIDER/DailyMed
            med_assocs = []
            for comp in side_effect_comparisons:
                for m in comp.get("possible_symptom_associations", []):
                    if name.lower() in m.lower():
                        med_assocs.append(comp["medicine"])

            if is_red_flag:
                cat = "Potential emergency"
                rank = 4
                emergency_flags.append(f"{name} ({sev})")
                next_action = "Seek immediate emergency medical attention (call local emergency services)."
            elif sev == "Severe" or prog.lower() in ("worsening rapidly", "worsening"):
                cat = "Urgent medical attention" if sev == "Severe" else "Medical review required"
                rank = 3 if sev == "Severe" else 2
                next_action = "Contact a healthcare professional promptly for evaluation."
            elif sev == "Moderate":
                cat = "Medical review required" if (med_assocs or len(symptoms) >= 3) else "Monitoring required"
                rank = 2 if (med_assocs or len(symptoms) >= 3) else 1
                next_action = "Monitor progression and discuss with your doctor or pharmacist if persistent."
            elif sev == "Mild":
                cat = "Monitoring required" if med_assocs else "Lower concern"
                rank = 1 if med_assocs else 0
                next_action = "Monitor symptom duration; consult a pharmacist/doctor if it persists or worsens."
            else:
                cat = "Insufficient information"
                rank = max(highest_rank, 1)
                next_action = "Provide symptom severity, duration, and onset for a complete assessment."

            if not dur or not onset:
                follow_ups.append(f"For '{name}': when did it start (onset), how long has it lasted, and is it improving or worsening?")

            highest_rank = max(highest_rank, rank)
            assessed.append({
                "symptom": name,
                "severity": sev,
                "duration": dur or "Not specified",
                "frequency": s.get("frequency") or "Not specified",
                "onset": onset or "Not specified",
                "progression": prog or "Not specified",
                "associated_symptoms": assoc or "None noted",
                "possible_medication_associations": med_assocs,
                "assessment_category": cat,
                "next_action": next_action,
            })

        rank_to_cat = {
            0: "Lower concern",
            1: "Monitoring required",
            2: "Medical review required",
            3: "Urgent medical attention",
            4: "Potential emergency",
        }
        overall_sym_cat = rank_to_cat.get(highest_rank, "Monitoring required")
        if all(s["severity"] == "Unspecified" for s in assessed) and not emergency_flags:
            overall_sym_cat = "Insufficient information"

        return {
            "category": overall_sym_cat,
            "emergency_detected": len(emergency_flags) > 0,
            "emergency_symptoms": emergency_flags,
            "assessed_symptoms": assessed,
            "follow_up_questions": follow_ups,
            "summary": f"{len(assessed)} symptom(s) evaluated; highest triage level: {overall_sym_cat}.",
        }

    def run_full_clinical_assessment(
        self,
        patient: Dict[str, Any],
        medications: List[Dict[str, Any]],
        foods: List[Dict[str, Any]],
        symptoms: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Executes complete independent clinical verification + non-circular ML prediction
        and synthesizes the 15-section (A-O) Detailed Clinical Analysis.
        """
        patient = patient or {}
        medications = [m for m in (medications or []) if m]
        foods = [f for f in (foods or []) if f]
        symptoms = [s for s in (symptoms or []) if s]

        # 1. Verify medicines against RxNorm, DailyMed, SIDER, FAERS
        verified_meds, med_unresolved = self.verify_medications(medications)

        # 2. All n(n-1)/2 drug-drug pairs
        dd_pairs, dd_unresolved = self.check_drug_drug_pairs(verified_meds)
        documented_dd = [p for p in dd_pairs if p["severity"] in ("Major", "Moderate", "Minor")]

        # 3. Drug-disease, Allergies, Food/Lifestyle, Dosage, Duplication, Side effects
        disease_findings = self.check_drug_disease(verified_meds, patient)
        allergy_findings, alg_unresolved = self.check_allergies(verified_meds, patient.get("allergies") or [])
        food_findings = self.check_drug_food_lifestyle(verified_meds, foods, patient)
        dosage_findings, dose_unresolved = self.check_dosage_and_administration(verified_meds, patient)
        duplications = self.check_therapeutic_duplication(verified_meds)
        side_effect_comps = self.check_side_effects(verified_meds, symptoms)

        # 4. Intelligent Symptom Assessment
        symptom_assessment = self.assess_symptoms(symptoms, patient, verified_meds, side_effect_comps)

        # 5. Build interaction_data summary for ML feature extraction
        major_dd = [p for p in documented_dd if p["severity"] == "Major"]
        mod_dd = [p for p in documented_dd if p["severity"] == "Moderate"]
        major_food = [f for f in food_findings if f["severity"] == "Major"]
        sev_score = min(100.0, (len(major_dd) * 35.0) + (len(mod_dd) * 15.0) + (len(major_food) * 15.0) + (len(allergy_findings) * 35.0))
        interaction_summary = {
            "drug_drug": [{"type": "Drug-Drug", "item1": p["medicine_1"], "item2": p["medicine_2"], "severity": p["severity"], "description": p["description"]} for p in documented_dd],
            "drug_food": [{"type": "Drug-Food", "item1": f["medicine"], "item2": f["substance"], "severity": f["severity"], "description": f["details"]} for f in food_findings if f["severity"] != "Info"],
            "contraindications": [{"type": "Drug-Condition", "item1": d["medicine"], "item2": d["condition"], "severity": d["severity"], "description": d["details"]} for d in disease_findings],
            "allergies": [{"type": "Allergy Alert", "item1": a["medicine"], "item2": a["allergen"], "severity": a["severity"], "description": a["details"]} for a in allergy_findings],
            "duplicates": duplications,
            "interaction_severity_score": sev_score,
        }

        # 6. Run non-circular ML model (explicitly experimental)
        from models.predict import risk_predictor
        ml_result = risk_predictor.predict_risk(
            patient=patient,
            medications=medications,
            foods=foods,
            symptoms=symptoms,
            interaction_data=interaction_summary,
        )

        # 7. Information completeness & unresolved items
        unresolved_all = med_unresolved + dd_unresolved + alg_unresolved + dose_unresolved
        missing_patient_fields = []
        if not patient.get("age"):
            missing_patient_fields.append("Age")
        if not patient.get("weight"):
            missing_patient_fields.append("Weight")
        if not patient.get("conditions"):
            missing_patient_fields.append("Medical conditions (or confirmed absence)")
        if not medications:
            missing_patient_fields.append("Active medications")

        completeness_checks = [
            bool(patient.get("name")),
            bool(patient.get("age")),
            bool(patient.get("weight")),
            bool(patient.get("gender")),
            len(medications) > 0,
            all(bool(m.get("prescribed_dosage")) and bool(m.get("frequency")) for m in medications) if medications else False,
            patient.get("conditions") is not None,
            patient.get("allergies") is not None,
        ]
        completeness_pct = round(sum(1 for c in completeness_checks if c) / len(completeness_checks) * 100.0, 0)

        # 8. Determine Overall Clinical Concern Classification (grounded in verified findings, NOT arbitrary score)
        contributing_factors = []
        if symptom_assessment["emergency_detected"]:
            contributing_factors.append(f"Emergency red-flag symptom(s): {', '.join(symptom_assessment['emergency_symptoms'])}")
        if allergy_findings:
            contributing_factors.append(f"{len(allergy_findings)} documented drug-allergy alert(s)")
        if major_dd:
            contributing_factors.append(f"{len(major_dd)} Major drug-drug interaction(s)")
        if any(d["severity"] == "Major" for d in disease_findings):
            contributing_factors.append("Major drug-condition contraindication/precaution identified")
        if mod_dd:
            contributing_factors.append(f"{len(mod_dd)} Moderate drug-drug interaction(s)")
        if duplications:
            contributing_factors.append(f"{len(duplications)} potential therapeutic duplication(s)")
        if any(d["concerns"] for d in dosage_findings):
            contributing_factors.append("Dosage discrepancy or organ/age dosing precaution noted")
        if symptom_assessment["category"] in ("Urgent medical attention", "Medical review required"):
            contributing_factors.append(f"Symptom triage: {symptom_assessment['category']}")

        if symptom_assessment["emergency_detected"] or allergy_findings:
            overall_concern = CONCERN_CRITICAL
        elif major_dd or any(d["severity"] == "Major" for d in disease_findings) or symptom_assessment["category"] == "Urgent medical attention":
            overall_concern = CONCERN_HIGH
        elif not medications and not patient.get("conditions") and not symptoms:
            overall_concern = CONCERN_INSUFFICIENT
            contributing_factors.append("Insufficient clinical data: no medications, conditions, or symptoms provided.")
        elif mod_dd or duplications or any(d["severity"] == "Moderate" for d in disease_findings) or any(f["severity"] in ("Major", "Moderate") for f in food_findings) or symptom_assessment["category"] in ("Medical review required", "Monitoring required") or any(d["concerns"] for d in dosage_findings):
            overall_concern = CONCERN_MODERATE
        else:
            overall_concern = CONCERN_LOW
            if not contributing_factors:
                contributing_factors.append("No major/moderate interactions, allergies, or severe symptoms identified in checked datasets.")

        risk_scoring = self._compute_dynamic_risk_score(
            patient=patient,
            verified_meds=verified_meds,
            documented_dd=documented_dd,
            disease_findings=disease_findings,
            allergy_findings=allergy_findings,
            food_findings=food_findings,
            dosage_findings=dosage_findings,
            duplications=duplications,
            side_effect_comps=side_effect_comps,
            symptom_assessment=symptom_assessment,
            symptoms=symptoms,
            completeness_pct=completeness_pct,
            unresolved_all=unresolved_all,
            ml_result=ml_result,
        )

        # 9. Personalized, evidence-grounded recommendations (no repetitive generic filler)
        recommendations = self._build_personalized_recommendations(
            overall_concern=overall_concern,
            documented_dd=documented_dd,
            disease_findings=disease_findings,
            allergy_findings=allergy_findings,
            food_findings=food_findings,
            dosage_findings=dosage_findings,
            duplications=duplications,
            symptom_assessment=symptom_assessment,
            unresolved_all=unresolved_all,
        )

        # 10. Scheduling considerations
        scheduling_considerations = []
        for vm in verified_meds:
            if vm["food_timing"]:
                scheduling_considerations.append(f"{vm['input_name']}: Patient-logged food timing is '{vm['food_timing']}'.")
            dm_dose_sec = vm.get("dailymed", {}).get("sections", {}).get("dosage_administration", "")
            food_cue = _extract_relevant_excerpt(dm_dose_sec, ["with food", "with meals", "empty stomach", "before meals", "after meals", "bedtime"])
            if food_cue:
                scheduling_considerations.append(f"{vm['input_name']} (DailyMed): {food_cue}")
        for p in documented_dd:
            scheduling_considerations.append(
                f"Interaction Pair ({p['medicine_1']} + {p['medicine_2']}, {p['severity']}): Requires clinical review before scheduling; do not infer a safe time gap from severity alone."
            )

        # 11. Dataset versions & evidence sources
        ds_meta = clinical_knowledge_service.get_dataset_metadata()
        evidence_sources = []
        for vm in verified_meds:
            ident_src = "RxNorm" if vm["rxcui"] else "Unmapped"
            evidence_sources.append({
                "medicine": vm["input_name"],
                "rxcui": vm["rxcui"] or "Unmapped",
                "rxnorm_status": vm["verification_status"],
                "dailymed_set_id": vm.get("dailymed", {}).get("set_id") or "Not found",
                "sider_terms_count": len(vm.get("sider", {}).get("side_effects", [])),
                "faers_signals_count": len(vm.get("faers", {}).get("signals", [])),
                "retrieved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })

        bmi, bmi_cat = calculate_bmi(patient.get("weight"), patient.get("height"))

        return {
            "assessment_timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "overall_concern": overall_concern,
            "contributing_factors": contributing_factors,
            "completeness_pct": completeness_pct,
            "missing_patient_fields": missing_patient_fields,
            "limitations": [
                "Database checks cover RxNorm, DDInter 2.0, DailyMed, SIDER, and FAERS from the handover package.",
                "Absence of an interaction record in DDInter 2.0 does not guarantee clinical safety.",
                ml_result.get("experimental_notice", "ML model is experimental."),
                "This decision-support report does not replace a licensed physician or pharmacist evaluation.",
            ],
            "verified_medications": verified_meds,
            "interaction_summary": interaction_summary,
            "ml_prediction": ml_result,
            "risk_scoring": risk_scoring,
            "emergency_assessment": {
                "is_emergency": symptom_assessment["emergency_detected"],
                "emergency_symptoms": symptom_assessment["emergency_symptoms"],
            },
            "recommendations": recommendations,
            "detailed_clinical_analysis": {
                "A_patient_health_summary": {
                    "name": patient.get("name", "Not specified"),
                    "age": patient.get("age", "Not specified"),
                    "gender": patient.get("gender", "Not specified"),
                    "height": patient.get("height", "Not specified"),
                    "weight": patient.get("weight", "Not specified"),
                    "bmi": f"{bmi} ({bmi_cat})" if bmi else "Not calculated",
                    "blood_group": patient.get("blood_group", "Unknown"),
                    "kidney_condition": patient.get("kidney_condition", "Not specified"),
                    "liver_condition": patient.get("liver_condition", "Not specified"),
                    "pregnancy_status": patient.get("pregnancy_status", "Not applicable / Not specified"),
                    "alcohol_use": patient.get("alcohol_use", "Not specified"),
                    "smoking_status": patient.get("smoking_status", "Not specified"),
                    "supplements": patient.get("supplements", "None reported"),
                    "conditions": patient.get("conditions", []),
                    "allergies": patient.get("allergies", []),
                    "medications_count": len(verified_meds),
                    "symptoms_count": len(symptoms),
                },
                "B_overall_clinical_assessment": {
                    "overall_concern": overall_concern,
                    "contributing_factors": contributing_factors,
                    "completeness_pct": completeness_pct,
                    "ml_prediction": ml_result,
                    "risk_scoring": risk_scoring,
                },
                "C_individual_medicine_analysis": verified_meds,
                "D_drug_drug_interactions": dd_pairs,
                "E_drug_disease_analysis": disease_findings,
                "F_allergy_analysis": allergy_findings,
                "G_drug_food_interactions": food_findings,
                "H_potential_side_effects": side_effect_comps,
                "I_symptom_assessment": symptom_assessment,
                "J_dosage_and_administration": dosage_findings,
                "K_risk_factor_explanation": {
                    "documented_clinical_concerns": contributing_factors,
                    "patient_reported_factors": [f"{s.get('symptom_name')} ({s.get('severity', 'Unspecified')})" for s in symptoms],
                    "model_derived_factors": ml_result.get("top_contributing_factors", []),
                    "uncertain_findings": unresolved_all,
                },
                "L_scheduling_considerations": scheduling_considerations,
                "M_personalized_recommendations": recommendations,
                "N_clinical_evidence_and_sources": {
                    "datasets": ds_meta.get("datasets", {}),
                    "medicine_provenance": evidence_sources,
                },
                "O_unresolved_information": unresolved_all + symptom_assessment.get("follow_up_questions", []),
            },
        }

    def _build_personalized_recommendations(
        self,
        overall_concern: str,
        documented_dd: List[Dict[str, Any]],
        disease_findings: List[Dict[str, Any]],
        allergy_findings: List[Dict[str, Any]],
        food_findings: List[Dict[str, Any]],
        dosage_findings: List[Dict[str, Any]],
        duplications: List[Dict[str, Any]],
        symptom_assessment: Dict[str, Any],
        unresolved_all: List[str],
    ) -> List[Dict[str, Any]]:
        recs = []

        if symptom_assessment["emergency_detected"]:
            recs.append({
                "category": "URGENT ACTION",
                "priority": "Critical",
                "text": f"Emergency warning signs reported ({', '.join(symptom_assessment['emergency_symptoms'])}). Seek emergency medical care immediately; do not wait for routine clinic follow-up.",
            })

        for a in allergy_findings:
            recs.append({
                "category": "ALLERGY SAFETY",
                "priority": "Critical",
                "text": f"Allergy concern: '{a['medicine']}' matches or cross-reacts with your recorded allergy '{a['allergen']}'. Contact your prescriber or pharmacist immediately before taking the next dose.",
            })

        for p in documented_dd:
            if p["severity"] in ("Major", "Moderate"):
                recs.append({
                    "category": "DRUG INTERACTION REVIEW",
                    "priority": "High" if p["severity"] == "Major" else "Medium",
                    "text": f"{p['severity']} interaction between {p['medicine_1']} and {p['medicine_2']}: {p['management']} (Source: {p['source']}).",
                })

        for d in disease_findings:
            recs.append({
                "category": "CONDITION PRECAUTION",
                "priority": "High" if d["severity"] == "Major" else "Medium",
                "text": f"Condition '{d['condition']}' with {d['medicine']}: {d['details']} Discuss whether monitoring or an alternative is needed.",
            })

        for dup in duplications:
            recs.append({
                "category": "THERAPEUTIC DUPLICATION",
                "priority": "Medium",
                "text": f"Potential duplicate active ingredient ({dup['shared_ingredient']}) across {dup['medicine_1']} and {dup['medicine_2']}. Confirm with your pharmacist whether both are intended.",
            })

        for df in dosage_findings:
            for c in df.get("concerns", []):
                recs.append({
                    "category": "DOSAGE VERIFICATION",
                    "priority": "Medium",
                    "text": f"{df['medicine']}: {c}",
                })

        for ff in food_findings:
            if ff["severity"] != "Info":
                recs.append({
                    "category": "FOOD & LIFESTYLE",
                    "priority": "High" if ff["severity"] == "Major" else "Medium",
                    "text": f"{ff['medicine']} + {ff['substance']}: {ff['details']}",
                })

        for sa in symptom_assessment.get("assessed_symptoms", []):
            if sa["assessment_category"] in ("Urgent medical attention", "Medical review required"):
                assoc_txt = f" (possible association with {', '.join(sa['possible_medication_associations'])})" if sa["possible_medication_associations"] else ""
                recs.append({
                    "category": "SYMPTOM FOLLOW-UP",
                    "priority": "High" if sa["assessment_category"] == "Urgent medical attention" else "Medium",
                    "text": f"Symptom '{sa['symptom']}' ({sa['severity']}){assoc_txt}: {sa['next_action']}",
                })

        if unresolved_all:
            recs.append({
                "category": "MISSING / UNRESOLVED DATA",
                "priority": "Standard",
                "text": f"{len(unresolved_all)} unresolved item(s) identified (e.g. unmapped medicines or missing dosage details). Provide complete details or verify with a pharmacist.",
            })

        if not recs:
            recs.append({
                "category": "ROUTINE MONITORING",
                "priority": "Standard",
                "text": f"Current assessment status is '{overall_concern}'. Continue taking prescribed medications as directed and report any new or worsening symptoms.",
            })

        return recs

    def _compute_dynamic_risk_score(
        self,
        patient: Dict[str, Any],
        verified_meds: List[Dict[str, Any]],
        documented_dd: List[Dict[str, Any]],
        disease_findings: List[Dict[str, Any]],
        allergy_findings: List[Dict[str, Any]],
        food_findings: List[Dict[str, Any]],
        dosage_findings: List[Dict[str, Any]],
        duplications: List[Dict[str, Any]],
        side_effect_comps: List[Dict[str, Any]],
        symptom_assessment: Dict[str, Any],
        symptoms: List[Dict[str, Any]],
        completeness_pct: float,
        unresolved_all: List[str],
        ml_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Computes a dynamic, transparent composite risk score (0-100) and risk level
        from live clinical database findings, patient inputs, uncertainty/completeness,
        and the experimental ML model output. Never uses hardcoded dummy scores.
        """
        domains: List[Tuple[str, str, float, str]] = []

        # 1. Drug-drug interactions (DDInter 2.0 / clinical_knowledge.db)
        major_dd = [p for p in documented_dd if p.get("severity") == "Major"]
        mod_dd = [p for p in documented_dd if p.get("severity") == "Moderate"]
        minor_dd = [p for p in documented_dd if p.get("severity") == "Minor"]
        dd_burden = (len(major_dd) * 0.55) + (len(mod_dd) * 0.22) + (len(minor_dd) * 0.07)
        if dd_burden > 0:
            pairs_txt = ", ".join(f"{p['medicine_1']} + {p['medicine_2']} ({p['severity']})" for p in documented_dd[:3])
            domains.append(("Drug-Drug Interactions", "DDInter 2.0 / Clinical DB", dd_burden, pairs_txt))

        # 2. Drug-disease & organ/age contraindications (DailyMed Warnings)
        maj_dis = [d for d in disease_findings if d.get("severity") == "Major"]
        mod_dis = [d for d in disease_findings if d.get("severity") == "Moderate"]
        dis_burden = (len(maj_dis) * 0.50) + (len(mod_dis) * 0.20)
        if dis_burden > 0:
            dis_txt = ", ".join(f"{d['medicine']} vs {d['condition']} ({d['severity']})" for d in (maj_dis + mod_dis)[:3])
            domains.append(("Drug-Disease & Organ Contraindications", "DailyMed / Clinical Rules", dis_burden, dis_txt))

        # 3. Drug-allergy & cross-reactivity alerts
        alg_burden = len(allergy_findings) * 0.85
        if alg_burden > 0:
            alg_txt = ", ".join(f"{a['medicine']} -> {a['allergen']}" for a in allergy_findings[:3])
            domains.append(("Drug-Allergy Alerts", "Patient Allergies", alg_burden, alg_txt))

        # 4. Drug-food & lifestyle interactions
        maj_food = [f for f in food_findings if f.get("severity") == "Major"]
        mod_food = [f for f in food_findings if f.get("severity") == "Moderate"]
        min_food = [f for f in food_findings if f.get("severity") == "Minor"]
        food_burden = (len(maj_food) * 0.25) + (len(mod_food) * 0.12) + (len(min_food) * 0.04)
        if food_burden > 0:
            f_txt = ", ".join(f"{f['medicine']} + {f['substance']} ({f['severity']})" for f in (maj_food + mod_food + min_food)[:3])
            domains.append(("Drug-Food & Lifestyle", "Dietary / Lifestyle", food_burden, f_txt))

        # 5. Therapeutic duplication & dosage/frequency discrepancies
        dose_issues = [d for d in dosage_findings if d.get("concerns")]
        dup_dose_burden = (len(duplications) * 0.22) + (len(dose_issues) * 0.16)
        if dup_dose_burden > 0:
            dd_parts = []
            if duplications:
                dd_parts.append(f"{len(duplications)} duplicate ingredient(s)")
            if dose_issues:
                dd_parts.append(f"{len(dose_issues)} dosage/frequency concern(s)")
            domains.append(("Dosage & Therapeutic Duplication", "Regimen Review", dup_dose_burden, "; ".join(dd_parts)))

        # 6. Symptoms & documented side-effect matches (SIDER / FAERS)
        sym_burden = 0.0
        if symptom_assessment.get("emergency_detected"):
            sym_burden += 1.20
        for s in symptoms:
            sev = (s.get("severity") or "").lower()
            if "severe" in sev or "critical" in sev:
                sym_burden += 0.30
            elif "moderate" in sev:
                sym_burden += 0.14
            else:
                sym_burden += 0.05
        se_matches = sum(1 for sc in side_effect_comps if sc.get("matched_patient_symptoms"))
        sym_burden += se_matches * 0.06
        if sym_burden > 0:
            s_txt = f"{len(symptoms)} reported symptom(s), {se_matches} SIDER/FAERS side-effect match(es)"
            if symptom_assessment.get("emergency_detected"):
                s_txt = f"Emergency warning signs: {', '.join(symptom_assessment.get('emergency_symptoms', []))} | " + s_txt
            domains.append(("Symptoms & Documented Side Effects", "SIDER / FAERS / Triage", sym_burden, s_txt))

        # 7. Patient baseline complexity (age, organ status, polypharmacy)
        base_burden = 0.0
        base_notes = []
        age_val = float(patient.get("age") or 0)
        if age_val >= 75:
            base_burden += 0.18
            base_notes.append(f"Age {int(age_val)}y (>=75)")
        elif age_val >= 65:
            base_burden += 0.10
            base_notes.append(f"Age {int(age_val)}y (>=65)")
        if len(verified_meds) >= 5:
            base_burden += 0.12
            base_notes.append(f"Polypharmacy ({len(verified_meds)} medicines)")
        elif len(verified_meds) >= 3:
            base_burden += 0.06
            base_notes.append(f"{len(verified_meds)} concurrent medicines")
        k_stat = (patient.get("kidney_condition") or "").lower()
        l_stat = (patient.get("liver_condition") or "").lower()
        if any(w in k_stat for w in ("impair", "ckd", "disease", "failure")):
            base_burden += 0.15
            base_notes.append(f"Kidney: {patient.get('kidney_condition')}")
        if any(w in l_stat for w in ("impair", "disease", "cirrhosis", "failure")):
            base_burden += 0.15
            base_notes.append(f"Liver: {patient.get('liver_condition')}")
        if base_burden > 0:
            domains.append(("Patient Baseline & Polypharmacy", "Patient Profile", base_burden, ", ".join(base_notes)))

        # 8. Missing / unverified data uncertainty (never assume missing data is safe)
        unmapped_cnt = sum(1 for vm in verified_meds if not vm.get("rxcui"))
        unc_burden = ((100.0 - float(completeness_pct or 0.0)) / 100.0) * 0.25 + (unmapped_cnt * 0.10)
        if unc_burden > 0.01:
            domains.append((
                "Data Completeness & Unverified Items",
                "Uncertainty Guard",
                unc_burden,
                f"Completeness {float(completeness_pct or 0):.0f}%, {unmapped_cnt} unmapped medicine(s), {len(unresolved_all)} unresolved item(s)",
            ))

        total_burden = sum(b for _, _, b, _ in domains)
        clinical_evidence_score = round(100.0 * (1.0 - math.exp(-total_burden)), 1) if total_burden > 0 else 0.0

        ml_available = bool(ml_result.get("ml_available")) and ml_result.get("risk_score") is not None
        ml_score = round(float(ml_result["risk_score"]), 1) if ml_available else None

        if ml_score is not None:
            blended_score = round((0.70 * clinical_evidence_score) + (0.30 * ml_score), 1)
        else:
            blended_score = clinical_evidence_score

        # Prioritize critical interactions & emergency symptoms regardless of numerical score
        if symptom_assessment.get("emergency_detected") or allergy_findings:
            overall_risk_score = round(max(blended_score, 85.0), 1)
            risk_level = "Critical"
        elif major_dd or maj_dis or symptom_assessment.get("category") == "Urgent medical attention":
            overall_risk_score = round(max(blended_score, 65.0), 1)
            risk_level = "Critical" if overall_risk_score >= 80.0 else "High"
        else:
            overall_risk_score = blended_score
            if overall_risk_score >= 75.0:
                risk_level = "Critical"
            elif overall_risk_score >= 55.0:
                risk_level = "High"
            elif overall_risk_score >= 25.0:
                risk_level = "Moderate"
            else:
                risk_level = "Low"

        score_breakdown = []
        if total_burden > 0:
            for name, cat, b, detail in sorted(domains, key=lambda x: x[2], reverse=True):
                share_pts = round((b / total_burden) * clinical_evidence_score, 1)
                score_breakdown.append({
                    "factor": name,
                    "category": cat,
                    "impact_points": share_pts,
                    "evidence_detail": detail,
                })

        return {
            "overall_risk_score": overall_risk_score,
            "estimated_risk_percentage": overall_risk_score,
            "risk_level": risk_level,
            "clinical_evidence_score": clinical_evidence_score,
            "ml_risk_score": ml_score,
            "ml_risk_level": ml_result.get("risk_level", "UNAVAILABLE"),
            "ml_confidence": ml_result.get("model_confidence"),
            "score_breakdown": score_breakdown,
            "disclaimer": (
                "Composite decision-support index combining verified clinical findings and experimental ML output; "
                "not a clinically validated probability of harm."
            ),
        }


clinical_verification_service = ClinicalVerificationService()
