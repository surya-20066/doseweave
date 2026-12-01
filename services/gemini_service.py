"""
DoseWeave - Multimodal Gemini AI Service
Provides vision-based prescription OCR parsing, educational summarization,
and interactive patient Q&A.
Strictly scoped for educational comprehension and text understanding — not numerical risk prediction.
"""

import os
from dotenv import load_dotenv
from typing import Optional, Dict, Any, List
from utils.logging_config import logger

load_dotenv()

GEMINI_MODEL_NAME = "gemini-3.6-flash"
GENAI_AVAILABLE: Optional[bool] = None
_genai_module = None


def _get_genai():
    """Lazily imports google.generativeai only when Gemini features are actually invoked."""
    global GENAI_AVAILABLE, _genai_module
    if GENAI_AVAILABLE is False:
        return None
    if _genai_module is not None:
        return _genai_module
    try:
        import google.generativeai as genai  # noqa: WPS433
        _genai_module = genai
        GENAI_AVAILABLE = True
        return _genai_module
    except ImportError:
        GENAI_AVAILABLE = False
        return None

PRESCRIPTION_SYSTEM_PROMPT = """
You are DoseWeave, an educational clinical prescription assistant.
Carefully inspect the uploaded prescription image.
Extract only the information that is clearly legible on the prescription.

Provide your response in the following structured clinical format:

### 1. 📋 INFORMATION EXTRACTED FROM PRESCRIPTION
- **Patient Details (if visible):**
- **Prescriber / Clinic Details (if visible):**
- **Date (if visible):**

**Identified Medications:**
For each identified medication:
- **Medicine Name:**
- **Generic / Active Ingredient (if legible):**
- **Strength (e.g. 500mg, 10mg):**
- **Prescribed Dosage:**
- **Frequency (e.g. Once daily, BID):**
- **Duration:**
- **Special Instructions (e.g. Take with food):**

### 2. 📚 GENERAL EDUCATIONAL INFORMATION
For each clearly identified medicine above, explain in plain, neutral language:
- **General Clinical Purpose:**
- **Typical Common Side Effects:**
- **Standard Precautions:**

### 3. ⚠️ INFORMATION REQUIRING VERIFICATION
Explicitly list any abbreviations, ambiguous handwriting, dosage uncertainties, or unclear drug names that must be confirmed with a licensed pharmacist or prescribing physician.

### 4. 🩺 SAFETY DISCLAIMER
State clearly that this analysis is an educational AI transcription aid and does not constitute medical advice or a verified clinical prescription audit.
"""

QA_SYSTEM_PROMPT = """
You are DoseWeave, an educational healthcare assistant helping a patient understand their uploaded prescription image.
Answer the user's specific inquiry using only the legible content from the prescription and well-established clinical pharmacology reference facts.

IMPORTANT SAFETY GUARDRAILS:
- Do not make clinical diagnoses.
- Do not prescribe new drugs or alter existing dosages.
- Do not instruct patients to abruptly stop medications without medical guidance.
- If text is ambiguous, explicitly state that pharmacist verification is required.
- Maintain a reassuring, objective, professional tone.
"""

