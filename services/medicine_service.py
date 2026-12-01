"""
DoseWeave - Verified Medicine Information, Search, Recognition & Normalization Service
- Dynamic clinical search across RxNorm (clinical_knowledge.db), verified monographs, and Indian brand mappings
- Controlled fuzzy typo matching (rapidfuzz) and strict invalid-input rejection
- Image quality validation, preprocessing, and multi-object region proposals (OpenCV)
- Multi-page PDF & image prescription extraction (PyMuPDF + abbreviation parser + optional Gemini Vision)
- Zero fabricated fallbacks: never invents Metformin, dosages, frequencies, or fake confidence scores
"""

import json
import os
import re
from typing import List, Dict, Any, Optional, Tuple

from database.database import (
    get_cached_drug_info,
    save_recognition_record,
    save_prescription_record,
)
from services.clinical_knowledge_service import clinical_knowledge_service
from services.intake_validation_service import (
    validate_medicine_text_input,
    parse_prescription_text_lines,
)
from utils.logging_config import logger


# Curated Verified Indian Brand Reference (explicitly scoped; does not claim exhaustive coverage)
INDIAN_BRAND_REFERENCE: Dict[str, Dict[str, Any]] = {
    "dolo 650": {"brand_name": "Dolo 650", "generic_name": "Acetaminophen", "ingredients": ["Acetaminophen (Paracetamol)"], "strength": "650 mg", "dosage_form": "Tablet", "manufacturer": "Micro Labs Ltd (India)"},
    "dolo": {"brand_name": "Dolo", "generic_name": "Acetaminophen", "ingredients": ["Acetaminophen (Paracetamol)"], "strength": "500 mg / 650 mg", "dosage_form": "Tablet", "manufacturer": "Micro Labs Ltd (India)"},
    "crocin": {"brand_name": "Crocin", "generic_name": "Acetaminophen", "ingredients": ["Acetaminophen (Paracetamol)"], "strength": "500 mg / 650 mg", "dosage_form": "Tablet", "manufacturer": "Haleon / GSK (India)"},
    "calpol": {"brand_name": "Calpol", "generic_name": "Acetaminophen", "ingredients": ["Acetaminophen (Paracetamol)"], "strength": "500 mg / 650 mg", "dosage_form": "Tablet", "manufacturer": "GSK (India)"},
    "glycomet": {"brand_name": "Glycomet", "generic_name": "Metformin", "ingredients": ["Metformin Hydrochloride"], "strength": "500 mg / 850 mg", "dosage_form": "Tablet", "manufacturer": "USV Pvt Ltd (India)"},
    "glycomet gp": {"brand_name": "Glycomet-GP", "generic_name": "Metformin / Glimepiride", "ingredients": ["Metformin Hydrochloride", "Glimepiride"], "strength": "500 mg / 1 mg or 2 mg", "dosage_form": "Tablet", "manufacturer": "USV Pvt Ltd (India)"},
    "pan 40": {"brand_name": "Pan 40", "generic_name": "Pantoprazole", "ingredients": ["Pantoprazole Sodium"], "strength": "40 mg", "dosage_form": "Tablet", "manufacturer": "Alkem Laboratories (India)"},
    "pan d": {"brand_name": "Pan-D", "generic_name": "Pantoprazole / Domperidone", "ingredients": ["Pantoprazole", "Domperidone"], "strength": "40 mg / 30 mg", "dosage_form": "Capsule SR", "manufacturer": "Alkem Laboratories (India)"},
    "augmentin 625": {"brand_name": "Augmentin 625 Duo", "generic_name": "Amoxicillin / Clavulanate", "ingredients": ["Amoxicillin", "Clavulanic Acid"], "strength": "500 mg / 125 mg", "dosage_form": "Tablet", "manufacturer": "GSK (India)"},
    "ecosprin 75": {"brand_name": "Ecosprin 75", "generic_name": "Aspirin", "ingredients": ["Aspirin (Acetylsalicylic Acid)"], "strength": "75 mg", "dosage_form": "Enteric-Coated Tablet", "manufacturer": "USV Pvt Ltd (India)"},
    "ecosprin": {"brand_name": "Ecosprin", "generic_name": "Aspirin", "ingredients": ["Aspirin (Acetylsalicylic Acid)"], "strength": "75 mg / 150 mg", "dosage_form": "Tablet", "manufacturer": "USV Pvt Ltd (India)"},
    "telma 40": {"brand_name": "Telma 40", "generic_name": "Telmisartan", "ingredients": ["Telmisartan"], "strength": "40 mg", "dosage_form": "Tablet", "manufacturer": "Glenmark (India)"},
    "atorva": {"brand_name": "Atorva", "generic_name": "Atorvastatin", "ingredients": ["Atorvastatin"], "strength": "10 mg / 20 mg / 40 mg", "dosage_form": "Tablet", "manufacturer": "Zydus Cadila (India)"},
    "shelcal 500": {"brand_name": "Shelcal 500", "generic_name": "Calcium Carbonate / Vitamin D3", "ingredients": ["Calcium Carbonate", "Cholecalciferol (Vitamin D3)"], "strength": "500 mg / 250 IU", "dosage_form": "Tablet", "manufacturer": "Torrent Pharma (India)"},
    "thyronorm": {"brand_name": "Thyronorm", "generic_name": "Levothyroxine", "ingredients": ["Levothyroxine Sodium"], "strength": "25–150 mcg", "dosage_form": "Tablet", "manufacturer": "Abbott (India)"},
    "amlokind": {"brand_name": "Amlokind", "generic_name": "Amlodipine", "ingredients": ["Amlodipine Besylate"], "strength": "5 mg / 10 mg", "dosage_form": "Tablet", "manufacturer": "Mankind Pharma (India)"},
    "combiflam": {"brand_name": "Combiflam", "generic_name": "Ibuprofen / Acetaminophen", "ingredients": ["Ibuprofen", "Paracetamol"], "strength": "400 mg / 325 mg", "dosage_form": "Tablet", "manufacturer": "Sanofi (India)"},
    "azithral": {"brand_name": "Azithral", "generic_name": "Azithromycin", "ingredients": ["Azithromycin"], "strength": "500 mg", "dosage_form": "Tablet", "manufacturer": "Alembic Pharma (India)"},
    "allegra": {"brand_name": "Allegra", "generic_name": "Fexofenadine", "ingredients": ["Fexofenadine Hydrochloride"], "strength": "120 mg / 180 mg", "dosage_form": "Tablet", "manufacturer": "Sanofi (India)"},
    "montair lc": {"brand_name": "Montair LC", "generic_name": "Montelukast / Levocetirizine", "ingredients": ["Montelukast", "Levocetirizine"], "strength": "10 mg / 5 mg", "dosage_form": "Tablet", "manufacturer": "Cipla (India)"},
    "disprin": {"brand_name": "Disprin", "generic_name": "Aspirin", "ingredients": ["Aspirin"], "strength": "325 mg", "dosage_form": "Effervescent Tablet", "manufacturer": "Reckitt (India)"},
}

