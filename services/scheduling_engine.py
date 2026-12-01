"""
DoseWeave - Constraint-Based Medication Scheduling Engine
Evaluates the complete medication regimen simultaneously, classifies interactions
according to clinical management requirements, solves timing constraints over
24-hour / midnight-crossing intervals, and produces explicit scheduling outcomes.
"""

import os
import re
import datetime
from typing import List, Dict, Any, Tuple, Optional
from utils.logging_config import logger
from services.interaction_schema import (
    CLASS_NO_CONFLICT,
    CLASS_TIME_RESOLVABLE,
    CLASS_NON_TIME_RESOLVABLE,
    CLASS_CONTRAINDICATED,
    CLASS_MONITORING_REQUIRED,
    CLASS_INSUFFICIENT_EVIDENCE,
    build_interaction_record,
    normalize_interaction_record,
)

# Scheduling outcomes
OUTCOME_FULLY_SCHEDULABLE = "FULLY_SCHEDULABLE"
OUTCOME_SCHEDULABLE_WITH_ADJUSTMENTS = "SCHEDULABLE_WITH_ADJUSTMENTS"
OUTCOME_PARTIALLY_SCHEDULABLE = "PARTIALLY_SCHEDULABLE"
OUTCOME_CLINICAL_REVIEW_REQUIRED = "CLINICAL_REVIEW_REQUIRED"
OUTCOME_INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"

# Evidence-supported pharmacokinetic separation rules (never invented from severity)
VERIFIED_TIMING_RULES = [
    {
        "id": "RULE_LEVO_CATION",
        "drug_a_keywords": ["levothyroxine", "synthroid", "euthyrox", "eltroxin"],
        "drug_b_keywords": ["calcium", "iron", "ferrous", "multivitamin", "antacid", "magnesium", "sucralfate"],
        "min_separation_hours": 4.0,
        "direction": "drug_a_first_or_separated",
        "mechanism": "Divalent and trivalent cations chelate levothyroxine in the GI tract, reducing thyroid hormone absorption by up to 75%.",
        "action": "Take levothyroxine upon waking on an empty stomach; separate calcium, iron, or multivitamins by at least 4 hours.",
        "evidence": "FDA Prescribing Information & American Thyroid Association (ATA) Guidelines",
    },
    {
        "id": "RULE_FLUORO_CATION",
        "drug_a_keywords": ["ciprofloxacin", "levofloxacin", "moxifloxacin", "ofloxacin"],
        "drug_b_keywords": ["calcium", "magnesium", "aluminum", "dairy", "milk", "iron", "antacid", "zinc"],
        "min_separation_hours": 3.0,
        "direction": "bidirectional",
        "mechanism": "Chelation with polyvalent metal cations drastically lowers fluoroquinolone bioavailability.",
        "action": "Separate fluoroquinolone from cation-containing supplements or antacids by at least 3 hours (2h before or 4h after).",
        "evidence": "FDA Approved Drug Labeling & Clinical Pharmacokinetics Standards",
    },
    {
        "id": "RULE_BISPHOSPHONATE",
        "drug_a_keywords": ["alendronate", "risedronate", "ibandronate", "fosamax"],
        "drug_b_keywords": ["*"],
        "min_separation_hours": 0.5,
        "direction": "drug_a_first",
        "mechanism": "Bisphosphonates have oral bioavailability < 1% and require an empty stomach with plain water.",
        "action": "Take immediately upon waking with plain water at least 30 minutes before any food, beverage, or other medications.",
        "evidence": "National Osteoporosis Foundation & FDA Approved Product Label",
    },
    {
        "id": "RULE_TETRACYCLINE_CATION",
        "drug_a_keywords": ["doxycycline", "tetracycline", "minocycline"],
        "drug_b_keywords": ["calcium", "iron", "dairy", "milk", "antacid", "magnesium"],
        "min_separation_hours": 2.0,
        "direction": "bidirectional",
        "mechanism": "Forms insoluble metal chelates in the GI tract, decreasing antibacterial absorption.",
        "action": "Separate tetracycline dose from calcium, iron, or antacids by at least 2 hours.",
        "evidence": "DailyMed Structured Product Labeling & USP Monograph",
    },
]

# Known contraindicated combinations (timing separation cannot resolve)
VERIFIED_CONTRAINDICATED_RULES = [
    {
        "a": ["sildenafil", "tadalafil", "vardenafil", "avanafil"],
        "b": ["nitroglycerin", "isosorbide", "nitrate"],
        "severity": "Major",
        "mechanism": "Synergistic nitric oxide / cGMP-mediated vasodilation causes profound, potentially fatal hypotension.",
        "consequences": "Severe hypotension, syncope, myocardial ischemia, or cardiovascular collapse.",
        "management": "Contraindicated combination. Do not co-administer; urgent prescriber review required to select non-nitrate or alternative therapy.",
        "evidence": "FDA Boxed Warning / DailyMed Prescribing Information",
    },
]

