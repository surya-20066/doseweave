"""
DoseWeave AI - Mandatory 12-Scenario Scheduling & Recommendation Test Suite
"""

import json
import unittest
from unittest.mock import patch

from database.database import init_db, create_or_update_schedule, create_user, save_complete_patient_data
from services.scheduling_engine import (
    scheduling_engine,
    OUTCOME_FULLY_SCHEDULABLE,
    OUTCOME_SCHEDULABLE_WITH_ADJUSTMENTS,
    OUTCOME_PARTIALLY_SCHEDULABLE,
    OUTCOME_CLINICAL_REVIEW_REQUIRED,
    OUTCOME_INSUFFICIENT_INFORMATION,
)
from services.interaction_schema import normalize_interaction_record, CLASS_CONTRAINDICATED, CLASS_TIME_RESOLVABLE, CLASS_NON_TIME_RESOLVABLE
from services.recommendation_service import recommendation_service
from services.gemini_service import gemini_service


class TestSchedulingUpgrade(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def _patient(self, **kwargs):
        p = {
            "id": 1,
            "name": "Test Patient",
            "age": 55,
            "gender": "Female",
            "wakeup_time": "07:00",
            "bedtime": "22:00",
            "breakfast_time": "08:00",
            "lunch_time": "13:00",
            "dinner_time": "20:00",
            "conditions": [],
        }
        p.update(kwargs)
        return p

    def test_01_levothyroxine_plus_calcium(self):
        meds = [
            {"medicine_name": "Levothyroxine", "generic_name": "Levothyroxine", "prescribed_dosage": "50 mcg", "frequency": "Once daily"},
            {"medicine_name": "Calcium Carbonate", "generic_name": "Calcium Carbonate", "prescribed_dosage": "500 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertEqual(res["outcome"], OUTCOME_SCHEDULABLE_WITH_ADJUSTMENTS)
        self.assertTrue(res["auto_activate_allowed"])
        self.assertGreater(len(res["applied_timing_constraints"]), 0)
        doses = {d["medicine_name"]: d["raw_minutes"] for d in res["scheduled_doses"]}
        self.assertGreaterEqual(abs(doses["Calcium Carbonate"] - doses["Levothyroxine"]), 240)

    def test_02_warfarin_plus_ibuprofen(self):
        meds = [
            {"medicine_name": "Warfarin", "generic_name": "Warfarin", "prescribed_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Ibuprofen", "generic_name": "Ibuprofen", "prescribed_dosage": "400 mg", "frequency": "Twice daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(conditions=["GI bleeding history"]), meds)
        self.assertIn(res["outcome"], (OUTCOME_CLINICAL_REVIEW_REQUIRED, OUTCOME_PARTIALLY_SCHEDULABLE))
        self.assertFalse(res["auto_activate_allowed"])
        recs = recommendation_service.generate_scheduling_recommendations(res, self._patient(conditions=["GI bleeding history"]), meds)
        self.assertTrue(any("bleed" in (r.get("patient_factors", "") + r.get("summary", "")).lower() for r in recs))

    def test_03_sildenafil_plus_nitroglycerin_contraindicated(self):
        meds = [
            {"medicine_name": "Sildenafil", "generic_name": "Sildenafil", "prescribed_dosage": "50 mg", "frequency": "Once daily"},
            {"medicine_name": "Nitroglycerin", "generic_name": "Nitroglycerin", "prescribed_dosage": "0.4 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertEqual(res["outcome"], OUTCOME_CLINICAL_REVIEW_REQUIRED)
        self.assertFalse(res["auto_activate_allowed"])
        self.assertTrue(any(c["classification"] == CLASS_CONTRAINDICATED for c in res["classified_interactions"]))

    def test_04_multiple_medicines_no_timing_conflict(self):
        meds = [
            {"medicine_name": "Metformin", "generic_name": "Metformin", "prescribed_dosage": "500 mg", "frequency": "Twice daily"},
            {"medicine_name": "Atorvastatin", "generic_name": "Atorvastatin", "prescribed_dosage": "20 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertEqual(res["outcome"], OUTCOME_FULLY_SCHEDULABLE)
        self.assertTrue(res["auto_activate_allowed"])
        self.assertEqual(len(res["scheduled_doses"]), 3)

    def test_05_mixed_interaction_types_provisional(self):
        meds = [
            {"medicine_name": "Levothyroxine", "generic_name": "Levothyroxine", "prescribed_dosage": "50 mcg", "frequency": "Once daily"},
            {"medicine_name": "Calcium Carbonate", "generic_name": "Calcium Carbonate", "prescribed_dosage": "500 mg", "frequency": "Once daily"},
            {"medicine_name": "Warfarin", "generic_name": "Warfarin", "prescribed_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Ibuprofen", "generic_name": "Ibuprofen", "prescribed_dosage": "400 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertEqual(res["outcome"], OUTCOME_PARTIALLY_SCHEDULABLE)
        self.assertFalse(res["auto_activate_allowed"])
        classes = {c["classification"] for c in res["classified_interactions"]}
        self.assertIn(CLASS_TIME_RESOLVABLE, classes)
        self.assertIn(CLASS_NON_TIME_RESOLVABLE, classes)

    def test_06_unknown_or_ambiguous_medicine(self):
        meds = [
            {"medicine_name": "UnknownMysteryPill999", "prescribed_dosage": "10 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertEqual(res["outcome"], OUTCOME_INSUFFICIENT_INFORMATION)
        self.assertFalse(res["auto_activate_allowed"])
        self.assertGreater(len(res["unresolved_information"]), 0)

    def test_07_multiple_daily_doses_midnight_crossing(self):
        meds = [
            {"medicine_name": "Metformin", "generic_name": "Metformin", "prescribed_dosage": "500 mg", "frequency": "Every 8 hours"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertEqual(len(res["scheduled_doses"]), 3)
        times = sorted(d["raw_minutes"] for d in res["scheduled_doses"])
        self.assertEqual(times[1] - times[0], 480)
        self.assertEqual(times[2] - times[1], 480)

    def test_08_missing_interaction_record_fields_no_pair_keyerror(self):
        # Simulate partial dict without 'pair', 'description', or 'clinical_warning'
        partial = {"drug_a": "Warfarin", "drug_b": "Aspirin", "severity": "Major"}
        norm = normalize_interaction_record(partial)
        self.assertEqual(norm["pair"], "Warfarin + Aspirin")
        self.assertIn("description", norm)
        self.assertIn("clinical_warning", norm)
        norm_empty = normalize_interaction_record(None)
        self.assertIn("pair", norm_empty)

    def test_09_gemini_api_failure_graceful(self):
        meds = [
            {"medicine_name": "Warfarin", "generic_name": "Warfarin", "prescribed_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Ibuprofen", "generic_name": "Ibuprofen", "prescribed_dosage": "400 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        recs = recommendation_service.generate_scheduling_recommendations(res, self._patient(), meds)
        self.assertGreater(len(recs), 0)
        with patch.object(gemini_service, "model", None):
            exp = gemini_service.explain_scheduling_and_conflicts(res, recs, self._patient())
            self.assertFalse(exp["available"])

    def test_10_patient_info_changes_recalculate(self):
        meds = [
            {"medicine_name": "Warfarin", "generic_name": "Warfarin", "prescribed_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Ibuprofen", "generic_name": "Ibuprofen", "prescribed_dosage": "400 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        r_no_bleed = recommendation_service.generate_scheduling_recommendations(res, self._patient(conditions=[]), meds)
        r_bleed = recommendation_service.generate_scheduling_recommendations(res, self._patient(conditions=["Bleeding disorder"]), meds)
        self.assertNotEqual(r_no_bleed[0].get("patient_factors"), r_bleed[0].get("patient_factors"))

    def test_11_infeasible_scheduling_constraints(self):
        # A bisphosphonate (0.5h before all) + every 4h drug + levothyroxine + calcium
        meds = [
            {"medicine_name": "Levothyroxine", "generic_name": "Levothyroxine", "prescribed_dosage": "50 mcg", "frequency": "Once daily"},
            {"medicine_name": "Calcium Carbonate", "generic_name": "Calcium Carbonate", "prescribed_dosage": "500 mg", "frequency": "Every 6 hours"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(), meds)
        self.assertGreater(len(res["infeasible_reasons"]), 0)
        self.assertEqual(res["outcome"], OUTCOME_CLINICAL_REVIEW_REQUIRED)
        self.assertFalse(res["auto_activate_allowed"])

    def test_12_schedule_activation_bypass_blocked(self):
        ok, _, uid = create_user("Bypass Tester", f"bypass_{id(self)}@example.com", "Pass#123456")
        if not ok:
            # Already exists from prior run
            from database.database import verify_user
            u = verify_user(f"bypass_{id(self)}@example.com", "Pass#123456")
            uid = u["user_id"]
        pid = save_complete_patient_data(
            uid, {"name": "Bypass Tester", "age": 50, "gender": "Male", "weight": 75.0, "height": 175.0},
            [], [], [{"medicine_name": "Warfarin", "strength": "5 mg", "prescribed_dosage": "5 mg", "actual_dosage": "5 mg", "frequency": "Once daily"}], [], []
        )
        meds = [
            {"medicine_name": "Warfarin", "generic_name": "Warfarin", "prescribed_dosage": "5 mg", "frequency": "Once daily"},
            {"medicine_name": "Ibuprofen", "generic_name": "Ibuprofen", "prescribed_dosage": "400 mg", "frequency": "Once daily"},
        ]
        res = scheduling_engine.generate_schedule(self._patient(id=pid), meds)
        with self.assertRaises(ValueError):
            create_or_update_schedule(
                patient_id=pid,
                user_id=uid,
                schedule_name="Blocked Schedule",
                status="active",
                schedule_data_json=json.dumps(res),
                conflict_warnings_json=json.dumps(res["unresolvable_conflicts"]),
                doses=res["scheduled_doses"],
            )


if __name__ == "__main__":
    unittest.main()
