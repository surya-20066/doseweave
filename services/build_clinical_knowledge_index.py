"""
DoseWeave - Clinical Knowledge Index Builder
Builds an indexed SQLite knowledge base (data/clinical_knowledge.db) from the
read-only DoseWeave_COMPLETE_HANDOVER dataset package for sub-5ms clinical lookups.
"""

import os
import re
import sqlite3
import datetime
from utils.logging_config import logger

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANDOVER_DATA_DIR = os.path.join(ROOT_DIR, "DoseWeave_COMPLETE_HANDOVER", "data")
KNOWLEDGE_DB_PATH = os.path.join(ROOT_DIR, "data", "clinical_knowledge.db")


def normalize_drug_name(text: str) -> str:
    if not text or not isinstance(text, str):
        return ""
    # Lowercase, collapse whitespace, strip common salt/route suffixes only for secondary matching;
    # primary normalized form keeps alphanumeric + single spaces
    cleaned = re.sub(r"[^a-z0-9]+", " ", text.strip().lower()).strip()
    return cleaned


def build_knowledge_index(force: bool = False) -> bool:
    """Builds data/clinical_knowledge.db from DoseWeave_COMPLETE_HANDOVER parquets."""
    if os.path.exists(KNOWLEDGE_DB_PATH) and not force:
        return True

    if not os.path.exists(HANDOVER_DATA_DIR):
        logger.warning(f"Handover dataset directory not found: {HANDOVER_DATA_DIR}")
        return False

    import pandas as pd

    os.makedirs(os.path.dirname(KNOWLEDGE_DB_PATH), exist_ok=True)
    tmp_path = KNOWLEDGE_DB_PATH + ".tmp"
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

    conn = sqlite3.connect(tmp_path)
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = OFF")
    cur.execute("PRAGMA synchronous = OFF")
    cur.execute("PRAGMA temp_store = MEMORY")

    cur.executescript("""
        CREATE TABLE dataset_metadata (
            dataset_name TEXT PRIMARY KEY,
            source_file TEXT,
            record_count INTEGER,
            version TEXT,
            built_at TEXT
        );

        CREATE TABLE drug_master (
            rxnorm_id TEXT,
            primary_name TEXT,
            name_norm TEXT,
            term_type TEXT,
            source_dataset TEXT
        );

        CREATE TABLE drug_identifiers (
            original_name TEXT,
            normalized_name TEXT,
            name_norm TEXT,
            rxnorm_id TEXT,
            rxnorm_name TEXT,
            rxnorm_tty TEXT,
            mapping_method TEXT,
            mapping_status TEXT,
            mapping_confidence REAL,
            num_candidates INTEGER,
            rejection_reason TEXT,
            source_dataset TEXT
        );

        CREATE TABLE drug_interactions (
            ddinter_id_a TEXT,
            drug_a TEXT,
            drug_a_norm TEXT,
            ddinter_id_b TEXT,
            drug_b TEXT,
            drug_b_norm TEXT,
            level TEXT,
            documented_time_gap TEXT,
            rule_status TEXT,
            source_dataset TEXT
        );

        CREATE TABLE dailymed_labels (
            document_id TEXT PRIMARY KEY,
            set_id TEXT,
            title TEXT,
            title_norm TEXT,
            source_file TEXT
        );

        CREATE TABLE dailymed_sections (
            document_id TEXT,
            section_code TEXT,
            section_name TEXT,
            text TEXT
        );

        CREATE TABLE sider_side_effects (
            drug_name_norm TEXT,
            drug_name TEXT,
            stitch_id TEXT,
            side_effect_name TEXT,
            meddra_type TEXT,
            umls_cui TEXT
        );

        CREATE TABLE faers_signals (
            drug_name_norm TEXT,
            reaction_pt TEXT,
            report_count INTEGER
        );
    """)

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def record_meta(name: str, src: str, count: int, ver: str = "Handover-2026-08"):
        cur.execute(
            "INSERT OR REPLACE INTO dataset_metadata VALUES (?, ?, ?, ?, ?)",
            (name, src, int(count), ver, now_str)
        )

    # 1. drug_master.parquet
    dm_path = os.path.join(HANDOVER_DATA_DIR, "integrated", "drug_master.parquet")
    if os.path.exists(dm_path):
        df = pd.read_parquet(dm_path)
        df["name_norm"] = df["primary_name"].astype(str).map(normalize_drug_name)
        df[["rxnorm_id", "primary_name", "name_norm", "term_type", "source_dataset"]].to_sql(
            "drug_master", conn, if_exists="append", index=False, chunksize=5000
        )
        record_meta("RxNorm / Drug Master", "integrated/drug_master.parquet", len(df))

    # 2. drug_identifiers.parquet
    di_path = os.path.join(HANDOVER_DATA_DIR, "integrated", "drug_identifiers.parquet")
    if os.path.exists(di_path):
        df = pd.read_parquet(di_path)
        df["name_norm"] = df["normalized_name"].fillna(df["original_name"]).astype(str).map(normalize_drug_name)
        cols = [
            "original_name", "normalized_name", "name_norm", "rxnorm_id",
            "rxnorm_name", "rxnorm_tty", "mapping_method", "mapping_status",
            "mapping_confidence", "num_candidates", "rejection_reason", "source_dataset"
        ]
        df[cols].to_sql("drug_identifiers", conn, if_exists="append", index=False, chunksize=5000)
        record_meta("RxNorm Drug Identifiers", "integrated/drug_identifiers.parquet", len(df))

    # 3. drug_interactions.parquet (DDInter 2.0)
    dd_path = os.path.join(HANDOVER_DATA_DIR, "integrated", "drug_interactions.parquet")
    if os.path.exists(dd_path):
        df = pd.read_parquet(dd_path)
        df["drug_a_norm"] = df["drug_a_canonical"].fillna(df["Drug_A"]).astype(str).map(normalize_drug_name)
        df["drug_b_norm"] = df["drug_b_canonical"].fillna(df["Drug_B"]).astype(str).map(normalize_drug_name)
        out = df[[
            "DDInterID_A", "Drug_A", "drug_a_norm", "DDInterID_B", "Drug_B",
            "drug_b_norm", "Level", "_documented_time_gap", "_rule_status", "_source_dataset"
        ]].rename(columns={
            "DDInterID_A": "ddinter_id_a",
            "Drug_A": "drug_a",
            "DDInterID_B": "ddinter_id_b",
            "Drug_B": "drug_b",
            "Level": "level",
            "_documented_time_gap": "documented_time_gap",
            "_rule_status": "rule_status",
            "_source_dataset": "source_dataset"
        })
        out.to_sql("drug_interactions", conn, if_exists="append", index=False, chunksize=10000)
        record_meta("DDInter 2.0", "integrated/drug_interactions.parquet", len(df))

    # 4. DailyMed labels + sections
    dml_path = os.path.join(HANDOVER_DATA_DIR, "processed", "dailymed_labels.parquet")
    dms_path = os.path.join(HANDOVER_DATA_DIR, "processed", "dailymed_sections.parquet")
    if os.path.exists(dml_path):
        df_l = pd.read_parquet(dml_path)
        df_l["title_norm"] = df_l["title"].astype(str).map(normalize_drug_name)
        df_l[["document_id", "set_id", "title", "title_norm", "source_file"]].drop_duplicates("document_id").to_sql(
            "dailymed_labels", conn, if_exists="append", index=False, chunksize=2000
        )
        record_meta("DailyMed Labels", "processed/dailymed_labels.parquet", len(df_l))

    if os.path.exists(dms_path):
        df_s = pd.read_parquet(dms_path, columns=["document_id", "section_code", "section_name", "text"])
        # Keep clinically relevant sections to keep index fast and focused
        relevant_codes = {
            "34067-9", "34068-7", "34070-3", "34071-1", "34073-7", "34076-0",
            "34081-0", "34082-8", "34083-6", "34084-4", "34088-5", "42228-7",
            "42232-9", "43678-2", "43685-7", "55105-1", "55106-9"
        }
        relevant_names = {
            "active_ingredient", "indications_usage", "dosage_administration",
            "warnings", "adverse_reactions", "contraindications", "description"
        }
        mask = df_s["section_name"].isin(relevant_names) | df_s["section_code"].isin(relevant_codes)
        df_s_filt = df_s[mask]
        df_s_filt.to_sql("dailymed_sections", conn, if_exists="append", index=False, chunksize=5000)
        record_meta("DailyMed Sections", "processed/dailymed_sections.parquet", len(df_s))

    # 5. SIDER side effects (note: headerless parquet columns in handover)
    sn_path = os.path.join(HANDOVER_DATA_DIR, "processed", "sider_drug_names.parquet")
    se_path = os.path.join(HANDOVER_DATA_DIR, "integrated", "drug_side_effects.parquet")
    if os.path.exists(sn_path) and os.path.exists(se_path):
        df_names = pd.read_parquet(sn_path)
        # Recover first row that became header in original TSV load
        c0, c1 = df_names.columns[0], df_names.columns[1]
        first_name_row = pd.DataFrame([{c0: c0, c1: c1}])
        df_names = pd.concat([first_name_row, df_names], ignore_index=True)
        df_names.columns = ["stitch_id", "drug_name"]
        df_names["drug_name_norm"] = df_names["drug_name"].astype(str).map(normalize_drug_name)

        df_se = pd.read_parquet(se_path)
        se_cols = list(df_se.columns)
        # Col 0: stitch_flat_id, Col 3: meddra_type, Col 4: umls_cui, Col 5: side_effect_name
        df_se_slim = df_se[[se_cols[0], se_cols[3], se_cols[4], se_cols[5]]].copy()
        df_se_slim.columns = ["stitch_id", "meddra_type", "umls_cui", "side_effect_name"]
        # Keep Preferred Terms (PT) and deduplicate
        df_se_pt = df_se_slim[df_se_slim["meddra_type"] == "PT"].drop_duplicates(["stitch_id", "side_effect_name"])

        merged_se = df_se_pt.merge(df_names, on="stitch_id", how="inner")
        merged_se[["drug_name_norm", "drug_name", "stitch_id", "side_effect_name", "meddra_type", "umls_cui"]].to_sql(
            "sider_side_effects", conn, if_exists="append", index=False, chunksize=10000
        )
        record_meta("SIDER Side Effects", "integrated/drug_side_effects.parquet", len(df_se))

    # 6. FAERS pharmacovigilance signals (aggregated counts per drug-reaction pair)
    fd_path = os.path.join(HANDOVER_DATA_DIR, "processed", "faers_drugs.parquet")
    fr_path = os.path.join(HANDOVER_DATA_DIR, "integrated", "adverse_events.parquet")
    if os.path.exists(fd_path) and os.path.exists(fr_path):
        df_fd = pd.read_parquet(fd_path, columns=["primaryid", "drugname", "role_cod"])
        # Focus on Primary Suspect (PS) and Secondary Suspect (SS) drugs
        df_fd = df_fd[df_fd["role_cod"].isin(["PS", "SS"])].dropna(subset=["drugname"])
        df_fd["drug_name_norm"] = df_fd["drugname"].astype(str).map(normalize_drug_name)
        df_fd = df_fd[df_fd["drug_name_norm"] != ""].drop_duplicates(["primaryid", "drug_name_norm"])

        df_fr = pd.read_parquet(fr_path, columns=["primaryid", "pt"]).dropna(subset=["pt"])
        merged_faers = df_fd.merge(df_fr, on="primaryid", how="inner")
        agg = merged_faers.groupby(["drug_name_norm", "pt"], as_index=False).size()
        agg.columns = ["drug_name_norm", "reaction_pt", "report_count"]
        # Keep signals with >= 3 reports to stay compact and meaningful
        agg = agg[agg["report_count"] >= 3]
        agg.to_sql("faers_signals", conn, if_exists="append", index=False, chunksize=10000)
        record_meta("FAERS Adverse Events", "integrated/adverse_events.parquet", len(df_fr))

    # Create indexes for sub-5ms lookups
    cur.executescript("""
        CREATE INDEX idx_dm_norm ON drug_master(name_norm);
        CREATE INDEX idx_dm_rxcui ON drug_master(rxnorm_id);
        CREATE INDEX idx_di_norm ON drug_identifiers(name_norm);
        CREATE INDEX idx_di_rxcui ON drug_identifiers(rxnorm_id);
        CREATE INDEX idx_dd_a ON drug_interactions(drug_a_norm);
        CREATE INDEX idx_dd_b ON drug_interactions(drug_b_norm);
        CREATE INDEX idx_dml_norm ON dailymed_labels(title_norm);
        CREATE INDEX idx_dms_doc ON dailymed_sections(document_id);
        CREATE INDEX idx_sider_norm ON sider_side_effects(drug_name_norm);
        CREATE INDEX idx_faers_norm ON faers_signals(drug_name_norm);
    """)
    conn.commit()
    conn.close()

    if os.path.exists(KNOWLEDGE_DB_PATH):
        os.remove(KNOWLEDGE_DB_PATH)
    os.replace(tmp_path, KNOWLEDGE_DB_PATH)
    logger.info(f"Built Clinical Knowledge Index at {KNOWLEDGE_DB_PATH}")
    return True


if __name__ == "__main__":
    ok = build_knowledge_index(force=True)
    print("Knowledge index built:", ok)
