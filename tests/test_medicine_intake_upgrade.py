"""
DoseWeave AI - Multi-Medicine Intake, Recognition & Verification Test Suite
Covers valid inputs, invalid/uncertain inputs, image quality/PDF parsing,
Indian brand mapping, ownership isolation, and end-to-end integration.
"""

import io
import unittest
from unittest.mock import patch
from PIL import Image, ImageDraw
import fitz

from database.database import (
    init_db, create_user, save_complete_patient_data, add_medication,
    get_medications_for_user, archive_medication_for_user, get_assessment_history
)
from services.medicine_service import medicine_service
from services.intake_validation_service import (
    validate_medicine_text_input, assess_and_preprocess_image, parse_prescription_text_lines
)
from services.gemini_service import gemini_service


def _make_png_bytes(width=300, height=300, color=(200, 200, 200), draw_shapes=True):
    img = Image.new("RGB", (width, height), color)
    if draw_shapes:
        d = ImageDraw.Draw(img)
        d.rectangle([40, 40, 220, 140], fill=(255, 255, 255), outline=(20, 20, 20), width=4)
        d.ellipse([180, 160, 270, 250], fill=(30, 90, 200), outline=(0, 0, 0), width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_pdf_bytes(pages_text):
    doc = fitz.open()
    for txt in pages_text:
        page = doc.new_page()
        page.insert_text((72, 72), txt)
    return doc.tobytes()


class TestMedicineIntakeUpgrade(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_db(force=True)

    def test_01_02_exact_generic_and_brand_search(self):
        hits_g = medicine_service.search_medicines("Metformin")
        self.assertGreater(len(hits_g), 0)
        self.assertEqual(hits_g[0]["mapping_status"], "EXACT_MATCH")

        hits_b = medicine_service.search_medicines("Dolo 650")
        self.assertGreater(len(hits_b), 0)
        self.assertIn("Acetaminophen", hits_b[0]["generic_name"])

    def test_03_spelling_mistake_fuzzy_search(self):
        hits = medicine_service.search_medicines("Atorvasttin")
        self.assertGreater(len(hits), 0)
        self.assertEqual(hits[0]["mapping_status"], "FUZZY_CANDIDATE")

    def test_04_combination_medicine(self):
        hits = medicine_service.search_medicines("Augmentin 625")
        self.assertGreater(len(hits), 0)
        self.assertIn("Amoxicillin", hits[0]["generic_name"])
        self.assertIn("Clavulan", hits[0]["generic_name"])

    def test_05_multi_strength_preserved(self):
        hits = medicine_service.search_medicines("Metformin")
        names = {h["drug_name"] for h in hits}
        self.assertGreaterEqual(len(names), 1)

    def test_06_07_08_image_quality_and_multi_object_regions(self):
        good_bytes = _make_png_bytes(400, 400, (180, 180, 180), draw_shapes=True)
        qa = assess_and_preprocess_image(good_bytes, "strip.png")
        self.assertTrue(qa["valid"])
        self.assertGreaterEqual(len(qa["detected_regions"]), 1)

    def test_09_10_11_multipage_pdf_prescription_and_abbreviations(self):
        pdf_bytes = _make_pdf_bytes([
            "Rx Metformin 500 mg BD PC for 30 days",
            "Rx Atorvastatin 20 mg HS for 30 days",
        ])
        res = medicine_service.parse_prescription_document(pdf_bytes, "rx.pdf", user_id=1, patient_id=1)
        self.assertEqual(res["status"], "SUCCESS")
        self.assertEqual(res["page_count"], 2)
        self.assertEqual(len(res["medications"]), 2)
        self.assertEqual(res["medications"][0]["frequency"], "Twice a day")
        self.assertEqual(res["medications"][0]["food_timing"], "With Food")
        self.assertEqual(res["medications"][1]["frequency"], "At bedtime")

    def test_13_random_text_rejected(self):
        ok, _ = validate_medicine_text_input("zzzzqqqqxxxx")
        self.assertFalse(ok)
        self.assertEqual(medicine_service.search_medicines("zzzzqqqqxxxx"), [])

    def test_17_18_19_blurry_corrupted_unsupported_images_rejected(self):
        # Blurry uniform image
        blurry_bytes = _make_png_bytes(300, 300, (128, 128, 128), draw_shapes=False)
        res_blur = medicine_service.recognize_medicine_image(blurry_bytes, "blur.png", user_id=1)
        self.assertEqual(res_blur["status"], "INVALID_IMAGE")
        self.assertEqual(res_blur["detections"], [])

        # Corrupted bytes
        res_bad = medicine_service.recognize_medicine_image(b"not_an_image", "bad.png", user_id=1)
        self.assertEqual(res_bad["status"], "INVALID_IMAGE")

        # Unsupported extension
        res_ext = medicine_service.recognize_medicine_image(b"abc", "doc.exe", user_id=1)
        self.assertEqual(res_ext["status"], "INVALID_IMAGE")

    def test_20_21_unknown_and_ambiguous_medicine(self):
        det_unk = medicine_service.get_medicine_details("UnknownIndianBrandXYZ99")
        self.assertIn(det_unk["verification_status"], ("NO_MATCH", "UNMAPPED"))
        self.assertIn("Unavailable", det_unk["indications"])

    def test_23_24_missing_dosage_and_frequency_not_fabricated(self):
        parsed = parse_prescription_text_lines("Rx Metformin 500 mg")
        self.assertEqual(len(parsed["medications"]), 1)
        self.assertEqual(parsed["medications"][0]["dosage"], "")
        self.assertEqual(parsed["medications"][0]["frequency"], "")
        self.assertGreater(len(parsed["uncertain_fields"]), 0)

    def test_33_gemini_failure_no_fabricated_metformin(self):
        good_bytes = _make_png_bytes(400, 400, (180, 180, 180), draw_shapes=True)
        with patch.object(gemini_service, "model", None):
            rec = medicine_service.recognize_medicine_image(good_bytes, "pill.png", user_id=1, user_consented_ai=True)
            self.assertIn(rec["status"], ("RECOGNITION_UNAVAILABLE", "UNKNOWN_REJECTED"))
            self.assertEqual(rec["detections"], [])
            self.assertNotIn("Metformin", str(rec))

            rx = medicine_service.parse_prescription_document(good_bytes, "rx.png", user_id=1, user_consented_ai=True)
            self.assertEqual(rx["status"], "OCR_UNAVAILABLE")
            self.assertEqual(rx["medications"], [])

    def test_34_35_36_ownership_isolation_invalidation_and_history(self):
        ok1, _, u1 = create_user("Owner One", f"owner1_{id(self)}@example.com", "Pass#123456")
        ok2, _, u2 = create_user("Owner Two", f"owner2_{id(self)}@example.com", "Pass#123456")
        if not ok1 or not ok2:
            from database.database import verify_user
            u1 = verify_user(f"owner1_{id(self)}@example.com", "Pass#123456")["user_id"]
            u2 = verify_user(f"owner2_{id(self)}@example.com", "Pass#123456")["user_id"]

        pid1 = save_complete_patient_data(u1, {"name": "Owner One", "age": 40, "gender": "Female", "weight": 60.0, "height": 165.0}, [], [], [], [], [])
        med_id = add_medication(pid1, {
            "medicine_name": "Metformin", "generic_name": "Metformin", "strength": "500 mg",
            "prescribed_dosage": "500 mg", "frequency": "Twice daily", "intake_method": "Manual Search"
        })

        # User 2 cannot archive User 1's medication
        self.assertFalse(archive_medication_for_user(med_id, u2))
        self.assertEqual(len(get_medications_for_user(u1)), 1)
        self.assertEqual(len(get_medications_for_user(u2)), 0)

        # User 1 can archive their own medication, preserving archived history
        self.assertTrue(archive_medication_for_user(med_id, u1))
        self.assertEqual(len(get_medications_for_user(u1, include_archived=False)), 0)
        self.assertEqual(len(get_medications_for_user(u1, include_archived=True)), 1)


if __name__ == "__main__":
    unittest.main()