# Established drug-class time-of-day preferences (flexible unless label-mandated)
PREFERRED_TIME_RULES = [
    {
        "keywords": ["simvastatin", "atorvastatin", "pravastatin", "lovastatin", "rosuvastatin"],
        "preferred_period": "evening",
        "rationale": "Hepatic cholesterol synthesis peaks overnight (HMG-CoA reductase circadian rhythm).",
        "citation": "ACC/AHA Guidelines on Blood Cholesterol",
    },
    {
        "keywords": ["furosemide", "torsemide", "hydrochlorothiazide", "hctz", "indapamide", "chlorthalidone"],
        "preferred_period": "morning",
        "rationale": "Morning administration helps avoid nocturnal diuresis and sleep disruption.",
        "citation": "Clinical Pharmacokinetics & Diuretic Dosing Standards",
    },
    {
        "keywords": ["omeprazole", "pantoprazole", "esomeprazole", "lansoprazole", "rabeprazole"],
        "preferred_period": "before_breakfast",
        "rationale": "Proton pump inhibitors are most effective 30–60 minutes before the first meal.",
        "citation": "American College of Gastroenterology (ACG) Guidelines",
    },
    {
        "keywords": ["zolpidem", "zaleplon", "eszopiclone", "melatonin", "trazodone"],
        "preferred_period": "bedtime",
        "rationale": "Sedative-hypnotics should be taken shortly before planned sleep.",
        "citation": "FDA Sleep Medication Guidance",
    },
]


def _circular_diff_mins(m1: int, m2: int) -> int:
    """Minimum distance in minutes on a 24-hour (1440-minute) clock (handles midnight crossing)."""
    d = abs(m1 - m2) % 1440
    return min(d, 1440 - d)


