"""
DoseWeave AI - Group-Aware Pill Image Dataset Preparation & Partitioning
Uses DoseWeave_COMPLETE_HANDOVER/data/ml/image_labels.parquet (16,456 images, 3,203 RxCUIs).

Creates leakage-free evaluation partitions (saved to data/ml_partitions/):
Every duplicate_group is assigned globally to at most one split so zero exact or
near-duplicate images can leak across gallery, validation, test, or unknown partitions.
"""

import os
import json
import numpy as np
import pandas as pd

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANDOVER_DIR = os.path.join(ROOT_DIR, "DoseWeave_COMPLETE_HANDOVER")
IMAGE_LABELS_PATH = os.path.join(HANDOVER_DIR, "data", "ml", "image_labels.parquet")
OUT_DIR = os.path.join(ROOT_DIR, "data", "ml_partitions")


def prepare_partitions(seed: int = 42) -> dict:
    os.makedirs(OUT_DIR, exist_ok=True)
    df = pd.read_parquet(IMAGE_LABELS_PATH)

    # Verify image files exist on disk
    df["abs_path"] = df["processed_path"].apply(lambda p: os.path.join(HANDOVER_DIR, p))
    df = df[df["abs_path"].apply(os.path.exists)].copy()

    total_raw = len(df)
    df_dedup = df.drop_duplicates(subset=["rxcui", "file_hash"]).copy()

    rng = np.random.default_rng(seed)

    # Count independent duplicate groups per RxCUI
    grp_counts = df_dedup.groupby("rxcui")["duplicate_group"].nunique()
    single_grp_rxcuis = grp_counts[grp_counts == 1].index.tolist()
    rng.shuffle(single_grp_rxcuis)

    # Hold out 150 single-group RxCUIs whose duplicate_groups don't overlap gallery as Unknown-Identity queries
    group_to_rxcuis = df_dedup.groupby("duplicate_group")["rxcui"].apply(set).to_dict()
    unknown_rxcuis = set()
    unknown_groups = set()
    for rx in single_grp_rxcuis:
        grps = df_dedup[df_dedup["rxcui"] == rx]["duplicate_group"].unique()
        g = grps[0]
        # Only hold out if this group contains only this RxCUI (clean open-set unknown)
        if len(group_to_rxcuis[g]) == 1:
            unknown_rxcuis.add(rx)
            unknown_groups.add(g)
            if len(unknown_rxcuis) >= 150:
                break

    # Assign remaining duplicate_groups globally to gallery, val_known, or test_known
    group_split = {g: "unknown" for g in unknown_groups}
    multi_grp_rxcuis = grp_counts[grp_counts >= 2].index.tolist()
    rng.shuffle(multi_grp_rxcuis)

    for rx in multi_grp_rxcuis:
        if rx in unknown_rxcuis:
            continue
        rx_groups = df_dedup[df_dedup["rxcui"] == rx]["duplicate_group"].unique().tolist()
        unassigned = [g for g in rx_groups if g not in group_split]
        gal_already = [g for g in rx_groups if group_split.get(g) == "gallery"]

        # Ensure at least 1 group is in gallery for this RxCUI
        if not gal_already and unassigned:
            g_gal = unassigned.pop(0)
            group_split[g_gal] = "gallery"
        if len(unassigned) >= 2:
            group_split[unassigned[0]] = "val_known"
            group_split[unassigned[1]] = "test_known"
            for g_rest in unassigned[2:]:
                group_split[g_rest] = "gallery"
        elif len(unassigned) == 1:
            split_choice = "val_known" if (hash(str(rx)) % 2 == 0) else "test_known"
            group_split[unassigned[0]] = split_choice

    # Any remaining unassigned groups go to gallery
    for g in df_dedup["duplicate_group"].unique():
        if g not in group_split:
            group_split[g] = "gallery"

    df_dedup["eval_split"] = df_dedup["duplicate_group"].map(group_split)

    df_gallery = df_dedup[df_dedup["eval_split"] == "gallery"].copy()
    gal_rxcuis = set(df_gallery["rxcui"])

    # Keep only queries whose RxCUI actually exists in gallery for known-identity retrieval
    df_val_known = df_dedup[(df_dedup["eval_split"] == "val_known") & (df_dedup["rxcui"].isin(gal_rxcuis))].copy()
    df_test_known = df_dedup[(df_dedup["eval_split"] == "test_known") & (df_dedup["rxcui"].isin(gal_rxcuis))].copy()

    df_unknown = df_dedup[df_dedup["eval_split"] == "unknown"].copy()
    unk_groups_list = sorted(unknown_groups)
    half = len(unk_groups_list) // 2
    df_val_unknown = df_unknown[df_unknown["duplicate_group"].isin(set(unk_groups_list[:half]))].copy()
    df_test_unknown = df_unknown[df_unknown["duplicate_group"].isin(set(unk_groups_list[half:]))].copy()

    # Strict leakage assertions
    gal_groups = set(df_gallery["duplicate_group"])
    assert len(gal_groups & set(df_val_known["duplicate_group"])) == 0
    assert len(gal_groups & set(df_test_known["duplicate_group"])) == 0
    assert len(gal_groups & set(df_unknown["duplicate_group"])) == 0
    assert len(gal_rxcuis & set(df_unknown["rxcui"])) == 0

    df_gallery.to_parquet(os.path.join(OUT_DIR, "gallery.parquet"), index=False)
    df_val_known.to_parquet(os.path.join(OUT_DIR, "val_known.parquet"), index=False)
    df_test_known.to_parquet(os.path.join(OUT_DIR, "test_known.parquet"), index=False)
    df_val_unknown.to_parquet(os.path.join(OUT_DIR, "val_unknown.parquet"), index=False)
    df_test_unknown.to_parquet(os.path.join(OUT_DIR, "test_unknown.parquet"), index=False)

    summary = {
        "raw_rows": total_raw,
        "dedup_rows": len(df_dedup),
        "unique_rxcuis_total": int(df_dedup["rxcui"].nunique()),
        "rxcuis_with_ge_2_groups": len(multi_grp_rxcuis),
        "rxcuis_with_ge_3_groups": int((grp_counts >= 3).sum()),
        "gallery_images": len(df_gallery),
        "gallery_rxcuis": int(df_gallery["rxcui"].nunique()),
        "val_known_images": len(df_val_known),
        "val_known_rxcuis": int(df_val_known["rxcui"].nunique()),
        "test_known_images": len(df_test_known),
        "test_known_rxcuis": int(df_test_known["rxcui"].nunique()),
        "val_unknown_images": len(df_val_unknown),
        "test_unknown_images": len(df_test_unknown),
        "duplicate_group_leakage": 0,
    }
    with open(os.path.join(OUT_DIR, "partition_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    prepare_partitions()
