# DoseWeave AI

Evidence-grounded medication safety, clinical verification, risk analysis, and scheduling platform built with Python and Streamlit.

## Quick Start

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure environment variables**:
   Copy `.env.example` to `.env` and set your keys (`GOOGLE_API_KEY`, `DOSEWEAVE_INITIAL_ADMIN_PASSWORD`).

3. **Initialize runtime & database**:
   ```bash
   python scripts/setup_runtime.py
   ```
   - If `DoseWeave_COMPLETE_HANDOVER/` is present locally, `setup_runtime.py` indexes the clinical datasets into `data/clinical_knowledge.db`.
   - On a clean machine without the handover folder, set `DOSEWEAVE_ARTIFACT_URL` in `.env` to a hosted runtime bundle (subject to dataset licensing for RxNorm, DDInter, DailyMed, SIDER, and FAERS), or run in degraded mode (curated rules only).

4. **Run the application**:
   ```bash
   python -m streamlit run app.py
   ```
   *(Step 4 embeds the **DoseWeave Healthcare Maps** app in [`maps/`](maps/). When running locally, DoseWeave automatically starts the `maps` server on `http://localhost:5173` if Node dependencies are installed, or you can run it standalone in another terminal:)*
   ```bash
   cd maps
   npm install   # first time only
   npm run dev   # standalone at http://localhost:5173/, embed at /embed
   ```

5. **Run the independent background reminder worker** (in a separate terminal; operates even when the browser is closed, while the host machine is running):
   ```bash
   python workers/reminder_worker.py
   ```
   Run a single cycle (e.g., from a hosted cron/scheduler):
   ```bash
   python workers/reminder_worker.py --once
   ```

6. **Configure email delivery (optional)**:
   Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS`, and `APP_BASE_URL` in `.env`, then verify your email and send a test email from **User Profile → Notification Settings**.

7. **Run automated tests**:
   ```bash
   python -m unittest discover -s tests -p "test_*.py" -v
   ```

## Local Deep Learning Pill Recognition & OCR

- **Runtime inference**: Uses CPU `onnxruntime` (`models/saved/pill_embedder.onnx`, `pill_reference_index.npz`, `pill_reference_meta.parquet`) and `rapidocr-onnxruntime` in the main Python environment, fused with RxNorm clinical verification and optional consented Gemini Vision.
- **Isolated training environment** (optional, to retrain/re-evaluate from `DoseWeave_COMPLETE_HANDOVER/`):
  ```bash
  python -m venv .venv-dl
  .venv-dl/Scripts/pip install torch torchvision onnx onnxruntime pandas pyarrow pillow scikit-learn numpy
  python models/prepare_pill_dataset.py
  .venv-dl/Scripts/python models/train_and_eval_pill_embedder.py
  ```
