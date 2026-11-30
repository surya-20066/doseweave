"""
DoseWeave AI - Comprehensive Clinical Intelligence, Verification & Persistence Test Suite
Covers all 23 clinical, persistence, error-handling, and isolation scenarios.
"""

import unittest
import time
from unittest.mock import patch

from database.database import (
    init_db, create_user, verify_user, save_complete_patient_data,
    get_patient_bundle, get_assessment_history, save_risk_assessment
)
from services.clinical_knowledge_service import ClinicalKnowledgeService, clinical_knowledge_service
from services.clinical_verification_service import (
    clinical_verification_service,
    CONCERN_LOW, CONCERN_MODERATE, CONCERN_HIGH, CONCERN_CRITICAL, CONCERN_INSUFFICIENT
)
from services.gemini_service import gemini_service
from services.scheduling_engine import scheduling_engine
from models.predict import RiskPredictor


class TestClinicalUpgrade(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def _base_patient(self, **kwargs):
        p = {
            "name": "Test Patient",
            "age": 42,
            "gender": "Female",
            "weight": 65.0,
            "height": 165.0,
            "blood_group": "O+",
            "conditions": [],
            "allergies": [],
            "kidney_condition": "None",
            "liver_condition": "None",
            "pregnancy_status": "No",
            "alcohol_use": "None",
            "smoking_status": "Never",
            "supplements": "",
        }
        p.update(kwargs)
        return p

    def test_01_no_recorded_medical_conditions(self):
        p = self._base_patient(conditions=[])
        res = clinical_verification_service.run_full_clinical_assessment(p, [], [], [])
        self.assertEqual(res["overall_concern"], CONCERN_INSUFFICIENT)

    def test_02_one_confirmed_medicine(self):
        p = self._base_patient()
        meds = [{"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg BID", "actual_dosage": "500 mg BID", "frequency": "Twice a day", "route": "Oral"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertEqual(res["overall_concern"], CONCERN_LOW)
        self.assertEqual(len(res["verified_medications"]), 1)
        self.assertIn(res["verified_medications"][0]["verification_status"], ("EXACT", "INGREDIENT_MATCH"))

    def test_03_multiple_medicines_unique_pairs(self):
        p = self._base_patient()
        meds = [
            {"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "Twice a day"},
            {"medicine_name": "Lisinopril", "strength": "10 mg", "prescribed_dosage": "10 mg", "actual_dosage": "10 mg", "frequency": "Once a day"},
            {"medicine_name": "Atorvastatin", "strength": "20 mg", "prescribed_dosage": "20 mg", "actual_dosage": "20 mg", "frequency": "Once daily"},
        ]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        dd_pairs = res["detailed_clinical_analysis"]["D_drug_drug_interactions"]
        # n=3 -> n(n-1)/2 = 3 unique pairs
        self.assertEqual(len(dd_pairs), 3)

    def test_04_documented_drug_interaction(self):
        p = self._base_patient()
        meds = [
            {"medicine_name": "Warfarin", "strength": "5 mg", "prescribed_dosage": "5 mg", "actual_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Aspirin", "strength": "81 mg", "prescribed_dosage": "81 mg", "actual_dosage": "81 mg", "frequency": "Once daily"},
        ]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertEqual(res["overall_concern"], CONCERN_HIGH)
        dd_pairs = res["detailed_clinical_analysis"]["D_drug_drug_interactions"]
        self.assertEqual(dd_pairs[0]["severity"], "Major")

    def test_05_known_medicine_allergy(self):
        p = self._base_patient(allergies=[{"allergen_name": "Penicillin", "allergen_type": "Medicine", "severity": "Severe"}])
        meds = [{"medicine_name": "Amoxicillin", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "TID"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertEqual(res["overall_concern"], CONCERN_CRITICAL)
        self.assertGreater(len(res["detailed_clinical_analysis"]["F_allergy_analysis"]), 0)

    def test_06_chronic_medical_conditions(self):
        p = self._base_patient(conditions=["Chronic Kidney Disease"], kidney_condition="Chronic kidney disease")
        meds = [{"medicine_name": "Ibuprofen", "strength": "400 mg", "prescribed_dosage": "400 mg", "actual_dosage": "400 mg", "frequency": "TID"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertIn(res["overall_concern"], (CONCERN_HIGH, CONCERN_MODERATE))
        self.assertGreater(len(res["detailed_clinical_analysis"]["E_drug_disease_analysis"]), 0)

    def test_07_mild_symptom_not_emergency(self):
        p = self._base_patient()
        meds = [{"medicine_name": "Lisinopril", "strength": "10 mg", "prescribed_dosage": "10 mg", "actual_dosage": "10 mg", "frequency": "Once daily"}]
        symptoms = [{"symptom_name": "Headache", "severity": "Mild", "duration": "1 day", "onset": "Gradual", "progression": "Stable"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], symptoms)
        self.assertFalse(res["emergency_assessment"]["is_emergency"])
        self.assertNotIn(res["overall_concern"], (CONCERN_CRITICAL, CONCERN_HIGH))

    def test_08_severe_symptom_triage(self):
        p = self._base_patient()
        meds = [{"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "BID"}]
        symptoms = [{"symptom_name": "Dizziness", "severity": "Severe", "duration": "2 hours", "onset": "Sudden", "progression": "Worsening"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], symptoms)
        sym_cat = res["detailed_clinical_analysis"]["I_symptom_assessment"]["category"]
        self.assertEqual(sym_cat, "Urgent medical attention")

    def test_09_emergency_warning_signs(self):
        p = self._base_patient()
        symptoms = [{"symptom_name": "Chest Pain", "severity": "Severe", "duration": "15 mins", "onset": "Sudden", "progression": "Worsening rapidly"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, [], [], symptoms)
        self.assertTrue(res["emergency_assessment"]["is_emergency"])
        self.assertEqual(res["overall_concern"], CONCERN_CRITICAL)

    def test_10_incomplete_medical_information(self):
        p = {"name": "Partial User"}
        res = clinical_verification_service.run_full_clinical_assessment(p, [], [], [])
        self.assertLess(res["completeness_pct"], 100.0)
        self.assertGreater(len(res["missing_patient_fields"]), 0)

    def test_11_unrecognized_medicine(self):
        p = self._base_patient()
        meds = [{"medicine_name": "Xylophantazin999", "strength": "10 mg", "prescribed_dosage": "10 mg", "actual_dosage": "10 mg", "frequency": "Once daily"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertEqual(res["verified_medications"][0]["verification_status"], "UNMAPPED")
        self.assertTrue(any("Unrecognized medicine" in u for u in res["detailed_clinical_analysis"]["O_unresolved_information"]))

    def test_12_ambiguous_medicine_identity(self):
        ident = clinical_knowledge_service.resolve_medicine("Metfor")
        self.assertEqual(ident["mapping_status"], "AMBIGUOUS")
        self.assertGreater(len(ident["candidates"]), 0)

    def test_13_unusual_dosage_discrepancy(self):
        p = self._base_patient()
        meds = [{"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg once daily", "actual_dosage": "1000 mg twice daily", "frequency": "Twice daily"}]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        dos_list = res["detailed_clinical_analysis"]["J_dosage_and_administration"]
        self.assertTrue(len(dos_list[0]["concerns"]) > 0)

    def test_14_duplicate_active_ingredient(self):
        p = self._base_patient()
        meds = [
            {"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "Once daily"},
            {"medicine_name": "Glucophage", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "Once daily"},
        ]
        res = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertGreater(len(res["interaction_summary"]["duplicates"]), 0)

    def test_15_conflicting_instructions_and_scheduling_block(self):
        p = self._base_patient()
        meds = [
            {"medicine_name": "Warfarin", "strength": "5 mg", "prescribed_dosage": "5 mg", "actual_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Aspirin", "strength": "81 mg", "prescribed_dosage": "81 mg", "actual_dosage": "81 mg", "frequency": "Once daily"},
        ]
        sched = scheduling_engine.generate_schedule(p, meds)
        self.assertTrue(sched["requires_clinical_review"])
        self.assertFalse(sched["auto_activate_allowed"])

    def test_16_17_18_19_persistence_invalidation_and_user_isolation(self):
        ts = int(time.time() * 1000)
        ok1, _, uid1 = create_user("Alice Isolation", f"alice_{ts}@example.com", "Pass#123456")
        ok2, _, uid2 = create_user("Bob Isolation", f"bob_{ts}@example.com", "Pass#123456")
        self.assertTrue(ok1 and ok2)

        pid1 = save_complete_patient_data(
            user_id=uid1,
            patient_info={"name": "Alice Isolation", "age": 35, "gender": "Female", "weight": 60.0, "height": 165.0},
            conditions=["Hypertension"],
            allergies=[],
            medications=[{"medicine_name": "Lisinopril", "strength": "10 mg", "prescribed_dosage": "10 mg", "actual_dosage": "10 mg", "frequency": "Once daily"}],
            foods=[],
            symptoms=[],
        )
        save_risk_assessment(pid1, "LOW RISK", 15.0, 90.0, [], {}, 0, [], [], overall_concern=CONCERN_LOW)
        hist1 = get_assessment_history(pid1)
        self.assertEqual(hist1[0]["status"], "current")

        # Update medications & symptoms -> old assessment must become 'outdated'
        save_complete_patient_data(
            user_id=uid1,
            patient_info={"name": "Alice Isolation", "age": 35, "gender": "Female", "weight": 60.0, "height": 165.0},
            conditions=["Hypertension"],
            allergies=[],
            medications=[{"medicine_name": "Lisinopril", "strength": "20 mg", "prescribed_dosage": "20 mg", "actual_dosage": "20 mg", "frequency": "Once daily"}],
            foods=[],
            symptoms=[{"symptom_name": "Dizziness", "severity": "Mild"}],
        )
        hist1_after = get_assessment_history(pid1)
        self.assertEqual(hist1_after[0]["status"], "outdated")

        # User 2 has separate isolated bundle
        bundle2 = get_patient_bundle(uid2)
        self.assertIsNone(bundle2["patient"])

        # Re-login retrieves saved data for User 1
        u1 = verify_user(f"alice_{ts}@example.com", "Pass#123456")
        bundle1 = get_patient_bundle(u1["user_id"])
        self.assertEqual(bundle1["patient"]["name"], "Alice Isolation")
        self.assertEqual(bundle1["medications"][0]["strength"], "20 mg")

    def test_20_model_and_gemini_failure_graceful(self):
        rp = RiskPredictor()
        rp.model = None
        rp.preprocessor = None
        out = rp.predict_risk(patient=self._base_patient(), medications=[])
        self.assertFalse(out["ml_available"])
        self.assertIsNone(out["risk_score"])
        self.assertIsNone(out["model_confidence"])

        with patch.object(gemini_service, "model", None):
            g_out = gemini_service.explain_verified_findings({"detailed_clinical_analysis": {}})
            self.assertFalse(g_out["available"])

    def test_21_missing_clinical_dataset_handled(self):
        cks = ClinicalKnowledgeService(db_path="nonexistent_knowledge_file.db")
        self.assertFalse(cks.is_available())
        ident = cks.resolve_medicine("Metformin")
        self.assertEqual(ident["mapping_status"], "UNAVAILABLE")

    def test_23_identical_inputs_consistent_results(self):
        p = self._base_patient()
        meds = [{"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "Once daily"}]
        r1 = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        r2 = clinical_verification_service.run_full_clinical_assessment(p, meds, [], [])
        self.assertEqual(r1["overall_concern"], r2["overall_concern"])
        self.assertEqual(r1["ml_prediction"]["risk_score"], r2["ml_prediction"]["risk_score"])
        self.assertEqual(r1["ml_prediction"]["model_confidence"], r2["ml_prediction"]["model_confidence"])

    def test_24_dynamic_risk_scoring_and_prioritization(self):
        p_low = self._base_patient(age=28, conditions=[], allergies=[])
        m_low = [{"medicine_name": "Metformin", "strength": "500 mg", "prescribed_dosage": "500 mg", "actual_dosage": "500 mg", "frequency": "Once daily"}]
        r_low = clinical_verification_service.run_full_clinical_assessment(p_low, m_low, [], [])["risk_scoring"]

        r_missing = clinical_verification_service.run_full_clinical_assessment({"name": "Incomplete"}, [{"medicine_name": "UnknownNovelCompoundXYZ"}], [], [])["risk_scoring"]
        self.assertGreater(r_missing["overall_risk_score"], r_low["overall_risk_score"])

        m_major = [
            {"medicine_name": "Warfarin", "strength": "5 mg", "prescribed_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Aspirin", "strength": "81 mg", "prescribed_dosage": "81 mg", "frequency": "Once daily"},
        ]
        r_major = clinical_verification_service.run_full_clinical_assessment(self._base_patient(age=68), m_major, [], [])["risk_scoring"]
        self.assertGreaterEqual(r_major["overall_risk_score"], 65.0)
        self.assertIn(r_major["risk_level"], ("High", "Critical"))

        r_crit = clinical_verification_service.run_full_clinical_assessment(p_low, m_low, [], [{"symptom_name": "Chest pain", "severity": "Severe"}])["risk_scoring"]
        self.assertGreaterEqual(r_crit["overall_risk_score"], 85.0)
        self.assertEqual(r_crit["risk_level"], "Critical")


if __name__ == "__main__":
    unittest.main()
