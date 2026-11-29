"""
DoseWeave - Centralized Clinical Knowledge Service
Connects the application to the indexed DoseWeave_COMPLETE_HANDOVER clinical datasets:
- RxNorm (canonical medicine normalization, RxCUI, generic/brand relationships)
- DDInter 2.0 (160,235 drug-drug interactions)
- DailyMed (indications, dosage/administration, contraindications, warnings, adverse reactions)
- SIDER (documented medicine-side-effect associations)
- FAERS (pharmacovigilance adverse-event reporting signals)

Strict design rules:
- Never expose private patient PII through global caches.
- Never assume an interaction is absent merely because no record was found.
- Preserve original source values, provenance, and dataset versions.
- Handle missing/unmapped/ambiguous medicines explicitly.
"""

import os
import re
import sqlite3
import datetime
import threading
from functools import lru_cache
from typing import Dict, Any, List, Optional, Tuple

from services.build_clinical_knowledge_index import (
    KNOWLEDGE_DB_PATH,
    build_knowledge_index,
    normalize_drug_name,
)
from utils.logging_config import logger


# Common salt/formulation suffixes stripped ONLY as a fallback candidate search, never overwriting original input
_SALT_TOKENS = {
    "hcl", "hydrochloride", "sodium", "potassium", "calcium", "maleate",
    "tartrate", "succinate", "mesylate", "fumarate", "sulfate", "acetate",
    "phosphate", "citrate", "bromide", "chloride", "mg", "mcg", "ml", "tablet",
    "tablets", "capsule", "capsules", "oral", "extended", "release", "er", "xr", "sr"
}


def _strip_salt_tokens(norm_name: str) -> str:
    tokens = [t for t in norm_name.split() if t not in _SALT_TOKENS and not t.isdigit()]
    return " ".join(tokens).strip()


class _PooledReadConn:
    """Wraps a thread-local SQLite connection so existing `conn.close()` calls stay safe no-ops."""
    __slots__ = ("_conn",)

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def cursor(self):
        return self._conn.cursor()

    def execute(self, *args, **kwargs):
        return self._conn.execute(*args, **kwargs)

    def close(self) -> None:
        pass


