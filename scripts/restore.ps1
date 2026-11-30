param(
    [switch]$IncludeResearch,
    [string]$SensitiveBackup = "",
    [string]$Passphrase = ""
)

$ErrorActionPreference = "Stop"

Write-Host "=== DoseWeave AI Automated Recovery (Windows) ===" -ForegroundColor Cyan

# 1. Pull Git LFS trained models
git lfs install
git lfs pull

# 2. Create isolated venv if missing
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

$Py = ".\.venv\Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r requirements-lock.txt

# 3. Install Maps frontend dependencies
npm ci --prefix maps

# 4. Restore encrypted sensitive backup if provided
if ($SensitiveBackup -ne "") {
    if ($Passphrase -ne "") {
        & $Py scripts\restore_sensitive.py -i $SensitiveBackup --passphrase $Passphrase
    } else {
        & $Py scripts\restore_sensitive.py -i $SensitiveBackup
    }
}

# 5. Restore clinical runtime bundle + verify SHA-256 checksums + init DB
if ($IncludeResearch) {
    & $Py scripts\setup_runtime.py --include-research
} else {
    & $Py scripts\setup_runtime.py
}

Write-Host "`n[OK] Recovery complete. Run Streamlit with: .\.venv\Scripts\python.exe -m streamlit run app.py" -ForegroundColor Green
