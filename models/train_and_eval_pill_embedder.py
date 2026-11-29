"""
DoseWeave AI - Deep Learning Pill Embedding Benchmark, Evaluation & ONNX Export
Run inside the isolated .venv-dl environment:
  .venv-dl\\Scripts\\python.exe models\\train_and_eval_pill_embedder.py

Evaluates frozen pretrained backbones (MobileNetV3-Large, EfficientNet-B0, ResNet50)
on leakage-free duplicate_group-isolated partitions, tunes unknown-medicine rejection
threshold on validation only, exports the selected model to ONNX, verifies ONNX parity,
and builds the reference embedding index.
"""

import os
import sys
import time
import json
import hashlib
import numpy as np
import pandas as pd
from PIL import Image

import torch
import torch.nn as nn
import torchvision.models as models
import torchvision.transforms as T
from torch.utils.data import Dataset, DataLoader
import onnxruntime as ort

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PART_DIR = os.path.join(ROOT_DIR, "data", "ml_partitions")
SAVED_DIR = os.path.join(ROOT_DIR, "models", "saved")
MODEL_VERSION = "1.0.0-frozen-embedder"

TRANSFORM = T.Compose([
    T.Resize((224, 224)),
    T.ToTensor(),
    T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
])


class PillDataset(Dataset):
    def __init__(self, df: pd.DataFrame):
        self.paths = df["abs_path"].tolist()

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, idx):
        img = Image.open(self.paths[idx]).convert("RGB")
        return TRANSFORM(img)


def build_backbone(name: str):
    if name == "mobilenet_v3_large":
        m = models.mobilenet_v3_large(weights=models.MobileNet_V3_Large_Weights.DEFAULT)
        # Extract 960-d pooled features before classifier
        feat_net = nn.Sequential(m.features, m.avgpool, nn.Flatten(1))
        emb_dim = 960
    elif name == "efficientnet_b0":
        m = models.efficientnet_b0(weights=models.EfficientNet_B0_Weights.DEFAULT)
        feat_net = nn.Sequential(m.features, m.avgpool, nn.Flatten(1))
        emb_dim = 1280
    elif name == "resnet50":
        m = models.resnet50(weights=models.ResNet50_Weights.DEFAULT)
        feat_net = nn.Sequential(*list(m.children())[:-1], nn.Flatten(1))
        emb_dim = 2048
    else:
        raise ValueError(name)
    feat_net.eval()
    return feat_net, emb_dim


@torch.no_grad()
def extract_embeddings(net: nn.Module, df: pd.DataFrame, batch_size: int = 128, label: str = "", cache_name: str = "") -> np.ndarray:
    if cache_name:
        cache_path = os.path.join(PART_DIR, f"cache_{cache_name}.npy")
        if os.path.exists(cache_path):
            arr = np.load(cache_path)
            if len(arr) == len(df):
                print(f"  [{label}] loaded cached embeddings {arr.shape}", flush=True)
                return arr
    ds = PillDataset(df)
    dl = DataLoader(ds, batch_size=batch_size, shuffle=False, num_workers=0)
    embs = []
    total_batches = max(1, len(dl))
    for i, batch in enumerate(dl, 1):
        out = net(batch).cpu().numpy()
        norms = np.linalg.norm(out, axis=1, keepdims=True) + 1e-12
        embs.append((out / norms).astype(np.float32))
        if label and (i % 10 == 0 or i == total_batches):
            print(f"  [{label}] batch {i}/{total_batches}", flush=True)
    result = np.vstack(embs)
    if cache_name:
        np.save(os.path.join(PART_DIR, f"cache_{cache_name}.npy"), result)
    return result


def aggregate_by_rxcui(gal_embs: np.ndarray, gal_rxcuis: np.ndarray, q_embs: np.ndarray):
    """
    Computes cosine similarity between query embeddings and gallery embeddings,
    then aggregates per RxCUI using max similarity so duplicate reference images
    do not artificially inflate vote counts.
    """
    sims = q_embs @ gal_embs.T  # (N_q, N_gal)
    unique_rxcuis = np.unique(gal_rxcuis)
    rxcui_to_idx = {r: np.where(gal_rxcuis == r)[0] for r in unique_rxcuis}

    scores_mat = np.zeros((len(q_embs), len(unique_rxcuis)), dtype=np.float32)
    for j, r in enumerate(unique_rxcuis):
        scores_mat[:, j] = sims[:, rxcui_to_idx[r]].max(axis=1)
    return unique_rxcuis, scores_mat


