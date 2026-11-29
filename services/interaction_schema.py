"""
DoseWeave - Standardized Interaction Record Schema & Classification
Provides unified interaction record normalization, missing-field recovery,
and clinical management classification across all services, DB, and UI.
"""

import hashlib
from typing import Dict, Any, List, Optional

# 6 Intelligent Interaction Management Classifications
CLASS_NO_CONFLICT = "NO_DOCUMENTED_TIMING_CONFLICT"
CLASS_TIME_RESOLVABLE = "TIME_RESOLVABLE"
CLASS_NON_TIME_RESOLVABLE = "NON_TIME_RESOLVABLE"
CLASS_CONTRAINDICATED = "CONTRAINDICATED"
CLASS_MONITORING_REQUIRED = "MONITORING_REQUIRED"
CLASS_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


def build_interaction_record(
    medicine_1: str,
    medicine_2: str,
    severity: str = "Unknown",
    mechanism: str = "",
    consequences: str = "",
    classification: str = CLASS_INSUFFICIENT_EVIDENCE,
    timing_resolvable: bool = False,
    min_separation_hours: Optional[float] = None,
    direction: str = "bidirectional",
    management: str = "",
    evidence: str = "",
    verification_status: str = "Documented",
    clinical_review_required: bool = True,
    canonical_ids: Optional[Dict[str, Optional[str]]] = None,
) -> Dict[str, Any]:
    """Builds a complete, schema-validated interaction record with backward-compatible keys."""
    m1 = (medicine_1 or "Unknown Medicine 1").strip()
    m2 = (medicine_2 or "Unknown Medicine 2").strip()
    pair_label = f"{m1} + {m2}"
    raw_id = "|".join(sorted([m1.lower(), m2.lower()])) + f"|{classification}"
    inter_id = "INT_" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:10].upper()

    desc = consequences or mechanism or "Interaction details require clinical verification."
    warn = management or (
        "CRITICAL: Timing separation does not eliminate this clinical hazard. Physician/pharmacist review is mandatory."
        if not timing_resolvable
        else f"Separate administration by at least {min_separation_hours} hour(s) if clinically appropriate."
    )
    if clinical_review_required and not timing_resolvable and not warn.upper().startswith("CRITICAL"):
        warn = f"CRITICAL: {warn}"

    return {
        "interaction_id": inter_id,
        "medicine_1": m1,
        "medicine_2": m2,
        "drug_a": m1,
        "drug_b": m2,
        "pair": pair_label,
        "canonical_ids": canonical_ids or {"medicine_1_rxcui": None, "medicine_2_rxcui": None},
        "severity": severity or "Unknown",
        "mechanism": mechanism or "Mechanism not specified in available record.",
        "consequences": consequences or desc,
        "classification": classification,
        "timing_resolvable": bool(timing_resolvable),
        "min_separation_hours": min_separation_hours,
        "direction": direction,
        "management": management or warn,
        "evidence": evidence or "Source evidence not specified",
        "verification_status": verification_status,
        "clinical_review_required": bool(clinical_review_required),
        # Backward-compatible aliases
        "description": desc,
        "clinical_warning": warn,
    }


def normalize_interaction_record(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Safely normalizes any legacy or partial interaction/conflict dictionary
    into the standardized schema without fabricating clinical evidence.
    """
    if not isinstance(raw, dict):
        return build_interaction_record(
            medicine_1="Unspecified Medicine 1",
            medicine_2="Unspecified Medicine 2",
            severity="Unknown",
            mechanism="Incomplete interaction record.",
            consequences="Interaction record was missing or malformed.",
            classification=CLASS_INSUFFICIENT_EVIDENCE,
            timing_resolvable=False,
            management="Verify medication pair with a pharmacist.",
            evidence="Unavailable (incomplete record)",
            verification_status="Incomplete Record",
            clinical_review_required=True,
        )

    # Extract medicine names from any supported legacy or new format
    m1 = (raw.get("medicine_1") or raw.get("drug_a") or raw.get("drug_primary") or raw.get("item1") or "").strip()
    m2 = (raw.get("medicine_2") or raw.get("drug_b") or raw.get("drug_secondary") or raw.get("item2") or "").strip()
    if (not m1 or not m2) and raw.get("pair"):
        parts = [p.strip() for p in str(raw["pair"]).split("+", 1)]
        if len(parts) == 2:
            m1 = m1 or parts[0]
            m2 = m2 or parts[1]
    m1 = m1 or "Unspecified Medicine 1"
    m2 = m2 or "Unspecified Medicine 2"

    sev = (raw.get("severity") or "Unknown").strip()
    mech = (raw.get("mechanism") or "").strip()
    cons = (raw.get("consequences") or raw.get("description") or "").strip()
    mgmt = (raw.get("management") or raw.get("action") or raw.get("clinical_warning") or "").strip()
    evid = (raw.get("evidence") or raw.get("source") or "").strip()
    min_sep = raw.get("min_separation_hours")
    timing_res = bool(raw.get("timing_resolvable", False))
    classification = raw.get("classification")

    if not classification:
        if "missing" in cons.lower() or "unmapped" in cons.lower() or (not mech and not cons):
            classification = CLASS_INSUFFICIENT_EVIDENCE
        elif timing_res and min_sep:
            classification = CLASS_TIME_RESOLVABLE
        elif "contraindicat" in (cons + mech + mgmt).lower():
            classification = CLASS_CONTRAINDICATED
        elif sev.lower() == "major":
            classification = CLASS_NON_TIME_RESOLVABLE
        elif sev.lower() == "moderate":
            classification = CLASS_MONITORING_REQUIRED
        else:
            classification = CLASS_NO_DOCUMENTED_TIMING_CONFLICT if False else CLASS_INSUFFICIENT_EVIDENCE

    return build_interaction_record(
        medicine_1=m1,
        medicine_2=m2,
        severity=sev,
        mechanism=mech or "Mechanism not specified in stored record.",
        consequences=cons or "Clinical consequences not specified in stored record.",
        classification=classification,
        timing_resolvable=timing_res,
        min_separation_hours=min_sep,
        direction=raw.get("direction", "bidirectional"),
        management=mgmt or "Review this combination with a prescribing clinician or pharmacist.",
        evidence=evid or "Stored clinical record (source unspecified)",
        verification_status=raw.get("verification_status", "Incomplete Record" if (not cons or not evid) else "Documented"),
        clinical_review_required=raw.get("clinical_review_required", not timing_res),
        canonical_ids=raw.get("canonical_ids"),
    )