# Verified Clinical Drug Monograph Database (Evidence-Based Reference)
VERIFIED_DRUG_MONOGRAPHS = {
    "metformin": {
        "drug_name": "Metformin",
        "generic_name": "Metformin Hydrochloride",
        "brand_names": ["Glucophage", "Fortamet", "Glumetza", "Glycomet"],
        "drug_class": "Biguanide Antidiabetic Agent",
        "indications": "First-line management of Type 2 Diabetes Mellitus; decreases hepatic glucose production and intestinal glucose absorption.",
        "standard_dosage": "Starting: 500 mg orally twice daily with meals or 850 mg once daily.",
        "administration_guidance": "Administer with or immediately after meals to reduce GI adverse effects. Extended-release tablets must be swallowed whole.",
        "contraindications": "Severe renal impairment (eGFR < 30 mL/min/1.73 m²), acute metabolic acidosis, or diabetic ketoacidosis.",
        "common_side_effects": "Diarrhea, nausea, vomiting, abdominal discomfort, metallic taste, and long-term vitamin B12 deficiency.",
        "food_interactions": "Excessive alcohol intake elevates lactic acidosis risk.",
        "source_attribution": "U.S. FDA Approved Product Labeling (DailyMed) & ADA Standards of Care",
    },
    "lisinopril": {
        "drug_name": "Lisinopril",
        "generic_name": "Lisinopril",
        "brand_names": ["Prinivil", "Zestril"],
        "drug_class": "ACE Inhibitor",
        "indications": "Hypertension, heart failure, and post-acute myocardial infarction survival.",
        "standard_dosage": "Hypertension: 10 mg once daily initially; maintenance 20–40 mg daily.",
        "administration_guidance": "May be taken once daily with or without food; monitor serum creatinine and potassium.",
        "contraindications": "Pregnancy (fetal toxicity), history of ACE-inhibitor angioedema, concurrent sacubitril/valsartan within 36h.",
        "common_side_effects": "Dry cough, dizziness, headache, hypotension, hyperkalemia.",
        "food_interactions": "High-potassium salt substitutes/supplements may cause hyperkalemia.",
        "source_attribution": "U.S. FDA Product Label & ACC/AHA Hypertension Guidelines",
    },
    "atorvastatin": {
        "drug_name": "Atorvastatin",
        "generic_name": "Atorvastatin Calcium",
        "brand_names": ["Lipitor", "Atorva"],
        "drug_class": "HMG-CoA Reductase Inhibitor (Statin)",
        "indications": "Prevention of cardiovascular events and reduction of LDL-C and triglycerides.",
        "standard_dosage": "10 to 80 mg orally once daily.",
        "administration_guidance": "Take orally once daily at any time, preferably evening, with or without food.",
        "contraindications": "Active liver disease, unexplained persistent transaminase elevations, pregnancy/lactation.",
        "common_side_effects": "Myalgia, arthralgia, diarrhea, dyspepsia, elevated transaminases.",
        "food_interactions": "Large quantities of grapefruit juice increase serum atorvastatin levels.",
        "source_attribution": "FDA DailyMed Drug Label & ACC/AHA Cholesterol Guidelines",
    },
    "amlodipine": {
        "drug_name": "Amlodipine",
        "generic_name": "Amlodipine Besylate",
        "brand_names": ["Norvasc", "Amlokind"],
        "drug_class": "Dihydropyridine Calcium Channel Blocker",
        "indications": "Hypertension and chronic stable or vasospastic angina.",
        "standard_dosage": "5 mg once daily (max 10 mg daily).",
        "administration_guidance": "Take once daily with or without food.",
        "contraindications": "Known hypersensitivity or severe hypotension.",
        "common_side_effects": "Peripheral ankle edema, flushing, dizziness, palpitations.",
        "food_interactions": "Excessive grapefruit juice may modestly increase levels.",
        "source_attribution": "FDA Package Insert & Clinical Pharmacology Monograph",
    },
    "levothyroxine": {
        "drug_name": "Levothyroxine",
        "generic_name": "Levothyroxine Sodium",
        "brand_names": ["Synthroid", "Euthyrox", "Thyronorm"],
        "drug_class": "Thyroid Hormone Replacement",
        "indications": "Hypothyroidism replacement therapy and pituitary TSH suppression.",
        "standard_dosage": "Individualized by TSH; typical full replacement ~1.6 mcg/kg/day.",
        "administration_guidance": "Take once daily in the morning on an empty stomach with water, 30–60 minutes before breakfast.",
        "contraindications": "Uncorrected adrenal insufficiency, untreated thyrotoxicosis, acute MI.",
        "common_side_effects": "Symptoms of hyperthyroidism if over-replaced (palpitations, tremors, insomnia).",
        "food_interactions": "Calcium, iron, and coffee reduce absorption; separate by at least 4 hours.",
        "source_attribution": "ATA Hypothyroidism Guidelines & FDA Approved Labeling",
    },
    "omeprazole": {
        "drug_name": "Omeprazole",
        "generic_name": "Omeprazole Magnesium",
        "brand_names": ["Prilosec", "Losec"],
        "drug_class": "Proton Pump Inhibitor (PPI)",
        "indications": "GERD, erosive esophagitis, gastric/duodenal ulcers.",
        "standard_dosage": "20 to 40 mg orally once daily.",
        "administration_guidance": "Take 30–60 minutes before a meal (preferably breakfast); swallow whole.",
        "contraindications": "Concomitant rilpivirine or hypersensitivity to benzimidazoles.",
        "common_side_effects": "Headache, abdominal pain, constipation, long-term hypomagnesemia.",
        "food_interactions": "Food delays absorption; take before meal.",
        "source_attribution": "ACG Guidelines & FDA Product Monograph",
    },
    "ciprofloxacin": {
        "drug_name": "Ciprofloxacin",
        "generic_name": "Ciprofloxacin Hydrochloride",
        "brand_names": ["Cipro"],
        "drug_class": "Fluoroquinolone Antibacterial",
        "indications": "Urinary tract infections, pyelonephritis, bacterial infections.",
        "standard_dosage": "250 to 750 mg every 12 hours.",
        "administration_guidance": "Separate from calcium, dairy, iron, or antacids by 2h before or 4h after.",
        "contraindications": "Concomitant tizanidine; FDA Boxed Warning for tendinitis/neuropathy.",
        "common_side_effects": "Nausea, diarrhea, dizziness, photosensitivity, QT prolongation.",
        "food_interactions": "Dairy and calcium-fortified drinks decrease absorption.",
        "source_attribution": "FDA Black Box Warning & IDSA Guidelines",
    },
    "ibuprofen": {
        "drug_name": "Ibuprofen",
        "generic_name": "Ibuprofen",
        "brand_names": ["Advil", "Motrin", "Brufen"],
        "drug_class": "NSAID",
        "indications": "Pain, fever, and inflammatory conditions.",
        "standard_dosage": "200–400 mg every 4–6 hours (OTC max 1200 mg/day).",
        "administration_guidance": "Take with food or milk to reduce GI irritation.",
        "contraindications": "CABG perioperative period, active GI bleeding/ulcer, severe renal failure.",
        "common_side_effects": "Dyspepsia, GI bleeding risk, fluid retention, renal injury.",
        "food_interactions": "Alcohol increases GI bleeding risk.",
        "source_attribution": "FDA Approved Labeling & AHA Advisory",
    },
    "paracetamol": {
        "drug_name": "Paracetamol",
        "generic_name": "Acetaminophen",
        "brand_names": ["Tylenol", "Panadol", "Calpol", "Crocin", "Dolo 650"],
        "drug_class": "Analgesic & Antipyretic",
        "indications": "Mild-to-moderate pain and fever.",
        "standard_dosage": "500–1000 mg every 4–6 hours (max 4000 mg/day in healthy adults).",
        "administration_guidance": "May be taken with or without food; avoid duplicate acetaminophen products.",
        "contraindications": "Severe active hepatic impairment.",
        "common_side_effects": "Well tolerated at therapeutic doses; hepatotoxicity in overdose.",
        "food_interactions": "Concurrent heavy alcohol increases hepatotoxicity risk.",
        "source_attribution": "FDA Acetaminophen Safety Standards & WHO Essential Medicines",
    },
    "warfarin": {
        "drug_name": "Warfarin",
        "generic_name": "Warfarin Sodium",
        "brand_names": ["Coumadin", "Jantoven"],
        "drug_class": "Vitamin K Antagonist Anticoagulant",
        "indications": "DVT/PE prophylaxis and treatment, atrial fibrillation stroke prevention.",
        "standard_dosage": "Individualized by INR (typically target 2.0–3.0).",
        "administration_guidance": "Take once daily at the same time; maintain consistent Vitamin K intake.",
        "contraindications": "Active major bleeding, pregnancy.",
        "common_side_effects": "Bleeding/hemorrhage, bruising.",
        "food_interactions": "Vitamin K-rich foods (spinach, kale), cranberry juice, and alcohol alter INR.",
        "source_attribution": "FDA Black Box Warning & CHEST Guidelines",
    },
}