class ClinicalKnowledgeService:
    """Thread-safe, indexed clinical knowledge service backed by clinical_knowledge.db."""

    def __init__(self, db_path: str = KNOWLEDGE_DB_PATH):
        self.db_path = db_path
        self._available = os.path.exists(self.db_path)
        self._local = threading.local()

    def ensure_ready(self) -> bool:
        if os.path.exists(self.db_path):
            self._available = True
            return True
        ok = build_knowledge_index(force=False)
        self._available = ok and os.path.exists(self.db_path)
        return self._available

    def _get_conn(self) -> Optional[_PooledReadConn]:
        if not self._available and not os.path.exists(self.db_path):
            return None
        cached_path = getattr(self._local, "db_path", None)
        cached_conn = getattr(self._local, "conn", None)
        if cached_conn is not None and cached_path == self.db_path:
            return _PooledReadConn(cached_conn)
        if cached_conn is not None:
            try:
                cached_conn.close()
            except Exception:
                pass
            self._local.conn = None
        try:
            conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA cache_size = -32000")
            conn.execute("PRAGMA mmap_size = 268435456")
            self._local.conn = conn
            self._local.db_path = self.db_path
            return _PooledReadConn(conn)
        except Exception as e:
            logger.error(f"Failed to open clinical knowledge DB: {e}")
            return None

    def is_available(self) -> bool:
        return os.path.exists(self.db_path)

    @lru_cache(maxsize=1)
    def get_dataset_metadata(self) -> Dict[str, Any]:
        """Returns dataset versions, record counts, and availability status."""
        conn = self._get_conn()
        if not conn:
            return {"available": False, "datasets": {}}
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM dataset_metadata")
            rows = [dict(r) for r in cur.fetchall()]
            datasets = {r["dataset_name"]: r for r in rows}
            return {"available": True, "datasets": datasets}
        except Exception as e:
            logger.error(f"Metadata query failed: {e}")
            return {"available": False, "datasets": {}, "error": str(e)}
        finally:
            conn.close()

    @lru_cache(maxsize=2048)
    def resolve_medicine(self, raw_name: str) -> Dict[str, Any]:
        """
        Resolves a medicine name to canonical RxNorm identity.
        Returns mapping_status in {'EXACT', 'INGREDIENT_MATCH', 'AMBIGUOUS', 'UNMAPPED', 'UNAVAILABLE'}.
        """
        if not raw_name or not raw_name.strip():
            return {
                "input_name": raw_name or "",
                "normalized_name": "",
                "canonical_name": "",
                "generic_name": "",
                "rxcui": None,
                "term_type": None,
                "mapping_status": "UNMAPPED",
                "mapping_confidence": 0.0,
                "candidates": [],
                "source": "RxNorm / Drug Master",
            }

        norm = normalize_drug_name(raw_name)
        stripped = _strip_salt_tokens(norm)

        conn = self._get_conn()
        if not conn:
            return {
                "input_name": raw_name.strip(),
                "normalized_name": norm,
                "canonical_name": raw_name.strip(),
                "generic_name": raw_name.strip(),
                "rxcui": None,
                "term_type": None,
                "mapping_status": "UNAVAILABLE",
                "mapping_confidence": 0.0,
                "candidates": [],
                "source": "Unavailable (clinical_knowledge.db not built)",
            }

        try:
            cur = conn.cursor()

            # 1. Exact match in drug_identifiers (prefer EXACT over REJECTED)
            cur.execute("""
                SELECT original_name, normalized_name, rxnorm_id, rxnorm_name, rxnorm_tty,
                       mapping_method, mapping_status, mapping_confidence, num_candidates, rejection_reason
                FROM drug_identifiers
                WHERE name_norm = ?
                ORDER BY CASE WHEN mapping_status = 'EXACT' THEN 0 ELSE 1 END, mapping_confidence DESC
                LIMIT 5
            """, (norm,))
            di_rows = [dict(r) for r in cur.fetchall()]

            exact_di = [r for r in di_rows if r.get("mapping_status") == "EXACT" and r.get("rxnorm_id")]
            if exact_di:
                best = exact_di[0]
                return {
                    "input_name": raw_name.strip(),
                    "normalized_name": norm,
                    "canonical_name": best["rxnorm_name"] or best["original_name"],
                    "generic_name": best["rxnorm_name"] or best["normalized_name"],
                    "rxcui": str(best["rxnorm_id"]),
                    "term_type": best.get("rxnorm_tty"),
                    "mapping_status": "EXACT",
                    "mapping_confidence": float(best.get("mapping_confidence") or 100.0),
                    "candidates": [],
                    "source": "RxNorm / Drug Identifiers",
                }

            # 2. Exact match in drug_master
            cur.execute("""
                SELECT rxnorm_id, primary_name, term_type, source_dataset
                FROM drug_master
                WHERE name_norm = ?
                LIMIT 5
            """, (norm,))
            dm_rows = [dict(r) for r in cur.fetchall()]
            if len(dm_rows) == 1:
                best = dm_rows[0]
                return {
                    "input_name": raw_name.strip(),
                    "normalized_name": norm,
                    "canonical_name": best["primary_name"],
                    "generic_name": best["primary_name"],
                    "rxcui": str(best["rxnorm_id"]),
                    "term_type": best.get("term_type"),
                    "mapping_status": "EXACT",
                    "mapping_confidence": 100.0,
                    "candidates": [],
                    "source": "RxNorm / Drug Master",
                }
            elif len(dm_rows) > 1:
                # Prefer IN (Ingredient) if present, otherwise report exact top with candidates
                in_rows = [r for r in dm_rows if r.get("term_type") in ("IN", "PIN", "MIN")]
                if len(in_rows) == 1:
                    best = in_rows[0]
                    return {
                        "input_name": raw_name.strip(),
                        "normalized_name": norm,
                        "canonical_name": best["primary_name"],
                        "generic_name": best["primary_name"],
                        "rxcui": str(best["rxnorm_id"]),
                        "term_type": best.get("term_type"),
                        "mapping_status": "EXACT",
                        "mapping_confidence": 95.0,
                        "candidates": [r["primary_name"] for r in dm_rows],
                        "source": "RxNorm / Drug Master",
                    }
                return {
                    "input_name": raw_name.strip(),
                    "normalized_name": norm,
                    "canonical_name": dm_rows[0]["primary_name"],
                    "generic_name": dm_rows[0]["primary_name"],
                    "rxcui": str(dm_rows[0]["rxnorm_id"]),
                    "term_type": dm_rows[0].get("term_type"),
                    "mapping_status": "AMBIGUOUS",
                    "mapping_confidence": 65.0,
                    "candidates": [f"{r['primary_name']} (RxCUI {r['rxnorm_id']})" for r in dm_rows],
                    "source": "RxNorm / Drug Master",
                }

            # 3. Stripped ingredient fallback (e.g., "Metformin HCl 500mg" -> "metformin")
            if stripped and stripped != norm:
                cur.execute("""
                    SELECT rxnorm_id, primary_name, term_type
                    FROM drug_master
                    WHERE name_norm = ?
                    LIMIT 5
                """, (stripped,))
                s_rows = [dict(r) for r in cur.fetchall()]
                if s_rows:
                    best = s_rows[0]
                    return {
                        "input_name": raw_name.strip(),
                        "normalized_name": stripped,
                        "canonical_name": best["primary_name"],
                        "generic_name": best["primary_name"],
                        "rxcui": str(best["rxnorm_id"]),
                        "term_type": best.get("term_type"),
                        "mapping_status": "INGREDIENT_MATCH",
                        "mapping_confidence": 90.0,
                        "candidates": [r["primary_name"] for r in s_rows],
                        "source": "RxNorm / Drug Master (Ingredient Match)",
                    }

            # 4. Prefix / partial match ONLY to surface ambiguity candidates (never force-map!)
            search_tok = stripped or norm
            if len(search_tok) >= 4:
                cur.execute("""
                    SELECT rxnorm_id, primary_name, term_type
                    FROM drug_master
                    WHERE name_norm LIKE ?
                    ORDER BY LENGTH(name_norm) ASC
                    LIMIT 5
                """, (f"{search_tok}%",))
                cand_rows = [dict(r) for r in cur.fetchall()]
                if len(cand_rows) == 1:
                    best = cand_rows[0]
                    return {
                        "input_name": raw_name.strip(),
                        "normalized_name": norm,
                        "canonical_name": best["primary_name"],
                        "generic_name": best["primary_name"],
                        "rxcui": str(best["rxnorm_id"]),
                        "term_type": best.get("term_type"),
                        "mapping_status": "AMBIGUOUS",
                        "mapping_confidence": 60.0,
                        "candidates": [f"{best['primary_name']} (RxCUI {best['rxnorm_id']})"],
                        "source": "RxNorm / Drug Master (Partial Candidate)",
                    }
                elif len(cand_rows) > 1:
                    return {
                        "input_name": raw_name.strip(),
                        "normalized_name": norm,
                        "canonical_name": raw_name.strip(),
                        "generic_name": raw_name.strip(),
                        "rxcui": None,
                        "term_type": None,
                        "mapping_status": "AMBIGUOUS",
                        "mapping_confidence": 0.0,
                        "candidates": [f"{r['primary_name']} (RxCUI {r['rxnorm_id']})" for r in cand_rows],
                        "source": "RxNorm / Drug Master (Multiple Candidates)",
                    }

            # 5. Unmapped
            return {
                "input_name": raw_name.strip(),
                "normalized_name": norm,
                "canonical_name": raw_name.strip(),
                "generic_name": raw_name.strip(),
                "rxcui": None,
                "term_type": None,
                "mapping_status": "UNMAPPED",
                "mapping_confidence": 0.0,
                "candidates": [],
                "source": "RxNorm / Drug Master (Not Found)",
            }
        finally:
            conn.close()

    @lru_cache(maxsize=2048)
    def get_drug_drug_interaction(self, drug_a: str, drug_b: str) -> Optional[Dict[str, Any]]:
        """
        Queries DDInter 2.0 for a documented interaction between drug_a and drug_b.
        Returns None if not found (caller must treat None as 'not documented in DDInter', NOT 'guaranteed safe').
        """
        conn = self._get_conn()
        if not conn:
            return None

        na = normalize_drug_name(drug_a)
        nb = normalize_drug_name(drug_b)
        sa = _strip_salt_tokens(na)
        sb = _strip_salt_tokens(nb)
        if not na or not nb:
            return None

        a_forms = tuple({f for f in (na, sa) if f})
        b_forms = tuple({f for f in (nb, sb) if f})

        try:
            cur = conn.cursor()
            placeholders_a = ",".join("?" for _ in a_forms)
            placeholders_b = ",".join("?" for _ in b_forms)
            query = f"""
                SELECT ddinter_id_a, drug_a, ddinter_id_b, drug_b, level,
                       documented_time_gap, rule_status, source_dataset
                FROM drug_interactions
                WHERE (drug_a_norm IN ({placeholders_a}) AND drug_b_norm IN ({placeholders_b}))
                   OR (drug_a_norm IN ({placeholders_b}) AND drug_b_norm IN ({placeholders_a}))
                ORDER BY CASE level
                    WHEN 'Major' THEN 0
                    WHEN 'Moderate' THEN 1
                    WHEN 'Minor' THEN 2
                    ELSE 3
                END
                LIMIT 1
            """
            params = a_forms + b_forms + b_forms + a_forms
            cur.execute(query, params)
            row = cur.fetchone()
            if not row:
                return None
            r = dict(row)
            return {
                "drug_a": r["drug_a"],
                "drug_b": r["drug_b"],
                "ddinter_id_a": r["ddinter_id_a"],
                "ddinter_id_b": r["ddinter_id_b"],
                "severity": r["level"] or "Unknown",
                "documented_time_gap": r["documented_time_gap"],
                "rule_status": r["rule_status"],
                "source": r["source_dataset"] or "DDInter 2.0",
            }
        finally:
            conn.close()

    @lru_cache(maxsize=1024)
    def get_dailymed_label(self, drug_name: str) -> Dict[str, Any]:
        """
        Retrieves FDA DailyMed label sections (indications, dosage, contraindications,
        warnings, adverse_reactions, food/special population sections) for a medicine.
        """
        conn = self._get_conn()
        if not conn:
            return {"found": False, "sections": {}, "source": "DailyMed (Unavailable)"}

        norm = normalize_drug_name(drug_name)
        stripped = _strip_salt_tokens(norm)
        search_term = stripped or norm
        if not search_term or len(search_term) < 3:
            return {"found": False, "sections": {}, "source": "DailyMed"}

        try:
            cur = conn.cursor()
            # Match DailyMed label titles containing the normalized ingredient
            cur.execute("""
                SELECT document_id, set_id, title, source_file
                FROM dailymed_labels
                WHERE title_norm LIKE ?
                ORDER BY LENGTH(title_norm) ASC
                LIMIT 3
            """, (f"%{search_term}%",))
            labels = [dict(r) for r in cur.fetchall()]
            if not labels:
                return {"found": False, "sections": {}, "source": "DailyMed (No label found)"}

            chosen = labels[0]
            cur.execute("""
                SELECT section_code, section_name, text
                FROM dailymed_sections
                WHERE document_id = ?
            """, (chosen["document_id"],))
            sec_rows = [dict(r) for r in cur.fetchall()]

            sections: Dict[str, str] = {}
            for sr in sec_rows:
                key = sr["section_name"]
                # Map key LOINC codes to readable names
                code_map = {
                    "34067-9": "indications_usage",
                    "34068-7": "dosage_administration",
                    "34070-3": "contraindications",
                    "34071-1": "warnings",
                    "34073-7": "drug_interactions",
                    "34076-0": "patient_information",
                    "34081-0": "pediatric_use",
                    "34082-8": "geriatric_use",
                    "34083-6": "pregnancy",
                    "34084-4": "adverse_reactions",
                    "34088-5": "overdosage",
                    "34089-3": "description",
                    "42228-7": "pregnancy",
                    "42232-9": "precautions",
                    "43678-2": "dosage_forms",
                    "43685-7": "warnings_and_precautions",
                    "51945-4": "active_ingredient",
                }
                mapped_key = code_map.get(sr["section_code"], key)
                txt = (sr["text"] or "").strip()
                if txt and mapped_key not in sections:
                    sections[mapped_key] = txt[:1800]

            if "description" not in sections or "carton label" in sections["description"].lower():
                cur.execute("""
                    SELECT s.text
                    FROM dailymed_labels l
                    JOIN dailymed_sections s ON l.document_id = s.document_id
                    WHERE l.title_norm LIKE ?
                      AND s.section_code = '34089-3'
                      AND LOWER(s.text) NOT LIKE '%carton label%'
                      AND LENGTH(TRIM(s.text)) > 40
                    ORDER BY LENGTH(l.title_norm) ASC, LENGTH(s.text) DESC
                    LIMIT 1
                """, (f"%{search_term}%",))
                desc_row = cur.fetchone()
                if desc_row and desc_row["text"]:
                    sections["description"] = desc_row["text"].strip()[:1800]

            # Extract verified formulation ingredients (active + inactive excipients) without prose
            cur.execute("""
                SELECT s.text
                FROM dailymed_labels l
                JOIN dailymed_sections s ON l.document_id = s.document_id
                WHERE l.title_norm LIKE ?
                  AND s.section_code IN ('34089-3', '51945-4')
                  AND LOWER(s.text) LIKE '%inactive ingredient%'
                  AND LOWER(s.text) NOT LIKE '%carton label%'
                ORDER BY LENGTH(l.title_norm) ASC, LENGTH(s.text) ASC
                LIMIT 1
            """, (f"%{search_term}%",))
            ing_row = cur.fetchone()
            if ing_row and ing_row["text"]:
                full_ing = " ".join(ing_row["text"].split())
                m_ing = re.search(
                    r"(?:each\s+[^.]*?\bcontains\s+(?:the\s+following\s+)?)?inactive\s+ingredients?\s*(?:\([^)]*\))?\s*[:\-]?\s*([^.]+\.)",
                    full_ing,
                    re.I,
                )
                if m_ing:
                    sections["ingredients_list"] = m_ing.group(1).strip().rstrip(".")

            return {
                "found": True,
                "document_id": chosen["document_id"],
                "set_id": chosen["set_id"],
                "title": chosen["title"],
                "source_file": chosen["source_file"],
                "sections": sections,
                "source": f"DailyMed SPL ({chosen['set_id']})",
            }
        finally:
            conn.close()

    @lru_cache(maxsize=1024)
    def get_sider_side_effects(self, drug_name: str, limit: int = 30) -> Dict[str, Any]:
        """Retrieves documented side effects from SIDER (MedDRA Preferred Terms)."""
        conn = self._get_conn()
        if not conn:
            return {"found": False, "side_effects": [], "source": "SIDER (Unavailable)"}

        norm = normalize_drug_name(drug_name)
        stripped = _strip_salt_tokens(norm)
        forms = tuple({f for f in (norm, stripped) if f})
        if not forms:
            return {"found": False, "side_effects": [], "source": "SIDER"}

        try:
            cur = conn.cursor()
            ph = ",".join("?" for _ in forms)
            cur.execute(f"""
                SELECT DISTINCT side_effect_name, umls_cui
                FROM sider_side_effects
                WHERE drug_name_norm IN ({ph})
                ORDER BY side_effect_name ASC
                LIMIT ?
            """, forms + (limit,))
            rows = [dict(r) for r in cur.fetchall()]
            return {
                "found": len(rows) > 0,
                "side_effects": [r["side_effect_name"] for r in rows],
                "source": "SIDER 4.1 (Label-Derived MedDRA PT)",
            }
        finally:
            conn.close()

    @lru_cache(maxsize=1024)
    def get_faers_signals(self, drug_name: str, limit: int = 12) -> Dict[str, Any]:
        """
        Retrieves top reported adverse-event terms from FAERS.
        Explicitly notes that reporting counts are pharmacovigilance signals, NOT incidence rates or causation.
        """
        conn = self._get_conn()
        if not conn:
            return {"found": False, "signals": [], "source": "FAERS (Unavailable)"}

        norm = normalize_drug_name(drug_name)
        stripped = _strip_salt_tokens(norm)
        forms = tuple({f for f in (norm, stripped) if f})
        if not forms:
            return {"found": False, "signals": [], "source": "FAERS"}

        try:
            cur = conn.cursor()
            ph = ",".join("?" for _ in forms)
            cur.execute(f"""
                SELECT reaction_pt, SUM(report_count) as total_reports
                FROM faers_signals
                WHERE drug_name_norm IN ({ph})
                GROUP BY reaction_pt
                ORDER BY total_reports DESC
                LIMIT ?
            """, forms + (limit,))
            rows = [dict(r) for r in cur.fetchall()]
            return {
                "found": len(rows) > 0,
                "signals": rows,
                "disclaimer": "FAERS reporting counts reflect spontaneous pharmacovigilance reports and do not establish causation or patient-specific probability.",
                "source": "FDA FAERS",
            }
        finally:
            conn.close()

    def get_medicine_profile(self, raw_name: str) -> Dict[str, Any]:
        """
        Aggregates RxNorm identity, DailyMed label, SIDER side effects, and FAERS signals
        for a single medicine.
        """
        identity = self.resolve_medicine(raw_name)
        lookup_name = identity.get("generic_name") or raw_name
        dailymed = self.get_dailymed_label(lookup_name)
        if not dailymed.get("found") and raw_name != lookup_name:
            dailymed = self.get_dailymed_label(raw_name)
        sider = self.get_sider_side_effects(lookup_name)
        faers = self.get_faers_signals(lookup_name)

        return {
            "identity": identity,
            "dailymed": dailymed,
            "sider": sider,
            "faers": faers,
            "retrieved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }


# Global singleton
clinical_knowledge_service = ClinicalKnowledgeService()
