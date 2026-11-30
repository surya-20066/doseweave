# DoseWeave AI — Complete Disaster Recovery & Portability Guide

This guide lets you restore the complete DoseWeave AI application (exact pre-trained ML/DL models, clinical knowledge database, scheduling rules, Healthcare Maps UI, and optionally your encrypted local patient database & secrets) onto a fresh computer using only GitHub and your encrypted backup.

---

## Prerequisites on the Fresh Machine

1. **Git** + **Git LFS** (`git lfs version` >= 3.x)
2. **Python 3.14.x** (exact environment used for `requirements-lock.txt`)
3. **Node.js >= 20** (tested with `v24.14.0`) and **npm**
4. If the repository is **private**, authenticate Git (`git credential-manager` or `GITHUB_TOKEN` / `GH_TOKEN` environment variable).

---

## Step 1: Clone the Repository & Pull Trained Models (Git LFS)

```bash
git lfs install
git clone https://github.com/surya-20066/doseweave.git
cd doseweave
git lfs pull
```

This restores all 5 exact pre-trained model artifacts in `models/saved/` (`pill_embedder.onnx`, `pill_reference_index.npz`, `pill_reference_meta.parquet`, `risk_model.pkl`, `preprocessor.pkl`) without retraining.

---

## Step 2: Automated One-Command Recovery

### Windows (PowerShell)
```powershell
# Runtime recovery only:
.\scripts\restore.ps1

# Runtime + encrypted sensitive data (.env, maps/.env, data/doseweave.db):
.\scripts\restore.ps1 -SensitiveBackup "C:\path\to\doseweave_sensitive_backup.enc"

# Full disaster recovery (also restores DoseWeave_COMPLETE_HANDOVER + data/ml_partitions):
.\scripts\restore.ps1 -IncludeResearch -SensitiveBackup "C:\path\to\doseweave_sensitive_backup.enc"
```

### Linux / macOS (Bash)
```bash
chmod +x scripts/restore.sh
./scripts/restore.sh
# Or with encrypted backup & research archive:
./scripts/restore.sh --include-research --sensitive-backup /path/to/doseweave_sensitive_backup.enc
```

---

## Step 3: Manual Step-by-Step Recovery (If Preferred)

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\python.exe  |  Linux/macOS: ./.venv/bin/python
.venv/Scripts/python -m pip install --upgrade pip
.venv/Scripts/python -m pip install -r requirements-lock.txt
npm ci --prefix maps

# Optional: restore encrypted secrets & local DB (doseweave.db, .env, maps/.env)
.venv/Scripts/python scripts/restore_sensitive.py -i /path/to/doseweave_sensitive_backup.enc

# Download clinical_knowledge.db + scheduling_knowledge.parquet from GitHub Release & verify SHA-256
.venv/Scripts/python scripts/setup_runtime.py
```

---

## Step 4: Configure Credentials (If Not Restoring `.enc` Backup)

Edit `.env` (created automatically from `.env.example`) and `maps/.env` (created from `maps/.env.example`):
- `GOOGLE_API_KEY` — Gemini API key for OCR / AI clinical explanations
- `DOSEWEAVE_INITIAL_ADMIN_PASSWORD` — Initial admin password if creating a fresh `doseweave.db`
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` — Email reminder delivery

---

## Step 5: Verify Integrity & Run DoseWeave AI

```bash
# 1. Verify SHA-256 checksums of all trained models & clinical datasets
.venv/Scripts/python scripts/setup_runtime.py --verify-only

# 2. Run test suites
.venv/Scripts/python -m unittest discover -s tests -p "test_*.py" -q
npm --prefix maps test
npm --prefix maps run lint

# 3. Start DoseWeave AI
.venv/Scripts/python -m streamlit run app.py --server.port 8501 --server.headless true
# Optional background reminder worker:
.venv/Scripts/python workers/reminder_worker.py
```

---

## Creating an Encrypted Backup of Sensitive Local State

Never commit `.env`, `maps/.env`, or `data/doseweave.db` to GitHub. Back them up offline or to encrypted cloud storage using:

```bash
python scripts/backup_sensitive.py -o ~/doseweave_sensitive_backup.enc
```
