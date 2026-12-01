"""
DoseWeave - Explainable Clinical Recommendation Engine
Generates deterministic, rule-based clinical safety alerts and recommendations
across four structured healthcare decision-support tiers:
1. WHAT TO REVIEW
2. WHAT TO AVOID
3. WHAT TO MONITOR
4. WHEN TO CONSULT A HEALTHCARE PROFESSIONAL

STRICT SAFETY POLICY:
- Never prescribes new medicines
- Never alters dosages
- Never advises discontinuation of doctor-prescribed therapy without medical supervision
"""

from typing import List, Dict, Any
from utils.constants import (
    RISK_LEVEL_LOW, RISK_LEVEL_MODERATE, RISK_LEVEL_HIGH
)

class RecommendationService:
    def generate_recommendations(
        self,
        risk_level: str,
        risk_score: float,
        patient: Dict[str, Any] = None,
        medications: List[Dict[str, Any]] = None,
        foods: List[Dict[str, Any]] = None,
        symptoms: List[Dict[str, Any]] = None,
        interaction_data: Dict[str, Any] = None,
        is_emergency: bool = False
    ) -> List[Dict[str, Any]]:
        """
        Synthesizes patient context and outputs prioritized clinical recommendations.
        """
        patient = patient or {}
        medications = [m for m in (medications or []) if m]
        foods = [f for f in (foods or []) if f]
        symptoms = [s for s in (symptoms or []) if s]
        interaction_data = interaction_data or {}
        recommendations = []

        # -------------------------------------------------------------
        # TIER 1: URGENT / WHEN TO CONSULT A HEALTHCARE PROFESSIONAL
        # -------------------------------------------------------------
        if is_emergency:
            recommendations.append({
                "category": "WHEN TO CONSULT A HEALTHCARE PROFESSIONAL",
                "text": "CRITICAL: Severe symptoms detected. Seek emergency medical evaluation or visit the nearest emergency department immediately.",
                "priority": "Critical"
            })
        elif risk_level == RISK_LEVEL_HIGH:
            recommendations.append({
                "category": "WHEN TO CONSULT A HEALTHCARE PROFESSIONAL",
                "text": "High Risk Profile: Schedule a prompt review with your prescribing physician or clinical pharmacist to audit your current regimen.",
                "priority": "High"
            })
        elif risk_level == RISK_LEVEL_MODERATE:
            recommendations.append({
                "category": "WHEN TO CONSULT A HEALTHCARE PROFESSIONAL",
                "text": "Moderate Risk Profile: Mention all identified interactions and symptoms to your doctor or pharmacist during your next consultation.",
                "priority": "Medium"
            })
        else:
            recommendations.append({
                "category": "WHEN TO CONSULT A HEALTHCARE PROFESSIONAL",
                "text": "Low Risk Baseline: Maintain standard annual medication reviews and notify your healthcare team if new symptoms emerge.",
                "priority": "Standard"
            })

        # -------------------------------------------------------------
        # TIER 2: WHAT TO REVIEW (Medications & Dosage Adherence)
        # -------------------------------------------------------------
        try:
            from services.clinical_knowledge_service import clinical_knowledge_service
            if not clinical_knowledge_service.is_available():
                recommendations.append({
                    "category": "WHAT TO REVIEW",
                    "text": "Clinical Knowledge Database Unavailable: Verified drug-interaction and monograph databases could not be loaded. Do not rely on automated safety clearance; consult a pharmacist or physician.",
                    "priority": "Critical",
                })
        except Exception:
            pass

        if len(medications) >= 4:
            recommendations.append({
                "category": "WHAT TO REVIEW",
                "text": f"Polypharmacy Management: You are actively logging {len(medications)} concurrent medications. Maintain an up-to-date printed medication card for all clinical visits.",
                "priority": "Medium"
            })

        # Dosage discrepancy check
        dosage_deviations = [
            m.get("medicine_name", "") for m in medications
            if m.get("prescribed_dosage", "").strip().lower() != m.get("actual_dosage", "").strip().lower()
            and m.get("prescribed_dosage", "").strip() != ""
        ]
        if dosage_deviations:
            meds_str = ", ".join(dosage_deviations)
            recommendations.append({
                "category": "WHAT TO REVIEW",
                "text": f"Dosage Discrepancy Detected for [{meds_str}]: Verify actual taken dosage against your physician's prescription instructions. Do not self-adjust doses without consultation.",
                "priority": "High"
            })

        # Duplicates check
        duplicates = interaction_data.get("duplicates", [])
        if duplicates:
            recommendations.append({
                "category": "WHAT TO REVIEW",
                "text": "Therapeutic Duplication: Check with your pharmacist whether multiple active medicines share the same class or therapeutic mechanism.",
                "priority": "High"
            })

        # -------------------------------------------------------------
        # TIER 3: WHAT TO AVOID (Dietary, Food, Beverage & Drug Clashes)
        # -------------------------------------------------------------
        drug_food_alerts = interaction_data.get("drug_food", [])
        for df in drug_food_alerts:
            recommendations.append({
                "category": "WHAT TO AVOID",
                "text": f"Food-Drug Interaction Alert: {df.get('description', '')}",
                "priority": "High" if df.get("severity") == "Major" else "Medium"
            })

        # Alcohol check
        foods_text = " ".join([f.get("food_name", "").lower() + " " + f.get("category", "").lower() for f in foods])
        if "alcohol" in foods_text and len(medications) > 0:
            recommendations.append({
                "category": "WHAT TO AVOID",
                "text": "Alcohol Precaution: Concurrent alcohol intake can potentiate central nervous system depression, hepatotoxicity, and alter hepatic drug clearance.",
                "priority": "High"
            })

        # Grapefruit check
        if "grapefruit" in foods_text:
            recommendations.append({
                "category": "WHAT TO AVOID",
                "text": "Grapefruit Caution: Grapefruit and bitter citrus juices inhibit intestinal CYP3A4 enzymes and can sharply increase the potency and side effects of certain medications.",
                "priority": "Medium"
            })

        # Dairy/Calcium check
        if "milk" in foods_text or "dairy" in foods_text:
            recommendations.append({
                "category": "WHAT TO AVOID",
                "text": "Calcium Chelation Notice: Calcium-rich dairy foods can bind to certain antibiotics (fluoroquinolones, tetracyclines) and iron; separate ingestion by at least 2 hours.",
                "priority": "Standard"
            })

        # -------------------------------------------------------------
        # TIER 4: WHAT TO MONITOR (Symptoms & Health Conditions)
        # -------------------------------------------------------------
        if symptoms:
            sym_names = [f"{s.get('symptom_name')} ({s.get('severity', 'Mild')})" for s in symptoms]
            recommendations.append({
                "category": "WHAT TO MONITOR",
                "text": f"Active Symptom Tracking: Record the onset and frequency of current symptoms [{', '.join(sym_names)}] and seek immediate care if they intensify.",
                "priority": "Medium"
            })

        conditions = patient.get("conditions", [])
        if any("kidney" in c.lower() or "renal" in c.lower() for c in conditions):
            recommendations.append({
                "category": "WHAT TO MONITOR",
                "text": "Renal Function Monitoring: Given your documented renal condition, ensure regular serum creatinine and eGFR blood tests, and exercise caution with OTC NSAIDs.",
                "priority": "High"
            })
        if any("liver" in c.lower() or "hepatic" in c.lower() for c in conditions):
            recommendations.append({
                "category": "WHAT TO MONITOR",
                "text": "Hepatic Function Monitoring: Exercise caution with hepatically metabolized drugs (e.g. acetaminophen/paracetamol exceeding safe daily limits).",
                "priority": "High"
            })

        # General safety advice if list is small
        if len(recommendations) < 3:
            recommendations.append({
                "category": "WHAT TO MONITOR",
                "text": "Routine Vigilance: Monitor for unexpected fatigue, rashes, or gastrointestinal discomfort after initiating any new prescription or supplement.",
                "priority": "Standard"
            })

        return recommendations

    def generate_scheduling_recommendations(
        self,
        schedule_result: Dict[str, Any],
        patient: Dict[str, Any] = None,
        medications: List[Dict[str, Any]] = None,
        symptoms: List[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Generates dynamic, patient-specific, evidence-grounded clinical recommendations
        for scheduling outcomes, non-time-resolvable interactions, contraindications,
        and unresolved clinical constraints.
        Never prescribes, substitutes, or advises abrupt discontinuation.
        """
        patient = patient or {}
        medications = [m for m in (medications or []) if m]
        symptoms = [s for s in (symptoms or []) if s]
        classified = schedule_result.get("classified_interactions", [])
        unresolved = schedule_result.get("unresolved_information", [])
        infeasible = schedule_result.get("infeasible_reasons", [])
        recs: List[Dict[str, Any]] = []

        conditions_low = " ".join(str(c).lower() for c in (patient.get("conditions") or []))
        has_bleeding_risk = any(k in conditions_low for k in ("bleed", "ulcer", "hemorrhag", "gastritis", "anemia", "thrombocytop"))
        has_renal = any(k in conditions_low for k in ("kidney", "renal", "ckd")) or str(patient.get("kidney_condition", "")).lower() not in ("", "none", "unknown")
        has_hepatic = any(k in conditions_low for k in ("liver", "hepatic", "cirrhosis")) or str(patient.get("liver_condition", "")).lower() not in ("", "none", "unknown")
        age = patient.get("age")
        is_elderly = age is not None and int(age) >= 65

        for inter in classified:
            cls = inter.get("classification")
            pair = inter.get("pair")
            sev = inter.get("severity")
            mech = inter.get("mechanism")
            cons = inter.get("consequences")
            evid = inter.get("evidence")

            if cls == "CONTRAINDICATED":
                recs.append({
                    "pair": pair,
                    "severity": sev,
                    "urgency": "Urgent — Do Not Co-Administer",
                    "summary": f"Contraindicated combination ({pair}): {cons}",
                    "why_timing_insufficient": f"Mechanism: {mech} Separating doses by hours does not prevent this pharmacodynamic hazard.",
                    "management_options": "Do not activate this combination automatically. Contact your prescribing physician or pharmacist promptly to review alternative non-interacting therapy.",
                    "monitoring": "Watch for severe dizziness, fainting, chest discomfort, or unusual weakness; seek emergency care if acute symptoms occur.",
                    "questions_for_doctor": [
                        f"Can one of {pair} be replaced with a non-contraindicated alternative?",
                        "What warning signs require immediate emergency evaluation?",
                    ],
                    "evidence": evid,
                })
            elif cls == "NON_TIME_RESOLVABLE":
                extra_risk = []
                if has_bleeding_risk or "bleed" in (cons + mech).lower():
                    if has_bleeding_risk:
                        extra_risk.append("Your documented bleeding/GI history further elevates hemorrhage risk.")
                if has_renal:
                    extra_risk.append("Documented kidney impairment can increase systemic drug accumulation.")
                if has_hepatic:
                    extra_risk.append("Documented liver condition may alter hepatic drug clearance.")
                if is_elderly:
                    extra_risk.append(f"Age ({age}y) increases sensitivity to adverse drug effects.")

                recs.append({
                    "pair": pair,
                    "severity": sev,
                    "urgency": "Prompt Prescriber Review Required",
                    "summary": f"Non-time-resolvable {sev} interaction ({pair}): {cons}",
                    "why_timing_insufficient": f"Mechanism: {mech} Because the drugs interact systemically in the body rather than only in the stomach, taking them at different times of day does not eliminate the risk.",
                    "patient_factors": " ".join(extra_risk) if extra_risk else "Review against your complete medical profile and current symptoms.",
                    "management_options": "Discuss with your prescriber whether both medicines are necessary, whether a therapeutic alternative is appropriate, or whether closer laboratory/clinical monitoring is needed. Do not stop prescribed therapy on your own.",
                    "monitoring": "Monitor for bleeding (bruising, dark stools, nosebleeds), unusual fatigue, or new symptoms; check relevant lab values (e.g., INR/CBC/renal panel) as directed by your clinician.",
                    "questions_for_doctor": [
                        f"Is it clinically necessary to continue both {pair} together?",
                        "Should any lab monitoring or gastroprotective/alternative option be considered?",
                    ],
                    "evidence": evid,
                })
            elif cls == "MONITORING_REQUIRED":
                recs.append({
                    "pair": pair,
                    "severity": sev,
                    "urgency": "Routine Clinical Supervision",
                    "summary": f"Monitoring-required interaction ({pair}): {cons}",
                    "why_timing_insufficient": "Can often be used together under medical supervision with appropriate monitoring.",
                    "management_options": inter.get("management") or "Follow prescribed schedule and discuss monitoring requirements at your next visit.",
                    "monitoring": "Track symptom changes and adhere to any ordered blood pressure, blood glucose, or lab checks.",
                    "questions_for_doctor": [f"What specific signs or lab tests should be monitored while taking {pair}?"],
                    "evidence": evid,
                })
            elif cls == "TIME_RESOLVABLE":
                recs.append({
                    "pair": pair,
                    "severity": sev,
                    "urgency": "Resolved via Timing Adjustment",
                    "summary": f"Time-resolvable interaction ({pair}): separated by at least {inter.get('min_separation_hours')} hour(s).",
                    "why_timing_insufficient": f"Co-administration impairs absorption ({mech}); spacing doses preserves effectiveness.",
                    "management_options": inter.get("management"),
                    "monitoring": "Follow the adjusted clock times consistently.",
                    "questions_for_doctor": [],
                    "evidence": evid,
                })

        for inf in infeasible:
            recs.append({
                "pair": "Regimen Constraint Conflict",
                "severity": "High",
                "urgency": "Schedule Review Required",
                "summary": inf,
                "why_timing_insufficient": "Multiple mandatory separation or frequency intervals cannot all be satisfied simultaneously within a 24-hour routine.",
                "management_options": "Ask your pharmacist or prescriber to simplify dosing frequency or confirm acceptable spacing.",
                "monitoring": "Do not alter prescribed doses without clinician confirmation.",
                "questions_for_doctor": ["Can any twice-daily or interacting medication be adjusted to a compatible schedule?"],
                "evidence": "Constraint-Based Schedule Solver",
            })

        # Note: Routine missing frequency/strength is handled via Inline Completion in the UI,
        # so reserve recommendation cards here for genuine RxNorm identity ambiguity or interaction risks.
        for unres in unresolved:
            u_low = str(unres).lower()
            if "missing prescribed frequency" in u_low or "needs its prescribed frequency" in u_low:
                continue
            recs.append({
                "pair": "Medicine Identity Verification",
                "severity": "Unknown",
                "urgency": "Confirm Identity",
                "summary": unres,
                "why_timing_insufficient": "An unmapped or ambiguous medicine name limits automated interaction checking.",
                "management_options": "Select the matching verified generic medicine in Tab 1 or Tab 2 so DoseWeave can verify interactions.",
                "monitoring": "Check packaging or prescription label to confirm the active ingredient.",
                "questions_for_doctor": [],
                "evidence": "RxNorm Identity Verification",
            })

        return recs


# Singleton instance
recommendation_service = RecommendationService()