class MedicineService:
    def __init__(self):
        self._typo_vocab_cache = None

    def _get_typo_vocab(self) -> List[str]:
        if self._typo_vocab_cache is not None:
            return self._typo_vocab_cache
        vocab = set(VERIFIED_DRUG_MONOGRAPHS.keys()) | set(INDIAN_BRAND_REFERENCE.keys())
        for m in VERIFIED_DRUG_MONOGRAPHS.values():
            vocab.add(m["generic_name"].lower())
            for b in m.get("brand_names", []):
                vocab.add(b.lower())
        conn = clinical_knowledge_service._get_conn()
        if conn:
            try:
                cur = conn.cursor()
                cur.execute("SELECT DISTINCT name_norm FROM drug_master WHERE term_type IN ('IN','PIN','BN') LIMIT 4000")
                for r in cur.fetchall():
                    if r["name_norm"]:
                        vocab.add(r["name_norm"])
            except Exception:
                pass
            finally:
                conn.close()
        self._typo_vocab_cache = sorted(vocab)
        return self._typo_vocab_cache

    def search_medicines(self, query: str, limit: int = 12) -> List[Dict[str, Any]]:
        """
        Dynamic, ranked medicine search across:
        1. Curated verified monographs & Indian brands
        2. RxNorm / clinical_knowledge.db (name, ingredient, strength, RxCUI)
        3. Controlled fuzzy matching (rapidfuzz) for minor spelling mistakes
        Returns empty list on invalid input (or if no query, top curated references).
        """
        q_raw = (query or "").strip()
        if not q_raw:
            return [
                {
                    "drug_name": m["drug_name"],
                    "brand_name": ", ".join(m.get("brand_names", [])),
                    "generic_name": m["generic_name"],
                    "drug_class": m["drug_class"],
                    "indications": m["indications"],
                    "standard_dosage": m["standard_dosage"],
                    "administration_guidance": m["administration_guidance"],
                    "contraindications": m["contraindications"],
                    "source_attribution": m["source_attribution"],
                    "mapping_status": "VERIFIED_MATCH",
                    "rxcui": clinical_knowledge_service.resolve_medicine(m["drug_name"]).get("rxcui"),
                }
                for m in list(VERIFIED_DRUG_MONOGRAPHS.values())[:8]
            ]

        is_valid, _ = validate_medicine_text_input(q_raw)
        if not is_valid:
            return []

        q = q_raw.lower()
        results: List[Dict[str, Any]] = []
        seen_keys = set()

        # 1. Exact & substring match in Indian Brand Reference
        for bk, binfo in INDIAN_BRAND_REFERENCE.items():
            if q == bk or q in bk or q in binfo["generic_name"].lower():
                ident = clinical_knowledge_service.resolve_medicine(binfo["generic_name"].split("/")[0].strip())
                key = f"in_{bk}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    results.append({
                        "drug_name": binfo["brand_name"],
                        "brand_name": binfo["brand_name"],
                        "generic_name": binfo["generic_name"],
                        "active_ingredients": binfo["ingredients"],
                        "strength": binfo["strength"],
                        "dosage_form": binfo["dosage_form"],
                        "manufacturer": binfo["manufacturer"],
                        "rxcui": ident.get("rxcui"),
                        "mapping_status": "EXACT_MATCH" if q == bk else "VERIFIED_MATCH",
                        "drug_class": "Indian Brand Reference",
                        "source_attribution": "DoseWeave Indian Brand Reference + RxNorm",
                    })

        # 2. Exact & substring match in Verified Monographs
        for key_m, mono in VERIFIED_DRUG_MONOGRAPHS.items():
            names = [mono["drug_name"].lower(), mono["generic_name"].lower()] + [b.lower() for b in mono.get("brand_names", [])]
            if any(q == n or q in n for n in names):
                ident = clinical_knowledge_service.resolve_medicine(mono["drug_name"])
                k = f"mono_{key_m}"
                if k not in seen_keys:
                    seen_keys.add(k)
                    results.append({
                        **mono,
                        "brand_name": ", ".join(mono.get("brand_names", [])),
                        "rxcui": ident.get("rxcui"),
                        "mapping_status": "EXACT_MATCH" if any(q == n for n in names) else "VERIFIED_MATCH",
                    })

        # 3. Dynamic query against clinical_knowledge.db (RxNorm drug_master by name or RxCUI)
        conn = clinical_knowledge_service._get_conn()
        if conn:
            try:
                cur = conn.cursor()
                if q_raw.isdigit():
                    cur.execute(
                        "SELECT rxnorm_id, primary_name, term_type, source_dataset FROM drug_master WHERE rxnorm_id = ? LIMIT 8",
                        (q_raw,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT rxnorm_id, primary_name, term_type, source_dataset
                        FROM drug_master
                        WHERE name_norm LIKE ?
                        ORDER BY CASE WHEN name_norm = ? THEN 0 WHEN term_type IN ('IN','PIN') THEN 1 ELSE 2 END, LENGTH(name_norm) ASC
                        LIMIT 15
                        """,
                        (f"%{q}%", q),
                    )
                for r in cur.fetchall():
                    r_dict = dict(r)
                    k = f"rx_{r_dict['rxnorm_id']}_{r_dict['primary_name'].lower()}"
                    if k not in seen_keys:
                        seen_keys.add(k)
                        results.append({
                            "drug_name": r_dict["primary_name"],
                            "brand_name": r_dict["primary_name"] if r_dict.get("term_type") == "BN" else "",
                            "generic_name": r_dict["primary_name"],
                            "rxcui": r_dict["rxnorm_id"],
                            "term_type": r_dict.get("term_type"),
                            "mapping_status": "EXACT_MATCH" if r_dict["primary_name"].lower() == q else "VERIFIED_MATCH",
                            "source_attribution": f"RxNorm ({r_dict['source_dataset']})",
                        })
            except Exception as e:
                logger.warning(f"Knowledge DB search error: {e}")
            finally:
                conn.close()

        # 4. Controlled fuzzy matching (only if no exact/substring hits, for minor spelling mistakes)
        if not results and len(q) >= 4:
            from rapidfuzz import fuzz, process
            vocab = self._get_typo_vocab()
            fuzzy_hits = process.extract(q, vocab, scorer=fuzz.WRatio, limit=5, score_cutoff=78)
            for match_name, score, _ in fuzzy_hits:
                ident = clinical_knowledge_service.resolve_medicine(match_name)
                results.append({
                    "drug_name": ident.get("canonical_name") or match_name.title(),
                    "generic_name": ident.get("generic_name") or match_name.title(),
                    "rxcui": ident.get("rxcui"),
                    "mapping_status": "FUZZY_CANDIDATE",
                    "fuzzy_score": round(float(score), 1),
                    "source_attribution": "Controlled Fuzzy Match (Confirm Identity)",
                })

        # Sort results so EXACT_MATCH always ranks first, followed by VERIFIED_MATCH, then FUZZY_CANDIDATE
        rank_order = {"EXACT_MATCH": 0, "VERIFIED_MATCH": 1, "FUZZY_CANDIDATE": 2}
        results.sort(key=lambda r: (rank_order.get(r.get("mapping_status", "VERIFIED_MATCH"), 3), len(r.get("drug_name", ""))))
        return results[:limit]

    def get_medicine_details(self, drug_name: str) -> Dict[str, Any]:
        """
        Retrieves verified clinical monograph from local monographs, Indian brand ref,
        or clinical_knowledge.db (RxNorm + DailyMed + SIDER + FAERS).
        Never fabricates placeholder clinical descriptions when unmapped.
        """
        q = (drug_name or "").strip().lower()
        if not q:
            return {"drug_name": "", "verification_status": "INVALID_INPUT", "available": False}

        # Check Indian brand reference
        if q in INDIAN_BRAND_REFERENCE:
            binfo = INDIAN_BRAND_REFERENCE[q]
            base_ing = binfo["generic_name"].split("/")[0].strip().lower()
            prof = clinical_knowledge_service.get_medicine_profile(base_ing)
            secs = prof.get("dailymed", {}).get("sections", {})
            return {
                "drug_name": binfo["brand_name"],
                "generic_name": binfo["generic_name"],
                "brand_names": [binfo["brand_name"]],
                "active_ingredients": binfo["ingredients"],
                "strength": binfo["strength"],
                "dosage_form": binfo["dosage_form"],
                "manufacturer": binfo["manufacturer"],
                "rxcui": prof["identity"].get("rxcui"),
                "verification_status": "VERIFIED_MATCH",
                "drug_class": "Indian Brand Reference",
                "indications": secs.get("indications_usage", "See verified DailyMed/prescribing label for active ingredient."),
                "administration_guidance": secs.get("dosage_administration", "Follow prescribed administration instructions."),
                "contraindications": secs.get("contraindications", "Verify contraindications for active ingredients."),
                "common_side_effects": ", ".join(prof.get("sider", {}).get("side_effects", [])[:12]) or "See SIDER/DailyMed.",
                "source_attribution": "DoseWeave Indian Brand Reference + RxNorm/DailyMed/SIDER",
            }

        # Check curated monographs
        for key, mono in VERIFIED_DRUG_MONOGRAPHS.items():
            if key == q or q in mono["generic_name"].lower() or any(q == b.lower() for b in mono.get("brand_names", [])):
                return {**mono, "verification_status": "EXACT_MATCH"}

        # Check clinical_knowledge_service (RxNorm + DailyMed + SIDER + FAERS)
        prof = clinical_knowledge_service.get_medicine_profile(drug_name)
        ident = prof.get("identity", {})
        if ident.get("mapping_status") in ("EXACT", "INGREDIENT_MATCH"):
            secs = prof.get("dailymed", {}).get("sections", {})
            sider_se = prof.get("sider", {}).get("side_effects", [])
            return {
                "drug_name": ident.get("canonical_name") or drug_name,
                "generic_name": ident.get("generic_name") or drug_name,
                "rxcui": ident.get("rxcui"),
                "verification_status": ident.get("mapping_status"),
                "drug_class": f"RxNorm ({ident.get('term_type') or 'Concept'})",
                "indications": secs.get("indications_usage") or "Indications section not available in local DailyMed subset.",
                "standard_dosage": secs.get("dosage_administration") or "Dosage details unavailable; follow written prescription.",
                "administration_guidance": secs.get("dosage_administration") or "Follow written prescription instructions.",
                "contraindications": secs.get("contraindications") or "Contraindications section not available in local DailyMed subset.",
                "common_side_effects": ", ".join(sider_se[:12]) if sider_se else "No SIDER Preferred Terms indexed for this entry.",
                "food_interactions": "Verify food instructions on product packaging.",
                "source_attribution": f"{ident.get('source')} | {prof.get('dailymed', {}).get('source', 'DailyMed')}",
            }

        cached = get_cached_drug_info(q)
        if cached:
            return cached

        # Explicit unmapped state (never fabricate clinical claims)
        return {
            "drug_name": drug_name.strip(),
            "generic_name": None,
            "rxcui": None,
            "verification_status": ident.get("mapping_status", "NO_MATCH"),
            "drug_class": "Unmapped",
            "indications": "Unavailable: medicine not found in RxNorm or DailyMed datasets.",
            "standard_dosage": "Unavailable: verify against physical prescription.",
            "administration_guidance": "Unavailable: confirm exact active ingredient with a pharmacist.",
            "contraindications": "Unavailable: unmapped medicine cannot be automatically screened.",
            "common_side_effects": "Unavailable in SIDER for unmapped medicine.",
            "food_interactions": "Unavailable.",
            "source_attribution": "Not mapped in local clinical datasets",
        }

    def recognize_medicine_image(
        self,
        file_bytes: bytes,
        filename: str,
        user_id: int,
        patient_id: Optional[int] = None,
        user_consented_ai: bool = False,
    ) -> Dict[str, Any]:
        """
        Hybrid medicine image recognition pipeline:
        1. Image quality validation & preprocessing (OpenCV/PIL)
        2. Local RapidOCR packaging/imprint extraction
        3. Local ONNX visual embedding retrieval (Top-K RxCUI candidates + open-set rejection)
        4. Optional consent-gated Gemini Vision OCR
        5. Hybrid evidence fusion (prioritizing verified text/RxNorm over visual similarity alone)
        Never fabricates Metformin or confidence probabilities.
        """
        from services.intake_validation_service import assess_and_preprocess_image
        from services.local_ocr_service import local_ocr_service
        from services.pill_recognition_service import pill_recognition_service
        from services.gemini_service import gemini_service

        qa = assess_and_preprocess_image(file_bytes, filename)
        if not qa.get("valid"):
            return {
                "status": "INVALID_IMAGE",
                "error": qa.get("error"),
                "suggestions": qa.get("suggestions", []),
                "detections": [],
            }

        proc_img = qa["preprocessed_image"]
        regions = qa.get("detected_regions", [])
        quality_meta = {
            "width": qa["width"],
            "height": qa["height"],
            "blur_score": qa["blur_score"],
            "brightness": qa["brightness"],
        }

        # Step 2: Local OCR
        ocr_res = local_ocr_service.extract_text(proc_img)
        ocr_candidates = []
        if ocr_res.get("available") and ocr_res.get("raw_text"):
            for line in ocr_res.get("lines", []):
                if len(line.strip()) >= 3:
                    hits = self.search_medicines(line.strip(), limit=2)
                    for h in hits:
                        if h.get("mapping_status") in ("EXACT_MATCH", "VERIFIED_MATCH"):
                            ocr_candidates.append(h)

        # Step 3: Local ONNX visual embedding retrieval
        vis_res = pill_recognition_service.retrieve_candidates(proc_img, top_k=5)

        # Step 4: Optional Gemini Vision (only when consented & available)
        gemini_detections = []
        gemini_rejection = None
        if user_consented_ai and gemini_service.is_available():
            prompt = """
You are a clinical packaging & tablet OCR assistant. Inspect this image carefully.
First determine if this image actually shows a medicine (tablet, capsule, blister strip, box, or bottle).
If it shows food, a person, a landscape, or a non-medicine object, set "is_medicine": false and "detections": [].
If it shows one or more medicines, extract ONLY clearly visible text/imprints without guessing unreadable fields.
Return strictly valid JSON:
{
  "is_medicine": true,
  "rejection_reason": "",
  "detections": [
    {
      "identified_name": "Printed brand/medicine name or empty if unreadable",
      "generic_name": "Printed generic ingredient or empty",
      "strength": "Printed strength (e.g. 500 mg) or empty (distinguish from quantity/batch/price)",
      "dosage_form": "Tablet/Capsule/Syrup/etc. or empty",
      "manufacturer": "Printed manufacturer or empty",
      "batch_number": "Batch/Lot if visible or empty",
      "expiry_date": "Expiry if visible or empty",
      "visual_markers": "Color, shape, imprint, or visible text"
    }
  ]
}
"""
            try:
                response = gemini_service.model.generate_content([prompt, proc_img])
                text = (response.text or "").strip()
                clean_json = re.search(r"\{.*\}", text, re.DOTALL)
                if clean_json:
                    parsed = json.loads(clean_json.group(0))
                    if not parsed.get("is_medicine", False):
                        gemini_rejection = parsed.get("rejection_reason") or "The uploaded image does not appear to contain a medicine."
                    else:
                        gemini_detections = parsed.get("detections", [])
            except Exception as e:
                logger.warning(f"Gemini vision step failed (continuing with local pipeline): {e}")

        if gemini_rejection:
            return {
                "status": "NOT_A_MEDICINE",
                "error": gemini_rejection,
                "suggestions": ["Upload a clear photo of a medicine strip, box, bottle, or tablet."],
                "quality": quality_meta,
                "detections": [],
            }

        # Step 5: Hybrid Evidence Fusion
        detections = []

        # Priority A: Gemini Vision + RxNorm (when consented & extracted)
        for det in gemini_detections:
            raw_name = (det.get("identified_name") or "").strip()
            if not raw_name:
                continue
            ident = clinical_knowledge_service.resolve_medicine(raw_name)
            in_brand = INDIAN_BRAND_REFERENCE.get(raw_name.lower())
            if in_brand:
                ver_status = "VERIFIED_MATCH"
                gen = in_brand["generic_name"]
                rxcui = clinical_knowledge_service.resolve_medicine(gen.split("/")[0].strip()).get("rxcui")
            elif ident["mapping_status"] in ("EXACT", "INGREDIENT_MATCH"):
                ver_status = "EXACT_MATCH"
                gen = ident["generic_name"]
                rxcui = ident["rxcui"]
            else:
                ver_status = ident["mapping_status"]
                gen = det.get("generic_name") or ""
                rxcui = None

            detections.append({
                **det,
                "generic_name": gen,
                "rxcui": rxcui,
                "verification_status": ver_status,
                "candidates": ident.get("candidates", []),
                "recognition_method": "Gemini Vision + RxNorm",
            })

        # Priority B: Local OCR matches (if Gemini didn't produce detections)
        if not detections and ocr_candidates:
            top_ocr = ocr_candidates[0]
            detections.append({
                "identified_name": top_ocr["drug_name"],
                "generic_name": top_ocr.get("generic_name") or "",
                "strength": top_ocr.get("strength") or (ocr_res["strengths"][0] if ocr_res.get("strengths") else ""),
                "rxcui": top_ocr.get("rxcui"),
                "verification_status": top_ocr.get("mapping_status", "VERIFIED_MATCH"),
                "candidates": [c["drug_name"] for c in ocr_candidates[:5]],
                "visual_markers": f"Local OCR extracted: {', '.join(ocr_res.get('lines', [])[:4])}",
                "recognition_method": f"Local OCR ({ocr_res.get('engine')}) + RxNorm",
            })

        # Priority C: Local ONNX Visual Embedding Retrieval (candidates only, never definitive alone)
        if not detections and vis_res.get("available"):
            if vis_res.get("accepted") and vis_res.get("candidates"):
                top_v = vis_res["candidates"][0]
                ident_v = clinical_knowledge_service.resolve_medicine(top_v["medicine_name"])
                detections.append({
                    "identified_name": top_v["medicine_name"],
                    "generic_name": ident_v.get("generic_name") or "",
                    "strength": "",
                    "rxcui": top_v["rxcui"],
                    "verification_status": "VISUAL_CANDIDATE_CONFIRM_REQUIRED",
                    "candidates": [f"{c['medicine_name']} (RxCUI {c['rxcui']}, sim={c['cosine_similarity']})" for c in vis_res["candidates"]],
                    "visual_markers": f"ONNX {vis_res.get('backbone')} cosine similarity={top_v['cosine_similarity']} (threshold={vis_res.get('rejection_threshold')}). Visual match only — verify physical imprint/label.",
                    "recognition_method": f"Local ONNX Visual Retrieval ({vis_res.get('model_version')})",
                    "cosine_similarity": top_v["cosine_similarity"],
                })
            else:
                return {
                    "status": "UNKNOWN_REJECTED",
                    "error": f"Image did not match any known reference pill above rejection threshold ({vis_res.get('rejection_threshold')}; top similarity={vis_res.get('top_similarity')}).",
                    "suggestions": [
                        "Use Search Medicine or Manual Entry to identify this medicine.",
                        "If photographing packaging, ensure printed brand/generic text is clearly visible.",
                    ],
                    "quality": quality_meta,
                    "ocr": ocr_res,
                    "visual_retrieval": vis_res,
                    "detected_regions": regions,
                    "detections": [],
                }

        # Check conflict between OCR text and visual embedding top-1
        evidence_conflict = None
        if detections and ocr_candidates and vis_res.get("accepted") and vis_res.get("candidates"):
            vis_rx = str(vis_res["candidates"][0]["rxcui"])
            ocr_rx = str(ocr_candidates[0].get("rxcui") or "")
            if ocr_rx and vis_rx and ocr_rx != vis_rx:
                evidence_conflict = f"OCR text matched '{ocr_candidates[0]['drug_name']}' (RxCUI {ocr_rx}) while visual embedding matched '{vis_res['candidates'][0]['medicine_name']}' (RxCUI {vis_rx}). Prioritizing verified text; please confirm manually."

        if not detections:
            if not vis_res.get("available") and not ocr_res.get("available") and not (user_consented_ai and gemini_service.is_available()):
                return {
                    "status": "RECOGNITION_UNAVAILABLE",
                    "error": "No local ONNX model, local OCR engine, or consented Gemini Vision API is available.",
                    "suggestions": ["Use Search Medicine or Manual Entry to add your medicine reliably."],
                    "quality": quality_meta,
                    "detected_regions": regions,
                    "detections": [],
                }
            return {
                "status": "UNREADABLE",
                "error": "Could not extract readable text or confident visual match from this image.",
                "suggestions": ["Upload a clearer, well-lit close-up showing printed text or tablet imprint."],
                "quality": quality_meta,
                "ocr": ocr_res,
                "visual_retrieval": vis_res,
                "detected_regions": regions,
                "detections": [],
            }

        for d in detections:
            save_recognition_record(
                user_id=user_id,
                patient_id=patient_id,
                image_filename=filename[:80],
                identified_name=d["identified_name"],
                generic_name=d.get("generic_name"),
                confidence=float(d.get("cosine_similarity") or 0.0),
                status=d.get("verification_status", "identified"),
            )

        return {
            "status": "SUCCESS",
            "error": None,
            "evidence_conflict": evidence_conflict,
            "quality": quality_meta,
            "ocr": ocr_res,
            "visual_retrieval": vis_res,
            "detected_regions": regions,
            "detections": detections,
        }

    def parse_prescription_document(
        self,
        file_bytes: bytes,
        filename: str,
        user_id: int,
        patient_id: Optional[int] = None,
        user_consented_ai: bool = False,
    ) -> Dict[str, Any]:
        """
        Parses printed/handwritten prescription images or multi-page PDFs.
        Uses deterministic PDF text extraction + abbreviation parsing first, and Gemini Vision
        when consented & available. Never returns fabricated Metformin/Lisinopril fallbacks!
        """
        from services.intake_validation_service import assess_and_preprocess_image, extract_pdf_prescription
        from services.local_ocr_service import local_ocr_service
        from services.gemini_service import gemini_service

        ext = os.path.splitext(filename or "")[1].lower().lstrip(".")
        if ext == "pdf":
            pdf_res = extract_pdf_prescription(file_bytes)
            if not pdf_res.get("ok"):
                return {"status": "INVALID_FILE", "error": pdf_res.get("error"), "medications": [], "uncertain_fields": []}
            if pdf_res.get("text", "").strip():
                parsed_txt = parse_prescription_text_lines(pdf_res["text"])
                meds = self._verify_extracted_rx_meds(parsed_txt["medications"])
                if meds:
                    save_prescription_record(
                        user_id=user_id,
                        patient_id=patient_id,
                        image_filename=filename[:80],
                        raw_ocr_text=pdf_res["text"][:1000],
                        extracted_json=json.dumps({"medications": meds}),
                        status="extracted",
                    )
                    return {
                        "status": "SUCCESS",
                        "page_count": pdf_res["page_count"],
                        "raw_text": pdf_res["text"],
                        "medications": meds,
                        "uncertain_fields": parsed_txt["uncertain_fields"],
                    }
            # Scanned PDF without embedded text -> inspect first page image if Gemini consented
            if not pdf_res["pages"]:
                return {"status": "UNREADABLE", "error": "No readable text or pages in PDF.", "medications": [], "uncertain_fields": []}
            target_img = pdf_res["pages"][0]
        else:
            qa = assess_and_preprocess_image(file_bytes, filename)
            if not qa.get("valid"):
                return {"status": "INVALID_IMAGE", "error": qa.get("error"), "suggestions": qa.get("suggestions", []), "medications": [], "uncertain_fields": []}
            target_img = qa["preprocessed_image"]

        # Try local RapidOCR before external Gemini Vision
        local_rx_ocr = local_ocr_service.extract_text(target_img)
        if local_rx_ocr.get("available") and local_rx_ocr.get("text", "").strip():
            parsed_local = parse_prescription_text_lines(local_rx_ocr["text"])
            meds_local = self._verify_extracted_rx_meds(parsed_local["medications"])
            if meds_local:
                save_prescription_record(
                    user_id=user_id,
                    patient_id=patient_id,
                    image_filename=filename[:80],
                    raw_ocr_text=local_rx_ocr["text"][:1000],
                    extracted_json=json.dumps({"medications": meds_local}),
                    status="extracted",
                )
                return {
                    "status": "SUCCESS",
                    "page_count": 1,
                    "raw_text": local_rx_ocr["text"],
                    "medications": meds_local,
                    "uncertain_fields": parsed_local["uncertain_fields"],
                }

        if not user_consented_ai:
            return {
                "status": "CONSENT_REQUIRED",
                "error": "Explicit consent is required before sending prescription images to external Gemini Vision AI.",
                "medications": [],
                "uncertain_fields": [],
            }

        if not gemini_service.is_available():
            return {
                "status": "OCR_UNAVAILABLE",
                "error": "Prescription image OCR requires Gemini Vision API (GOOGLE_API_KEY or GEMINI_API_KEY not configured).",
                "medications": [],
                "uncertain_fields": ["Use Search Medicine or Manual Entry to add prescription items."],
            }

        prompt = """
Extract prescribed medications from this prescription image ONLY if clearly legible.
Do NOT invent missing dosages, frequencies, or durations; leave missing fields as empty string "".
Return strictly valid JSON:
{
  "is_prescription": true,
  "medications": [
    {
      "medicine_name": "",
      "strength": "",
      "dosage": "",
      "frequency": "",
      "route": "",
      "duration": "",
      "food_timing": "",
      "special_instructions": ""
    }
  ],
  "uncertain_fields": ["List any unclear handwriting or missing fields"]
}
"""
        try:
            response = gemini_service.model.generate_content([prompt, target_img])
            text = (response.text or "").strip()
            clean_json = re.search(r"\{.*\}", text, re.DOTALL)
            if not clean_json:
                return {"status": "UNREADABLE", "error": "Prescription could not be parsed cleanly.", "medications": [], "uncertain_fields": []}
            parsed = json.loads(clean_json.group(0))
            if not parsed.get("is_prescription", True):
                return {"status": "INVALID_INPUT", "error": "Uploaded image does not appear to be a medical prescription.", "medications": [], "uncertain_fields": []}

            meds = self._verify_extracted_rx_meds(parsed.get("medications", []))
            save_prescription_record(
                user_id=user_id,
                patient_id=patient_id,
                image_filename=filename[:80],
                raw_ocr_text=text[:1000],
                extracted_json=json.dumps({"medications": meds}),
                status="extracted",
            )
            return {
                "status": "SUCCESS" if meds else "UNREADABLE",
                "raw_text": text,
                "medications": meds,
                "uncertain_fields": parsed.get("uncertain_fields", []),
            }
        except Exception as e:
            logger.error(f"Prescription OCR failed: {e}")
            return {"status": "OCR_FAILED", "error": f"Prescription OCR failed: {str(e)}", "medications": [], "uncertain_fields": []}

    def _verify_extracted_rx_meds(self, raw_meds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        verified = []
        for rm in raw_meds:
            name = (rm.get("medicine_name") or "").strip()
            if not name:
                continue
            ident = clinical_knowledge_service.resolve_medicine(name)
            in_brand = INDIAN_BRAND_REFERENCE.get(name.lower())
            if in_brand:
                gen = in_brand["generic_name"]
                rxcui = clinical_knowledge_service.resolve_medicine(gen.split("/")[0].strip()).get("rxcui")
                ver = "VERIFIED_MATCH"
            elif ident["mapping_status"] in ("EXACT", "INGREDIENT_MATCH"):
                gen = ident["generic_name"]
                rxcui = ident["rxcui"]
                ver = "EXACT_MATCH"
            else:
                gen = ""
                rxcui = None
                ver = ident["mapping_status"]

            verified.append({
                "medicine_name": name,
                "generic_name": gen,
                "rxcui": rxcui,
                "verification_status": ver,
                "strength": (rm.get("strength") or "").strip(),
                "dosage": (rm.get("dosage") or "").strip(),
                "frequency": (rm.get("frequency") or "").strip(),
                "route": (rm.get("route") or "Oral").strip(),
                "duration": (rm.get("duration") or "").strip(),
                "food_timing": (rm.get("food_timing") or "").strip(),
                "special_instructions": (rm.get("special_instructions") or "").strip(),
            })
        return verified


# Singleton instance
medicine_service = MedicineService()