class SchedulingEngine:
    def __init__(self):
        self._food_rules_cache = None

    def parse_time(self, time_str: str) -> datetime.time:
        try:
            parts = str(time_str).strip().split(":")
            return datetime.time(int(parts[0]), int(parts[1]))
        except Exception:
            return datetime.time(8, 0)

    def format_time(self, dt_time: datetime.time) -> str:
        hour = dt_time.hour
        minute = dt_time.minute
        period = "AM" if hour < 12 else "PM"
        display_hour = hour if hour <= 12 else hour - 12
        if display_hour == 0:
            display_hour = 12
        return f"{display_hour}:{minute:02d} {period}"

    def time_to_minutes(self, dt_time: datetime.time) -> int:
        return dt_time.hour * 60 + dt_time.minute

    def minutes_to_time(self, total_mins: int) -> datetime.time:
        total_mins = total_mins % 1440
        return datetime.time(total_mins // 60, total_mins % 60)

    def normalize_frequency(self, freq_str: str) -> Tuple[int, List[str], Optional[int]]:
        """
        Normalizes frequency string into (doses_per_day, slot_labels, explicit_interval_hours).
        Supports 'every X hours', QID, TID/TDS, BID/BD, OD, bedtime/HS, PRN/SOS,
        numeric shorthand (1x/2x/3x/4x), and Indian prescription notation (1-0-1, 1-1-1, 0-0-1, etc.).
        Returns (0, [], None) when empty or unrecognized so missing frequencies are never fabricated.
        """
        f = (freq_str or "").lower().strip()
        if not f:
            return 0, [], None

        m_every = re.search(r"every\s+(\d+)\s*(h|hr|hrs|hour|hours)", f)
        if m_every:
            hrs = max(1, min(24, int(m_every.group(1))))
            count = max(1, 24 // hrs)
            return count, [f"dose_{i+1}" for i in range(count)], hrs

        # Indian prescription dosing patterns like 1-0-1, 1-1-1, 1-0-0, 0-0-1
        m_dash = re.search(r"\b([0-9]+)\s*-\s*([0-9]+)\s*-\s*([0-9]+)(?:\s*-\s*([0-9]+))?\b", f)
        if m_dash:
            morn, aft, eve, bed = int(m_dash.group(1)), int(m_dash.group(2)), int(m_dash.group(3)), int(m_dash.group(4) or 0)
            slots = []
            if morn > 0:
                slots.append("morning")
            if aft > 0:
                slots.append("midday")
            if eve > 0:
                slots.append("evening")
            if bed > 0:
                slots.append("bedtime")
            if slots:
                interval = 10 if len(slots) == 2 else (5 if len(slots) == 3 else (4 if len(slots) >= 4 else None))
                return len(slots), slots, interval

        if any(k in f for k in ("four", "qid", "4 times", "4x", "four times")) or re.fullmatch(r"4(?:\s*(?:/|per)\s*day)?", f):
            return 4, ["morning", "midday", "evening", "bedtime"], 4
        if any(k in f for k in ("three", "tid", "tds", "3 times", "3x", "thrice")) or re.fullmatch(r"3(?:\s*(?:/|per)\s*day)?", f):
            return 3, ["morning", "midday", "evening"], 5
        if any(k in f for k in ("twice", "bid", "2 times", "2x")) or re.search(r"\bbd\b", f) or re.fullmatch(r"2(?:\s*(?:/|per)\s*day)?", f):
            return 2, ["morning", "evening"], 10
        if any(k in f for k in ("bedtime", "night", "at night")) or re.search(r"\bhs\b", f):
            return 1, ["bedtime"], None
        if any(k in f for k in ("prn", "as needed", "sos", "when required")):
            return 0, ["as_needed"], None
        if any(k in f for k in ("once", "daily", "1 time", "1x")) or re.search(r"\bod\b", f) or re.fullmatch(r"1(?:\s*(?:/|per)\s*day)?", f):
            return 1, ["morning"], None
        return 0, [], None

    def extract_frequency_from_text(self, text: str) -> Optional[str]:
        """
        Deterministically extracts a patient-entered frequency phrase from prescription/dosage text.
        Never fabricates frequency when no frequency pattern exists in text.
        """
        t = (text or "").strip()
        if not t:
            return None
        patterns = [
            (r"\bevery\s+\d+\s*(?:hours?|hrs?|h)\b", None),
            (r"\b[0-9]+\s*-\s*[0-9]+\s*-\s*[0-9]+(?:\s*-\s*[0-9]+)?\b", None),
            (r"\b(?:four times(?:\s+daily|\s+a\s+day)?|4 times(?:\s+daily)?|qid)\b", "Four times daily"),
            (r"\b(?:three times(?:\s+daily|\s+a\s+day)?|3 times(?:\s+daily)?|thrice|tid|tds)\b", "Three times daily"),
            (r"\b(?:twice(?:\s+daily|\s+a\s+day)?|2 times(?:\s+daily)?|bid|bd)\b", "Twice daily"),
            (r"\b(?:at bedtime|bedtime|every night|at night|hs)\b", "At bedtime"),
            (r"\b(?:as needed|prn|sos)\b", "As needed (PRN)"),
            (r"\b(?:once(?:\s+daily|\s+a\s+day)?|one time daily|1 time daily|daily|od)\b", "Once daily"),
        ]
        for pat, canon in patterns:
            m = re.search(pat, t, flags=re.IGNORECASE)
            if m:
                return canon or m.group(0).strip()
        return None

    def _get_verified_strengths(self, med_name: str, gen_name: str) -> List[str]:
        """Retrieves real documented strengths from RxNorm/clinical_knowledge.db or verified monographs."""
        strengths: List[str] = []
        seen = set()
        try:
            from services.medicine_service import medicine_service, VERIFIED_DRUG_MONOGRAPHS, INDIAN_BRAND_REFERENCE
            q = (med_name or "").strip().lower()
            if q in INDIAN_BRAND_REFERENCE:
                s = INDIAN_BRAND_REFERENCE[q].get("strength", "")
                if s and s.lower() not in seen:
                    seen.add(s.lower())
                    strengths.append(s)
            for k, mono in VERIFIED_DRUG_MONOGRAPHS.items():
                if k == q or k in (gen_name or "").lower():
                    for m in re.findall(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu)\b", mono.get("standard_dosage", ""), flags=re.IGNORECASE):
                        if m.lower() not in seen:
                            seen.add(m.lower())
                            strengths.append(m)
                    break
            from services.clinical_knowledge_service import clinical_knowledge_service
            conn = clinical_knowledge_service._get_conn()
            if conn:
                try:
                    target = (gen_name or med_name or "").strip().lower()
                    rows = conn.execute(
                        "SELECT DISTINCT primary_name FROM drug_master WHERE name_norm LIKE ? LIMIT 25",
                        (f"{target}%",),
                    ).fetchall()
                    for r in rows:
                        for m in re.findall(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu)\b", str(r["primary_name"]), flags=re.IGNORECASE):
                            norm = " ".join(m.split()).lower()
                            if norm not in seen:
                                seen.add(norm)
                                strengths.append(m)
                finally:
                    conn.close()
        except Exception as e:
            logger.debug(f"Strength lookup skipped: {e}")
        return strengths[:8]

    def resolve_medication_information(
        self,
        medications: List[Dict[str, Any]],
        patient: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Automatically resolves missing/incomplete fields from the patient's own confirmed
        prescription texts, RxNorm, DailyMed, scheduling_knowledge.parquet, and monographs
        WITHOUT inventing patient-specific prescribed dose or frequency.
        Returns (resolved_medications, medications_needing_inline_completion).
        """
        resolved_meds: List[Dict[str, Any]] = []
        needing_info: List[Dict[str, Any]] = []

        for orig in medications:
            m = dict(orig)
            med_name = (m.get("medicine_name") or "").strip()
            if not med_name:
                continue

            # 1. Recover frequency ONLY from patient's own dosage/instructions/time_taken if omitted from frequency field
            freq_raw = (m.get("frequency") or "").strip()
            if not freq_raw:
                for candidate_field in ("prescribed_dosage", "actual_dosage", "instructions", "time_taken"):
                    extracted = self.extract_frequency_from_text(str(m.get(candidate_field) or ""))
                    if extracted:
                        freq_raw = extracted
                        m["frequency"] = extracted
                        m["_recovered_frequency_from"] = candidate_field
                        break

            # 2. Enrich generic identity, RxCUI, candidate medicines, and monograph guidance
            mapping_status = m.get("verification_status") or "UNMAPPED"
            candidates: List[str] = []
            admin_guidance = (m.get("instructions") or "").strip()
            try:
                from services.clinical_knowledge_service import clinical_knowledge_service
                if clinical_knowledge_service.is_available():
                    ident = clinical_knowledge_service.resolve_medicine(med_name)
                    if ident.get("generic_name") and not (m.get("generic_name") or "").strip():
                        m["generic_name"] = ident["generic_name"]
                    if ident.get("rxcui") and not m.get("rxcui"):
                        m["rxcui"] = ident["rxcui"]
                    mapping_status = ident.get("mapping_status", mapping_status)
                    candidates = ident.get("candidates") or []
            except Exception:
                pass

            gen_name = (m.get("generic_name") or med_name).strip()
            food_note = self._get_food_rule_for_drug(med_name) or self._get_food_rule_for_drug(gen_name)

            # Enrich meal timing from verified labeling / drug-class rules only when currently 'Independent' / unset
            pref_rule = None
            for p_rule in PREFERRED_TIME_RULES:
                if any(kw in gen_name.lower() or kw in med_name.lower() for kw in p_rule["keywords"]):
                    pref_rule = p_rule
                    break

            cur_food = (m.get("food_timing") or "Independent").strip()
            if cur_food in ("", "Independent"):
                if pref_rule and pref_rule["preferred_period"] == "before_breakfast":
                    m["food_timing"] = "Before Food"
                    m["_food_timing_source"] = pref_rule["citation"]
                elif food_note:
                    fn_low = food_note.lower()
                    if "empty stomach" in fn_low:
                        m["food_timing"] = "Empty Stomach"
                    elif "with food" in fn_low or "with meal" in fn_low or "with breakfast" in fn_low:
                        m["food_timing"] = "With Food"
                    elif "before food" in fn_low or "before meal" in fn_low or "before breakfast" in fn_low:
                        m["food_timing"] = "Before Food"

            if not admin_guidance and food_note:
                m["instructions"] = food_note[:160]
                m["_instructions_source"] = "Verified Drug Labeling"

            strengths = self._get_verified_strengths(med_name, gen_name)
            m["_available_strengths"] = strengths
            m["_mapping_status"] = mapping_status
            m["_candidates"] = candidates
            m["_preferred_rule"] = pref_rule

            # 3. Determine genuinely missing required prescription information
            missing_fields: List[str] = []
            norm_count, _, _ = self.normalize_frequency(freq_raw)
            is_prn = (m.get("is_prn") == 1) or ("prn" in freq_raw.lower()) or ("as needed" in freq_raw.lower()) or ("sos" in freq_raw.lower())
            if not freq_raw or (norm_count == 0 and not is_prn):
                missing_fields.append("frequency")
            if not (m.get("prescribed_dosage") or m.get("actual_dosage") or "").strip():
                missing_fields.append("prescribed_dosage")
            if not (m.get("strength") or "").strip() and strengths:
                missing_fields.append("strength")
            if mapping_status == "AMBIGUOUS" and candidates:
                missing_fields.append("ambiguous_identity")

            m["_missing_fields"] = missing_fields
            resolved_meds.append(m)

            # Frequency or ambiguous identity prevents safe timing generation; missing dose/strength triggers inline completion if needed
            if "frequency" in missing_fields or "ambiguous_identity" in missing_fields:
                needing_info.append({
                    "medication_id": m.get("id"),
                    "medicine_name": med_name,
                    "generic_name": gen_name,
                    "rxcui": m.get("rxcui"),
                    "strength": m.get("strength") or "",
                    "prescribed_dosage": m.get("prescribed_dosage") or m.get("actual_dosage") or "",
                    "frequency": freq_raw,
                    "food_timing": m.get("food_timing") or "Independent",
                    "instructions": m.get("instructions") or "",
                    "available_strengths": strengths,
                    "candidates": candidates,
                    "mapping_status": mapping_status,
                    "missing_fields": missing_fields,
                    "documented_timing_hint": (pref_rule["rationale"] + f" ({pref_rule['citation']})") if pref_rule else (food_note or ""),
                })

        return resolved_meds, needing_info

    def _get_food_rule_for_drug(self, med_name: str) -> Optional[str]:
        """Checks scheduling_knowledge.parquet RULE_SUPPORTED food instructions if available."""
        if self._food_rules_cache is None:
            self._food_rules_cache = {}
            try:
                root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                candidates = [
                    os.path.join(root_dir, "data", "scheduling_knowledge.parquet"),
                    os.path.join(root_dir, "DoseWeave_COMPLETE_HANDOVER", "data", "integrated", "scheduling_knowledge.parquet"),
                ]
                sk_path = next((p for p in candidates if os.path.exists(p)), None)
                if sk_path:
                    import pandas as pd
                    df = pd.read_parquet(sk_path, columns=["drug_a_name", "rule_status", "food_instructions"])
                    df = df[(df["rule_status"] == "RULE_SUPPORTED") & (df["food_instructions"].notna())]
                    for _, r in df.iterrows():
                        dn = str(r["drug_a_name"]).strip().lower()
                        if dn and dn not in self._food_rules_cache:
                            self._food_rules_cache[dn] = str(r["food_instructions"]).strip()
            except Exception as e:
                logger.warning(f"Could not load scheduling_knowledge food rules: {e}")
        return self._food_rules_cache.get((med_name or "").strip().lower())

    def evaluate_pairwise_timing_constraints(self, medications: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Evaluates all n(n-1)/2 unique pairs against verified timing separation rules."""
        active_constraints = []
        n = len(medications)
        for i in range(n):
            for j in range(i + 1, n):
                m1 = medications[i]
                m2 = medications[j]
                m1_names = [(m1.get("medicine_name") or "").lower(), (m1.get("generic_name") or "").lower()]
                m2_names = [(m2.get("medicine_name") or "").lower(), (m2.get("generic_name") or "").lower()]

                for rule in VERIFIED_TIMING_RULES:
                    m1_a = any(any(kw in name for kw in rule["drug_a_keywords"]) for name in m1_names)
                    m2_b = (rule["drug_b_keywords"] == ["*"]) or any(any(kw in name for kw in rule["drug_b_keywords"]) for name in m2_names)
                    m2_a = any(any(kw in name for kw in rule["drug_a_keywords"]) for name in m2_names)
                    m1_b = (rule["drug_b_keywords"] == ["*"]) or any(any(kw in name for kw in rule["drug_b_keywords"]) for name in m1_names)

                    if (m1_a and m2_b) or (m2_a and m1_b):
                        first_drug = m1.get("medicine_name") if m1_a else m2.get("medicine_name")
                        second_drug = m2.get("medicine_name") if m1_a else m1.get("medicine_name")
                        active_constraints.append({
                            "rule_id": rule["id"],
                            "drug_primary": first_drug,
                            "drug_secondary": second_drug,
                            "min_separation_hours": rule["min_separation_hours"],
                            "direction": rule.get("direction", "bidirectional"),
                            "mechanism": rule["mechanism"],
                            "action": rule["action"],
                            "evidence": rule["evidence"],
                        })
        return active_constraints

    def classify_all_interactions(
        self,
        medications: List[Dict[str, Any]],
        interaction_data: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
        """
        Evaluates all n(n-1)/2 unique medicine pairs and classifies each interaction into:
        TIME_RESOLVABLE, CONTRAINDICATED, NON_TIME_RESOLVABLE, MONITORING_REQUIRED, or INSUFFICIENT_EVIDENCE.
        Returns (all_classified_interactions, timing_constraints, unresolved_notes).
        """
        timing_constraints = self.evaluate_pairwise_timing_constraints(medications)
        classified: List[Dict[str, Any]] = []
        unresolved_notes: List[str] = []
        seen_pairs = set()

        # 1. Time-resolvable pharmacokinetic constraints
        for tc in timing_constraints:
            pk = frozenset([tc["drug_primary"].lower(), tc["drug_secondary"].lower()])
            seen_pairs.add(pk)
            classified.append(build_interaction_record(
                medicine_1=tc["drug_primary"],
                medicine_2=tc["drug_secondary"],
                severity="Moderate",
                mechanism=tc["mechanism"],
                consequences=f"Co-administration reduces absorption/bioavailability unless separated by at least {tc['min_separation_hours']} hour(s).",
                classification=CLASS_TIME_RESOLVABLE,
                timing_resolvable=True,
                min_separation_hours=tc["min_separation_hours"],
                direction=tc.get("direction", "bidirectional"),
                management=tc["action"],
                evidence=tc["evidence"],
                verification_status="Documented Timing Rule",
                clinical_review_required=False,
            ))

        # 2. Contraindicated pairs (e.g., Sildenafil + Nitroglycerin)
        n = len(medications)
        for i in range(n):
            for j in range(i + 1, n):
                m1 = medications[i]
                m2 = medications[j]
                n1 = m1.get("medicine_name", "")
                n2 = m2.get("medicine_name", "")
                g1 = (m1.get("generic_name") or n1).lower()
                g2 = (m2.get("generic_name") or n2).lower()
                pk = frozenset([n1.lower(), n2.lower()])
                if pk in seen_pairs:
                    continue

                for cr in VERIFIED_CONTRAINDICATED_RULES:
                    m_ab = (any(k in g1 or k in n1.lower() for k in cr["a"]) and any(k in g2 or k in n2.lower() for k in cr["b"]))
                    m_ba = (any(k in g2 or k in n2.lower() for k in cr["a"]) and any(k in g1 or k in n1.lower() for k in cr["b"]))
                    if m_ab or m_ba:
                        seen_pairs.add(pk)
                        classified.append(build_interaction_record(
                            medicine_1=n1,
                            medicine_2=n2,
                            severity=cr["severity"],
                            mechanism=cr["mechanism"],
                            consequences=cr["consequences"],
                            classification=CLASS_CONTRAINDICATED,
                            timing_resolvable=False,
                            management=cr["management"],
                            evidence=cr["evidence"],
                            verification_status="Documented Contraindication",
                            clinical_review_required=True,
                        ))
                        break

        # 3. Interaction data passed in (curated + DDInter)
        for alert in interaction_data.get("drug_drug", []):
            norm_a = normalize_interaction_record(alert)
            pk = frozenset([norm_a["medicine_1"].lower(), norm_a["medicine_2"].lower()])
            if pk in seen_pairs:
                continue
            seen_pairs.add(pk)
            sev = norm_a["severity"]
            if sev == "Major":
                cls = CLASS_CONTRAINDICATED if "contraindicat" in (norm_a["consequences"] + norm_a["management"]).lower() else CLASS_NON_TIME_RESOLVABLE
                classified.append(build_interaction_record(
                    medicine_1=norm_a["medicine_1"],
                    medicine_2=norm_a["medicine_2"],
                    severity=sev,
                    mechanism=norm_a["mechanism"],
                    consequences=norm_a["consequences"],
                    classification=cls,
                    timing_resolvable=False,
                    management=norm_a["management"],
                    evidence=norm_a["evidence"],
                    verification_status="Documented Interaction",
                    clinical_review_required=True,
                ))
            elif sev == "Moderate":
                classified.append(build_interaction_record(
                    medicine_1=norm_a["medicine_1"],
                    medicine_2=norm_a["medicine_2"],
                    severity=sev,
                    mechanism=norm_a["mechanism"],
                    consequences=norm_a["consequences"],
                    classification=CLASS_MONITORING_REQUIRED,
                    timing_resolvable=False,
                    management=norm_a["management"],
                    evidence=norm_a["evidence"],
                    verification_status="Documented Interaction",
                    clinical_review_required=False,
                ))

        # 4. Query DDInter 2.0 directly for any remaining pairs (fail-closed if clinical_knowledge.db missing)
        try:
            from services.clinical_knowledge_service import clinical_knowledge_service
            from services.clinical_verification_service import _DRUG_SYNONYMS
            if not clinical_knowledge_service.is_available():
                unresolved_notes.append(
                    "Clinical knowledge database (clinical_knowledge.db) is unavailable or corrupted; automated interaction verification and schedule activation are blocked."
                )
            elif clinical_knowledge_service.is_available():
                for i in range(n):
                    for j in range(i + 1, n):
                        m1, m2 = medications[i], medications[j]
                        n1 = m1.get("medicine_name", "")
                        n2 = m2.get("medicine_name", "")
                        pk = frozenset([n1.lower(), n2.lower()])
                        if pk in seen_pairs:
                            continue
                        g1 = _DRUG_SYNONYMS.get((m1.get("generic_name") or n1).lower(), m1.get("generic_name") or n1)
                        g2 = _DRUG_SYNONYMS.get((m2.get("generic_name") or n2).lower(), m2.get("generic_name") or n2)
                        dd = clinical_knowledge_service.get_drug_drug_interaction(g1, g2)
                        if dd and dd.get("severity") in ("Major", "Moderate"):
                            seen_pairs.add(pk)
                            sev = dd["severity"]
                            cls = CLASS_NON_TIME_RESOLVABLE if sev == "Major" else CLASS_MONITORING_REQUIRED
                            classified.append(build_interaction_record(
                                medicine_1=n1,
                                medicine_2=n2,
                                severity=sev,
                                mechanism=f"Pharmacodynamic/pharmacokinetic interaction documented in DDInter 2.0 (no safe separation interval documented).",
                                consequences=f"Documented {sev} interaction between {n1} and {n2} in DDInter 2.0.",
                                classification=cls,
                                timing_resolvable=False,
                                management="Timing separation alone is insufficient. Review with prescribing clinician or pharmacist and monitor closely.",
                                evidence=f"DDInter 2.0 ({dd.get('ddinter_id_a', '')} / {dd.get('ddinter_id_b', '')})",
                                verification_status="Documented in DDInter 2.0",
                                clinical_review_required=(sev == "Major"),
                            ))
        except Exception as e:
            logger.warning(f"DDInter lookup in scheduler skipped: {e}")

        # 5. Check for unmapped/ambiguous medicines or missing prescription info
        try:
            from services.clinical_knowledge_service import clinical_knowledge_service
            if clinical_knowledge_service.is_available():
                for m in medications:
                    m_name = (m.get("medicine_name") or "").strip()
                    if not m_name:
                        continue
                    ident = clinical_knowledge_service.resolve_medicine(m_name)
                    if ident["mapping_status"] in ("UNMAPPED", "AMBIGUOUS"):
                        unresolved_notes.append(
                            f"Medicine '{m_name}' has {ident['mapping_status'].lower()} identity in RxNorm; interaction checks and timing rules may be incomplete."
                        )
        except Exception:
            pass

        return classified, timing_constraints, unresolved_notes

    def generate_schedule(
        self,
        patient: Dict[str, Any],
        medications: List[Dict[str, Any]],
        interaction_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Constraint-based 24-hour medication scheduler.
        Evaluates all medicines, routine anchors, repeated-dose intervals (including midnight crossing),
        and verified separation rules simultaneously.
        """
        patient = patient or {}
        medications = [m for m in (medications or []) if m]
        interaction_data = interaction_data or {}

        if not medications:
            return {
                "outcome": OUTCOME_INSUFFICIENT_INFORMATION,
                "status_label": "Additional Information Required",
                "patient_id": patient.get("id"),
                "patient_name": patient.get("name"),
                "scheduled_doses": [],
                "total_doses": 0,
                "prn_medications": [],
                "applied_timing_constraints": [],
                "classified_interactions": [],
                "unresolvable_conflicts": [],
                "unresolved_information": ["No active medications provided for scheduling."],
                "infeasible_reasons": [],
                "requires_clinical_review": False,
                "auto_activate_allowed": False,
                "status": "insufficient_information",
                "schedule_name": "Insufficient Medication Information",
                "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }

        # 0. Intelligent Information Resolution Pass
        resolved_meds, meds_needing_info = self.resolve_medication_information(medications, patient=patient)

        # 1. Patient routine anchors (track whether any meal/sleep anchor is missing from saved profile)
        missing_routine_fields = [
            f for f in ("wakeup_time", "breakfast_time", "lunch_time", "dinner_time", "bedtime")
            if patient.get("id") and not str(patient.get(f) or "").strip()
        ]
        wakeup_mins = self.time_to_minutes(self.parse_time(patient.get("wakeup_time") or "07:00"))
        bedtime_mins = self.time_to_minutes(self.parse_time(patient.get("bedtime") or "22:00"))
        breakfast_mins = self.time_to_minutes(self.parse_time(patient.get("breakfast_time") or "08:00"))
        lunch_mins = self.time_to_minutes(self.parse_time(patient.get("lunch_time") or "13:00"))
        dinner_mins = self.time_to_minutes(self.parse_time(patient.get("dinner_time") or "20:00"))

        slot_times = {
            "upon_waking": max(0, wakeup_mins + 15),
            "before_breakfast": max(0, breakfast_mins - 30),
            "breakfast": breakfast_mins,
            "morning": breakfast_mins + 15,
            "midday": lunch_mins,
            "after_lunch": lunch_mins + 30,
            "evening": dinner_mins,
            "after_dinner": dinner_mins + 30,
            "bedtime": max(0, bedtime_mins - 15),
        }

        # 2. Classify all interactions
        classified_interactions, timing_constraints, unresolved_notes = self.classify_all_interactions(
            resolved_meds, interaction_data
        )

        blocking_conflicts = [
            c for c in classified_interactions
            if c["classification"] in (CLASS_CONTRAINDICATED, CLASS_NON_TIME_RESOLVABLE)
        ]

        # 3. Validate missing essential prescription fields (never fabricate times when missing)
        missing_rx_info = []
        blocked_med_names = set()
        for mn_item in meds_needing_info:
            blocked_med_names.add(mn_item["medicine_name"].lower())
            if "frequency" in mn_item["missing_fields"]:
                missing_rx_info.append(f"'{mn_item['medicine_name']}' needs its prescribed frequency before a timing can be scheduled.")
            elif "ambiguous_identity" in mn_item["missing_fields"]:
                missing_rx_info.append(f"Confirm the exact medicine identity for '{mn_item['medicine_name']}'.")

        # 4. Build dose events and solve timing constraints simultaneously
        scheduled_doses = []
        prn_medications = []
        infeasible_reasons = []
        timing_adjustments = []

        # Order primary drugs (e.g., levothyroxine, bisphosphonates) first so dependent drugs place around them
        primary_names = {tc["drug_primary"].lower() for tc in timing_constraints}
        ordered_meds = sorted(
            resolved_meds,
            key=lambda m: (0 if (m.get("medicine_name") or "").lower() in primary_names else 1)
        )

        assigned_times: Dict[str, List[int]] = {}
        conflicting_med_names = {c["medicine_1"].lower() for c in blocking_conflicts} | {c["medicine_2"].lower() for c in blocking_conflicts}

        for med in ordered_meds:
            med_name = (med.get("medicine_name") or "Medication").strip()
            if med_name.lower() in blocked_med_names:
                # Never fabricate a proposed administration time when frequency or identity is unresolved
                continue

            gen_name = (med.get("generic_name") or med_name).lower()
            strength_val = (med.get("strength") or "").strip()
            rx_dose_val = (med.get("prescribed_dosage") or med.get("actual_dosage") or "").strip()
            dose_val = rx_dose_val or strength_val or "As prescribed"
            dose_unit = med.get("dosage_unit") or "mg"
            freq_str = (med.get("frequency") or "").strip()
            food_timing = med.get("food_timing") or "Independent"
            instructions = med.get("instructions") or ""

            is_prn = med.get("is_prn") == 1 or "prn" in freq_str.lower() or "as needed" in freq_str.lower() or "sos" in freq_str.lower()
            if is_prn:
                prn_medications.append({
                    "medication_id": med.get("id"),
                    "medicine_name": med_name,
                    "strength": strength_val,
                    "dose_amount": dose_val,
                    "dose_unit": dose_unit,
                    "frequency": freq_str,
                    "instructions": instructions or "Take as needed per physician maximum daily limit.",
                    "meal_relation": food_timing,
                })
                continue

            doses_per_day, slot_labels, explicit_interval_hrs = self.normalize_frequency(freq_str)
            if doses_per_day <= 0:
                continue

            preferred_period = None
            pref_rule = med.get("_preferred_rule")
            if pref_rule:
                preferred_period = pref_rule["preferred_period"]
            else:
                for p_rule in PREFERRED_TIME_RULES:
                    if any(kw in gen_name or kw in med_name.lower() for kw in p_rule["keywords"]):
                        pref_rule = p_rule
                        preferred_period = p_rule["preferred_period"]
                        break

            # Determine ideal anchor minutes for each daily dose
            ideal_mins = []
            if explicit_interval_hrs and doses_per_day > 1 and not all(lbl in slot_times for lbl in slot_labels):
                start_m = wakeup_mins + 15
                for k in range(doses_per_day):
                    ideal_mins.append((start_m + k * explicit_interval_hrs * 60) % 1440)
            else:
                for lbl in slot_labels:
                    if lbl == "morning":
                        if "levothyroxine" in gen_name or "levothyroxine" in med_name.lower() or any(
                            k in gen_name or k in med_name.lower() for k in ["alendronate", "risedronate", "ibandronate"]
                        ):
                            ideal_mins.append(slot_times["upon_waking"])
                        elif preferred_period and preferred_period in slot_times:
                            ideal_mins.append(slot_times[preferred_period])
                        elif food_timing == "Empty Stomach":
                            ideal_mins.append(slot_times["before_breakfast"])
                        elif food_timing == "Before Food":
                            ideal_mins.append(slot_times["before_breakfast"])
                        elif food_timing == "After Food":
                            ideal_mins.append(slot_times["breakfast"] + 30)
                        else:
                            ideal_mins.append(slot_times["morning"])
                    else:
                        ideal_mins.append(slot_times.get(lbl, slot_times["morning"]))

            # Constraint satisfaction search for each dose slot
            med_assigned = []
            med_constraints_applied = [
                tc for tc in timing_constraints
                if med_name.lower() in (tc["drug_primary"].lower(), tc["drug_secondary"].lower())
            ]
            for target_min in ideal_mins:
                candidates = [target_min]
                for step in range(30, 721, 30):
                    candidates.append((target_min + step) % 1440)
                    candidates.append((target_min - step) % 1440)

                chosen_min = None
                for cand in candidates:
                    if explicit_interval_hrs and any(_circular_diff_mins(cand, prev) < explicit_interval_hrs * 60 for prev in med_assigned):
                        continue

                    violates = False
                    for tc in timing_constraints:
                        p_low, s_low = tc["drug_primary"].lower(), tc["drug_secondary"].lower()
                        min_sep = int(tc["min_separation_hours"] * 60)
                        other_name = s_low if med_name.lower() == p_low else (p_low if med_name.lower() == s_low else None)
                        if other_name and other_name in assigned_times:
                            for ot in assigned_times[other_name]:
                                if _circular_diff_mins(cand, ot) < min_sep:
                                    violates = True
                                    break
                        if violates:
                            break
                    if not violates:
                        chosen_min = cand
                        break

                if chosen_min is None:
                    infeasible_reasons.append(
                        f"Could not place '{med_name}' ({freq_str}) without violating mandatory separation constraints."
                    )
                    chosen_min = target_min
                elif chosen_min != target_min:
                    orig_str = self.format_time(self.minutes_to_time(target_min))
                    new_str = self.format_time(self.minutes_to_time(chosen_min))
                    timing_adjustments.append({
                        "medicine": med_name,
                        "original_time": orig_str,
                        "proposed_time": new_str,
                        "reason": "Adjusted to satisfy documented pharmacokinetic separation requirement.",
                    })

                med_assigned.append(chosen_min)

            assigned_times[med_name.lower()] = med_assigned

            # Format dose events with full clinical rationale
            food_note = self._get_food_rule_for_drug(med_name) or self._get_food_rule_for_drug(gen_name)
            for t_min in med_assigned:
                dt_obj = self.minutes_to_time(t_min)
                formatted_24 = f"{dt_obj.hour:02d}:{dt_obj.minute:02d}"
                formatted_12 = self.format_time(dt_obj)

                meal_rel = "With water"
                if abs(t_min - breakfast_mins) <= 20:
                    meal_rel = "With breakfast"
                elif t_min < breakfast_mins and (breakfast_mins - t_min) <= 60:
                    meal_rel = "Before breakfast (empty stomach)"
                elif abs(t_min - lunch_mins) <= 30:
                    meal_rel = "With lunch"
                elif abs(t_min - dinner_mins) <= 30:
                    meal_rel = "With dinner"
                elif abs(t_min - bedtime_mins) <= 45:
                    meal_rel = "At bedtime"
                elif food_timing != "Independent":
                    meal_rel = food_timing

                inst_text = instructions or f"Take {dose_val} via {med.get('route', 'oral')} route ({meal_rel})."
                if food_note and food_note[:40].lower() not in inst_text.lower():
                    inst_text += f" [{food_note[:120]}]"

                if any(adj["medicine"].lower() == med_name.lower() for adj in timing_adjustments):
                    timing_reason = "Shifted to maintain mandatory separation interval from interacting therapy."
                elif pref_rule:
                    timing_reason = f"{pref_rule['rationale']} ({pref_rule['citation']})"
                elif food_timing in ("Before Food", "Empty Stomach"):
                    timing_reason = "Scheduled 30 min before breakfast to optimize GI absorption."
                elif food_timing in ("With Food", "After Food"):
                    timing_reason = "Aligned with your meal routine to improve tolerance and absorption."
                else:
                    timing_reason = "Aligned with your daily routine and prescribed dosing interval."

                sep_strs = [f"{tc['drug_primary']} / {tc['drug_secondary']} >= {tc['min_separation_hours']}h" for tc in med_constraints_applied]

                scheduled_doses.append({
                    "medication_id": med.get("id"),
                    "medicine_name": med_name,
                    "generic_name": med.get("generic_name", med_name),
                    "strength": strength_val,
                    "prescribed_dose": rx_dose_val or dose_val,
                    "dose_amount": dose_val,
                    "dose_unit": dose_unit,
                    "frequency": freq_str,
                    "scheduled_time": formatted_24,
                    "scheduled_time_display": formatted_12,
                    "meal_relation": meal_rel,
                    "instructions": inst_text,
                    "separation_constraints": ", ".join(sep_strs) if sep_strs else "None required",
                    "timing_reason": timing_reason,
                    "status": "scheduled",
                    "raw_minutes": t_min,
                    "has_conflict": med_name.lower() in conflicting_med_names,
                })

        scheduled_doses.sort(key=lambda d: d["raw_minutes"])

        # 5. Determine Scheduling Outcome & Context-Specific Status
        all_unresolved = unresolved_notes + missing_rx_info
        has_blocking = len(blocking_conflicts) > 0
        non_conflicting_doses = [d for d in scheduled_doses if not d.get("has_conflict")]
        optimization_summary = ""

        if infeasible_reasons or (has_blocking and not non_conflicting_doses):
            outcome = OUTCOME_CLINICAL_REVIEW_REQUIRED
            status_label = "Clinical Safety Conflict Detected"
            auto_activate = False
        elif has_blocking and non_conflicting_doses:
            outcome = OUTCOME_PARTIALLY_SCHEDULABLE
            status_label = "Clinical Safety Conflict Detected — Provisional Schedule Preview"
            auto_activate = False
        elif meds_needing_info or all_unresolved:
            outcome = OUTCOME_INSUFFICIENT_INFORMATION
            has_ambig = any("ambiguous_identity" in x.get("missing_fields", []) for x in meds_needing_info) or bool(unresolved_notes)
            status_label = "Confirm Medicine Identity" if has_ambig else "Complete Medication Details"
            auto_activate = False
        elif timing_adjustments or timing_constraints:
            outcome = OUTCOME_SCHEDULABLE_WITH_ADJUSTMENTS
            status_label = "Timing Constraints Successfully Applied — Schedule Ready for Confirmation"
            optimization_summary = "Your medication schedule has been optimized using your confirmed prescription, daily routine and available clinical evidence."
            auto_activate = True
        else:
            outcome = OUTCOME_FULLY_SCHEDULABLE
            status_label = "Schedule Optimized — Schedule Ready for Confirmation"
            optimization_summary = "Your medication schedule has been optimized using your confirmed prescription, daily routine and available clinical evidence."
            auto_activate = True

        return {
            "outcome": outcome,
            "status_label": status_label,
            "optimization_summary": optimization_summary,
            "patient_id": patient.get("id"),
            "patient_name": patient.get("name"),
            "scheduled_doses": scheduled_doses,
            "total_doses": len(scheduled_doses),
            "prn_medications": prn_medications,
            "applied_timing_constraints": timing_constraints,
            "timing_adjustments": timing_adjustments,
            "classified_interactions": classified_interactions,
            "unresolvable_conflicts": blocking_conflicts,
            "unresolved_information": all_unresolved,
            "medications_needing_info": meds_needing_info,
            "missing_routine_fields": missing_routine_fields,
            "infeasible_reasons": infeasible_reasons,
            "requires_clinical_review": has_blocking or bool(infeasible_reasons),
            "auto_activate_allowed": auto_activate,
            "status": "proposed",
            "schedule_name": f"DoseWeave Schedule ({len(scheduled_doses)} daily doses)",
            "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }


# Global singleton
scheduling_engine = SchedulingEngine()