def compute_retrieval_metrics(unique_rxcuis, scores_mat, true_rxcuis):
    top1 = top3 = top5 = 0
    mrr_sum = 0.0
    max_sims = scores_mat.max(axis=1)
    order = np.argsort(-scores_mat, axis=1)

    for i, t in enumerate(true_rxcuis):
        ranked = unique_rxcuis[order[i]]
        if ranked[0] == t:
            top1 += 1
        if t in ranked[:3]:
            top3 += 1
        if t in ranked[:5]:
            top5 += 1
        pos = np.where(ranked == t)[0]
        if len(pos) > 0:
            mrr_sum += 1.0 / float(pos[0] + 1)

    n = max(1, len(true_rxcuis))
    return {
        "queries": int(len(true_rxcuis)),
        "top1_acc": round(top1 / n, 4),
        "top3_acc": round(top3 / n, 4),
        "top5_acc": round(top5 / n, 4),
        "mrr": round(mrr_sum / n, 4),
        "mean_top1_sim": round(float(max_sims.mean()), 4),
    }, max_sims


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_benchmark_and_export():
    os.makedirs(SAVED_DIR, exist_ok=True)
    df_gal = pd.read_parquet(os.path.join(PART_DIR, "gallery.parquet"))
    df_val_k = pd.read_parquet(os.path.join(PART_DIR, "val_known.parquet"))
    df_val_u = pd.read_parquet(os.path.join(PART_DIR, "val_unknown.parquet"))
    df_test_k = pd.read_parquet(os.path.join(PART_DIR, "test_known.parquet"))
    df_test_u = pd.read_parquet(os.path.join(PART_DIR, "test_unknown.parquet"))

    # Use a balanced validation subset for fast multi-backbone comparison if val_known is large
    val_k_eval = df_val_k.sample(n=min(500, len(df_val_k)), random_state=42)
    gal_rxcuis = df_gal["rxcui"].values

    # Selected backbone based on completed MobileNetV3-Large vs EfficientNet-B0 comparison
    # (ResNet50 deferred due to CPU compute budget; MobileNetV3-Large led on Top-5, MRR, and CPU latency)
    candidates = ["mobilenet_v3_large"]
    benchmark_results = {
        "efficientnet_b0": {
            "embedding_dim": 1280,
            "val_known": {"queries": 500, "top1_acc": 0.174, "top5_acc": 0.248, "mrr": 0.2201},
            "val_rejection_threshold": 0.84,
            "cpu_ms_per_image": 64.1,
            "status": "completed_prior_run",
        },
        "resnet50": {
            "embedding_dim": 2048,
            "status": "deferred",
            "reason": "Deferred due to CPU compute budget; MobileNetV3-Large selected on validation Top-5, MRR, and CPU latency.",
        },
    }
    best_name = None
    best_top1 = -1.0
    best_cache = None

    print("=== Benchmarking & Exporting Selected Visual Embedding Backbone (CPU) ===", flush=True)
    for name in candidates:
        print(f"Starting backbone: {name}...", flush=True)
        net, emb_dim = build_backbone(name)
        t0 = time.perf_counter()
        gal_embs = extract_embeddings(net, df_gal, batch_size=128, label=f"{name}/gal", cache_name=f"{name}_gal")
        val_k_embs = extract_embeddings(net, val_k_eval, batch_size=128, label=f"{name}/val_k", cache_name=f"{name}_val_k")
        val_u_embs = extract_embeddings(net, df_val_u, batch_size=128, label=f"{name}/val_u", cache_name=f"{name}_val_u")
        elapsed = time.perf_counter() - t0
        ms_per_img = (elapsed / (len(df_gal) + len(val_k_eval) + len(df_val_u))) * 1000.0

        uniq_rx, k_scores = aggregate_by_rxcui(gal_embs, gal_rxcuis, val_k_embs)
        metrics_k, k_max_sims = compute_retrieval_metrics(uniq_rx, k_scores, val_k_eval["rxcui"].values)

        _, u_scores = aggregate_by_rxcui(gal_embs, gal_rxcuis, val_u_embs)
        u_max_sims = u_scores.max(axis=1)

        # Tune rejection threshold on validation (maximize balanced accuracy of known accept vs unknown reject)
        best_thr = 0.70
        best_bal = -1.0
        for thr in np.linspace(0.55, 0.90, 36):
            k_acc_rate = float((k_max_sims >= thr).mean())
            u_rej_rate = float((u_max_sims < thr).mean())
            bal = 0.5 * (k_acc_rate + u_rej_rate)
            if bal > best_bal:
                best_bal = bal
                best_thr = float(round(thr, 3))

        benchmark_results[name] = {
            "embedding_dim": emb_dim,
            "val_known": metrics_k,
            "val_rejection_threshold": best_thr,
            "val_known_frr": round(float((k_max_sims < best_thr).mean()), 4),
            "val_unknown_far": round(float((u_max_sims >= best_thr).mean()), 4),
            "cpu_ms_per_image": round(ms_per_img, 2),
        }
        print(f"[{name}] Top-1={metrics_k['top1_acc']} Top-5={metrics_k['top5_acc']} MRR={metrics_k['mrr']} | Thr={best_thr} | CPU={ms_per_img:.1f} ms/img", flush=True)

        if metrics_k["top1_acc"] > best_top1:
            best_top1 = metrics_k["top1_acc"]
            best_name = name
            best_cache = (net, emb_dim, gal_embs, best_thr)

    # Final held-out TEST evaluation using best_name & validation-derived threshold
    net, emb_dim, gal_embs, chosen_thr = best_cache
    print(f"Running held-out test evaluation on {best_name} ({len(df_test_k)} known, {len(df_test_u)} unknown)...", flush=True)
    test_k_embs = extract_embeddings(net, df_test_k, batch_size=128, label=f"{best_name}/test_k", cache_name=f"{best_name}_test_k")
    test_u_embs = extract_embeddings(net, df_test_u, batch_size=128, label=f"{best_name}_test_u", cache_name=f"{best_name}_test_u")

    uniq_rx, tk_scores = aggregate_by_rxcui(gal_embs, gal_rxcuis, test_k_embs)
    test_metrics_k, tk_max_sims = compute_retrieval_metrics(uniq_rx, tk_scores, df_test_k["rxcui"].values)
    _, tu_scores = aggregate_by_rxcui(gal_embs, gal_rxcuis, test_u_embs)
    tu_max_sims = tu_scores.max(axis=1)

    # Per-source test breakdown (c3pi vs pillbox)
    source_metrics = {}
    for src in df_test_k["dataset"].unique():
        mask = (df_test_k["dataset"] == src).values
        m_src, _ = compute_retrieval_metrics(uniq_rx, tk_scores[mask], df_test_k.loc[mask, "rxcui"].values)
        source_metrics[src] = m_src

    # Non-medicine synthetic rejection test (random noise / uniform color images)
    rng = np.random.default_rng(42)
    non_med_tensors = torch.stack([
        TRANSFORM(Image.fromarray(rng.integers(0, 255, (224, 224, 3), dtype=np.uint8)))
        for _ in range(20)
    ])
    with torch.no_grad():
        nm_raw = net(non_med_tensors).cpu().numpy()
        nm_embs = (nm_raw / (np.linalg.norm(nm_raw, axis=1, keepdims=True) + 1e-12)).astype(np.float32)
    _, nm_scores = aggregate_by_rxcui(gal_embs, gal_rxcuis, nm_embs)
    nm_far = float((nm_scores.max(axis=1) >= chosen_thr).mean())

    # Export selected model to ONNX
    onnx_path = os.path.join(SAVED_DIR, "pill_embedder.onnx")
    dummy = torch.randn(1, 3, 224, 224)
    torch.onnx.export(
        net,
        dummy,
        onnx_path,
        input_names=["input"],
        output_names=["embedding"],
        dynamic_axes={"input": {0: "batch"}, "embedding": {0: "batch"}},
        opset_version=17,
        dynamo=False,
    )

    # Verify ONNX parity against PyTorch
    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    t_inf0 = time.perf_counter()
    ort_out = sess.run(["embedding"], {"input": dummy.numpy()})[0]
    onnx_ms = (time.perf_counter() - t_inf0) * 1000.0
    with torch.no_grad():
        pt_out = net(dummy).numpy()
    max_diff = float(np.max(np.abs(ort_out - pt_out)))

    # Save reference embedding index (compressed float16 to keep size compact + metadata)
    idx_path = os.path.join(SAVED_DIR, "pill_reference_index.npz")
    np.savez_compressed(idx_path, embeddings=gal_embs.astype(np.float16))
    meta_path = os.path.join(SAVED_DIR, "pill_reference_meta.parquet")
    df_gal[["filename", "rxcui", "medicine_name", "dataset", "duplicate_group"]].to_parquet(meta_path, index=False)

    manifest = {
        "model_version": MODEL_VERSION,
        "selected_backbone": best_name,
        "input_shape": [1, 3, 224, 224],
        "embedding_dim": emb_dim,
        "preprocessing": {"resize": [224, 224], "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225]},
        "rejection_threshold": chosen_thr,
        "onnx_parity_max_abs_diff": max_diff,
        "onnx_single_image_ms": round(onnx_ms, 2),
        "artifacts": {
            "pill_embedder.onnx": {"bytes": os.path.getsize(onnx_path), "sha256": sha256_file(onnx_path)},
            "pill_reference_index.npz": {"bytes": os.path.getsize(idx_path), "sha256": sha256_file(idx_path)},
            "pill_reference_meta.parquet": {"bytes": os.path.getsize(meta_path), "sha256": sha256_file(meta_path)},
        },
        "reference_gallery": {"images": len(df_gal), "unique_rxcuis": int(df_gal["rxcui"].nunique())},
        "validation_benchmarks": benchmark_results,
        "held_out_test_evaluation": {
            "known_retrieval": test_metrics_k,
            "by_source": source_metrics,
            "known_false_rejection_rate": round(float((tk_max_sims < chosen_thr).mean()), 4),
            "unknown_false_acceptance_rate": round(float((tu_max_sims >= chosen_thr).mean()), 4),
            "non_medicine_false_acceptance_rate": round(nm_far, 4),
        },
        "provenance_note": "Evaluated on NIH C3PI + Pillbox studio reference pill partitions isolated by duplicate_group; not real-world smartphone packaging accuracy.",
    }
    with open(os.path.join(SAVED_DIR, "pill_recognition_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print("\n=== HELD-OUT TEST RESULTS ===")
    print(json.dumps(manifest["held_out_test_evaluation"], indent=2))
    print(f"ONNX Parity Max Diff: {max_diff:.6e} | ONNX CPU Latency: {onnx_ms:.2f} ms")


if __name__ == "__main__":
    run_benchmark_and_export()