class GeminiService:
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = (
            (api_key or "").strip()
            or os.getenv("GOOGLE_API_KEY", "").strip()
            or os.getenv("GEMINI_API_KEY", "").strip()
        )
        self._model = None
        self.configuration_error = None
        self._initialized = False
        self._model_overridden = False

    @property
    def model(self):
        if not self._initialized and not self._model_overridden:
            self._initialize_model()
        return self._model

    @model.setter
    def model(self, value):
        self._model_overridden = True
        self._model = value

    @model.deleter
    def model(self):
        self._model_overridden = False
        self._model = None

    def set_api_key(self, api_key: str):
        self.api_key = api_key
        self._initialized = False
        self._model_overridden = False
        self._initialize_model()

    def _initialize_model(self):
        if self._initialized and self._model is not None:
            return
        self._initialized = True
        self.configuration_error = None
        if not self.api_key:
            self._model = None
            return
        if self.api_key.startswith(("ya29.", "1//")):
            self._model = None
            self.configuration_error = (
                "GOOGLE_API_KEY contains an OAuth token. Use a Gemini API key from "
                "https://aistudio.google.com/apikey instead."
            )
            logger.error(self.configuration_error)
            return
        genai = _get_genai()
        if genai is None:
            self._model = None
            return
        try:
            genai.configure(api_key=self.api_key)
            self._model = genai.GenerativeModel(GEMINI_MODEL_NAME)
            logger.info(f"Initialized Gemini vision model: {GEMINI_MODEL_NAME}.")
        except Exception as e:
            logger.error(f"Could not initialize {GEMINI_MODEL_NAME}: {e}")
            self._model = None

    def is_available(self) -> bool:
        return self.model is not None

    def analyze_prescription(self, image: Any) -> Optional[str]:
        """Runs multimodal image parsing on uploaded prescription image."""
        if not self.is_available():
            if self.configuration_error:
                return f"Error processing prescription image: {self.configuration_error}"
            logger.error("Gemini API is not configured or available.")
            return None
        try:
            response = self.model.generate_content([PRESCRIPTION_SYSTEM_PROMPT, image])
            return response.text
        except Exception as e:
            logger.error(f"Error during Gemini prescription analysis: {e}")
            return f"Error processing prescription image: {str(e)}"

    def answer_prescription_question(self, image: Any, question: str) -> Optional[str]:
        """Answers contextual questions about the scanned prescription."""
        if not self.is_available():
            return None
        try:
            prompt = f"{QA_SYSTEM_PROMPT}\n\nPatient Question: {question}\n\nPlease provide a clear, concise educational explanation."
            response = self.model.generate_content([prompt, image])
            return response.text
        except Exception as e:
            logger.error(f"Error answering prescription question: {e}")
            return f"Error retrieving answer: {str(e)}"

    def explain_verified_findings(self, assessment: Dict[str, Any]) -> Dict[str, Any]:
        """
        Uses Gemini strictly to summarize and explain already-verified clinical findings
        in plain language without sending PII (no name, email, or user_id) and without
        generating risk scores, confidences, interaction severities, or dosages.
        Returns {"available": bool, "summary": str}.
        """
        if not self.is_available():
            return {"available": False, "summary": ""}

        dca = assessment.get("detailed_clinical_analysis", {})
        summary_in = dca.get("A_patient_health_summary", {})
        meds = [
            f"{m.get('input_name')} (RxNorm: {m.get('canonical_name')}, {m.get('strength') or 'strength unspecified'}, {m.get('frequency') or 'freq unspecified'})"
            for m in dca.get("C_individual_medicine_analysis", [])
        ]
        dd_hits = [
            f"{d['medicine_1']} + {d['medicine_2']} [{d['severity']}]: {d['description']}"
            for d in dca.get("D_drug_drug_interactions", [])
            if d.get("severity") not in ("None Documented",)
        ]
        dis_hits = [
            f"{d['medicine']} with {d['condition']} [{d['severity']}]: {d['details'][:180]}"
            for d in dca.get("E_drug_disease_analysis", [])
        ]
        alg_hits = [
            f"{a['medicine']} vs {a['allergen']}: {a['details']}"
            for a in dca.get("F_allergy_analysis", [])
        ]
        sym_info = dca.get("I_symptom_assessment", {})

        # De-identified clinical context only (NO name, email, or user_id)
        prompt = f"""
You are a clinical education assistant explaining verified pharmacological findings to a patient.
STRICT RULES:
- Do NOT invent risk scores, probabilities, confidence percentages, interaction severities, or dosage changes.
- Do NOT prescribe or tell the patient to stop a prescribed medicine without consulting their doctor.
- Only explain the verified findings provided below in clear, calm, plain language.

VERIFIED FINDINGS:
- Age: {summary_in.get('age')}, Gender: {summary_in.get('gender')}
- Overall Concern Level: {assessment.get('overall_concern')}
- Active Medicines: {', '.join(meds) or 'None'}
- Documented Drug-Drug Interactions: {'; '.join(dd_hits) or 'None documented in checked sources'}
- Condition Precautions: {'; '.join(dis_hits) or 'None'}
- Allergy Alerts: {'; '.join(alg_hits) or 'None'}
- Symptom Triage: {sym_info.get('summary', 'None')}

Provide a concise 3-4 bullet plain-language explanation of what these verified findings mean and what questions the patient should ask their doctor or pharmacist.
"""
        try:
            response = self.model.generate_content(prompt)
            text = (response.text or "").strip()
            if not text:
                return {"available": False, "summary": ""}
            return {"available": True, "summary": text}
        except Exception as e:
            logger.error(f"Gemini explanation failed: {e}")
            return {"available": False, "summary": ""}

    def explain_scheduling_and_conflicts(
        self,
        schedule_result: Dict[str, Any],
        scheduling_recs: List[Dict[str, Any]],
        patient: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """
        Uses Gemini strictly to explain verified scheduling outcomes, timing adjustments,
        and non-time-resolvable conflicts in plain language without inventing timings,
        severities, alternatives, or citations.
        """
        if not self.is_available():
            return {"available": False, "summary": ""}

        patient = patient or {}
        doses = [
            f"{d.get('medicine_name')} at {d.get('scheduled_time_display')} ({d.get('meal_relation')})"
            for d in schedule_result.get("scheduled_doses", [])
        ]
        conflicts = [
            f"{c.get('pair')} [{c.get('classification')} | {c.get('severity')}]: {c.get('consequences')}"
            for c in schedule_result.get("classified_interactions", [])
        ]
        recs_txt = [f"{r.get('pair')}: {r.get('summary')} -> {r.get('management_options')}" for r in scheduling_recs[:5]]

        prompt = f"""
You are a clinical medication scheduling assistant explaining verified findings to a patient.
STRICT RULES:
- Do NOT invent separation hours, alternative drug names, dosages, or citations.
- Do NOT tell the patient to stop prescribed medications on their own.
- Only explain the verified schedule outcome and conflicts below in clear, calm language.

VERIFIED DATA:
- Outcome Status: {schedule_result.get('status_label')}
- Patient Age: {patient.get('age', 'N/A')}, Conditions: {', '.join(patient.get('conditions', [])) or 'None reported'}
- Proposed Timings: {', '.join(doses) or 'None'}
- Interactions & Conflicts: {'; '.join(conflicts) or 'None documented'}
- Verified Guidance: {'; '.join(recs_txt) or 'Follow prescribed instructions'}

Provide a brief 3-bullet plain-language summary of: (1) what the schedule means, (2) why any timing adjustments or blocks exist, and (3) what to confirm with a doctor/pharmacist.
"""
        try:
            response = self.model.generate_content(prompt)
            text = (response.text or "").strip()
            if not text:
                return {"available": False, "summary": ""}
            return {"available": True, "summary": text}
        except Exception as e:
            logger.error(f"Gemini scheduling explanation failed: {e}")
            return {"available": False, "summary": ""}

# Singleton instance
gemini_service = GeminiService()
