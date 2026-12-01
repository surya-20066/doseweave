"""
DoseWeave AI - Portable Runtime Setup, Artifact Restoration & Integrity Verifier
Restores runtime datasets from versioned GitHub Releases (supports public & private
authenticated downloads), verifies SHA-256 checksums for all trained models and
clinical databases against artifacts/manifest.json, prepares .env templates, and
initializes data/doseweave.db.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

MANIFEST_PATH = os.path.join(ROOT_DIR, "artifacts", "manifest.json")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest() -> dict:
    if not os.path.exists(MANIFEST_PATH):
        raise FileNotFoundError(f"Missing artifact manifest: {MANIFEST_PATH}")
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _get_github_token() -> str:
    for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = os.getenv(env_key, "").strip()
        if val:
            return val
    try:
        out = subprocess.check_output(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        for ln in out.splitlines():
            if ln.startswith("password="):
                return ln.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


def _download_release_asset(repo: str, tag: str, asset_name: str, dest_path: str, custom_url: str = "") -> None:
    import requests

    token = _get_github_token()
    headers = {"User-Agent": "DoseWeave-Setup/1.0"}

    if custom_url:
        if token and "github.com" in custom_url:
            headers["Authorization"] = f"token {token}"
        print(f"Downloading {asset_name} from {custom_url}...")
        with requests.get(custom_url, headers=headers, stream=True, timeout=120) as resp:
            resp.raise_for_status()
            with open(dest_path, "wb") as out_f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        out_f.write(chunk)
        return

    api_url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    api_headers = {**headers, "Accept": "application/vnd.github+json"}
    if token:
        api_headers["Authorization"] = f"token {token}"

    resp = requests.get(api_url, headers=api_headers, timeout=30)
    if resp.status_code == 404 and not token:
        raise RuntimeError(
            f"Release {tag} not accessible anonymously (private repo or missing release). "
            "Set GITHUB_TOKEN / GH_TOKEN or sign in with Git Credential Manager."
        )
    resp.raise_for_status()
    release_data = resp.json()

    asset = next((a for a in release_data.get("assets", []) if a.get("name") == asset_name), None)
    if not asset:
        raise FileNotFoundError(f"Asset '{asset_name}' not found in GitHub Release '{tag}'.")

    dl_url = asset["url"] if token else asset["browser_download_url"]
    dl_headers = {**headers}
    if token:
        dl_headers["Authorization"] = f"token {token}"
        dl_headers["Accept"] = "application/octet-stream"

    print(f"Downloading {asset_name} ({asset.get('size', 0):,} bytes) from release {tag}...")
    with requests.get(dl_url, headers=dl_headers, stream=True, timeout=300) as dl_resp:
        dl_resp.raise_for_status()
        with open(dest_path, "wb") as out_f:
            for chunk in dl_resp.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    out_f.write(chunk)


def _is_lfs_pointer_or_invalid(full_path: str, expected_size: int) -> bool:
    if not os.path.exists(full_path):
        return True
    actual_size = os.path.getsize(full_path)
    if actual_size != expected_size:
        return True
    if actual_size < 1024:
        try:
            with open(full_path, "rb") as f:
                head = f.read(64)
            if head.startswith(b"version https://git-lfs.github.com/spec/v1"):
                return True
        except Exception:
            return True
    return False


def _restore_git_lfs_artifacts(manifest: dict) -> None:
    import requests

    repo = manifest["repo"]
    lfs_items = [
        (rel_path, meta)
        for rel_path, meta in manifest.get("artifacts", {}).items()
        if meta.get("storage") == "git_lfs"
    ]
    missing_or_pointers = [
        (rel_path, meta)
        for rel_path, meta in lfs_items
        if _is_lfs_pointer_or_invalid(os.path.join(ROOT_DIR, rel_path.replace("/", os.sep)), int(meta["bytes"]))
    ]
    if not missing_or_pointers:
        return

    # 1. Try git lfs pull if git-lfs is installed
    try:
        subprocess.run(["git", "lfs", "pull"], cwd=ROOT_DIR, check=False, timeout=120)
    except Exception:
        pass

    # 2. Fallback: download any remaining LFS binary directly from GitHub Media / LFS CDN
    token = _get_github_token()
    headers = {"User-Agent": "DoseWeave-Setup/1.0"}
    if token:
        headers["Authorization"] = f"token {token}"

    for rel_path, meta in lfs_items:
        full_path = os.path.join(ROOT_DIR, rel_path.replace("/", os.sep))
        expected_size = int(meta["bytes"])
        expected_sha = meta["sha256"]
        if not _is_lfs_pointer_or_invalid(full_path, expected_size) and sha256_file(full_path) == expected_sha:
            continue

        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        media_url = f"https://media.githubusercontent.com/media/{repo}/main/{rel_path}"
        print(f"Downloading Git LFS binary {rel_path} ({expected_size:,} bytes) from {media_url}...")
        with requests.get(media_url, headers=headers, stream=True, timeout=180) as resp:
            resp.raise_for_status()
            with open(full_path, "wb") as out_f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        out_f.write(chunk)
        got_sha = sha256_file(full_path)
        if got_sha != expected_sha:
            raise RuntimeError(f"Downloaded LFS artifact {rel_path} failed SHA-256 check ({got_sha} != {expected_sha}).")


def verify_all_artifacts(manifest: dict, strict: bool = True) -> bool:
    ok = True
    print("\n=== Verifying Runtime Artifact Integrity (SHA-256) ===")
    for rel_path, meta in manifest.get("artifacts", {}).items():
        full_path = os.path.join(ROOT_DIR, rel_path.replace("/", os.sep))
        if not os.path.exists(full_path):
            print(f"[MISSING] {rel_path}")
            ok = False
            continue
        actual_size = os.path.getsize(full_path)
        expected_size = int(meta["bytes"])
        if actual_size != expected_size:
            print(f"[SIZE MISMATCH] {rel_path}: expected {expected_size:,}, got {actual_size:,}")
            ok = False
            continue
        actual_sha = sha256_file(full_path)
        expected_sha = meta["sha256"]
        if actual_sha != expected_sha:
            print(f"[CHECKSUM MISMATCH] {rel_path}: expected {expected_sha}, got {actual_sha}")
            ok = False
            continue
        print(f"[OK] {rel_path} ({actual_size:,} bytes, sha256={actual_sha[:12]}...)")

    if not ok and strict:
        raise RuntimeError(
            "One or more required runtime artifacts are missing or corrupted. "
            "Run `git lfs pull` and `python scripts/setup_runtime.py` to restore exact artifacts."
        )
    return ok


def ensure_env_templates() -> None:
    for env_rel, example_rel in [(".env", ".env.example"), ("maps/.env", "maps/.env.example")]:
        env_p = os.path.join(ROOT_DIR, env_rel.replace("/", os.sep))
        ex_p = os.path.join(ROOT_DIR, example_rel.replace("/", os.sep))
        if not os.path.exists(env_p) and os.path.exists(ex_p):
            shutil.copy2(ex_p, env_p)
            print(f"[INFO] Created {env_rel} from {example_rel} — populate credentials before production use.")


def setup_runtime(
    artifact_url: str = "",
    verify_only: bool = False,
    strict: bool = True,
    include_research: bool = False,
):
    print("=== DoseWeave AI Portable Runtime Setup ===")
    os.makedirs(os.path.join(ROOT_DIR, "data"), exist_ok=True)
    os.makedirs(os.path.join(ROOT_DIR, "models", "saved"), exist_ok=True)

    manifest = load_manifest()
    repo = manifest["repo"]
    tag = manifest["release_tag"]
    runtime_bundle = manifest["runtime_bundle"]
    research_bundle = manifest.get("research_bundle", "")

    if verify_only:
        verify_all_artifacts(manifest, strict=strict)
        return

    ensure_env_templates()

    # 0. Restore Git LFS model binaries if Render/clone left LFS pointer stubs
    _restore_git_lfs_artifacts(manifest)

    # 1. Restore runtime bundle (clinical_knowledge.db + scheduling_knowledge.parquet) if missing
    need_runtime_bundle = any(
        not os.path.exists(os.path.join(ROOT_DIR, p.replace("/", os.sep)))
        for p, m in manifest.get("artifacts", {}).items()
        if m.get("storage") == "github_release_runtime"
    )
    if need_runtime_bundle:
        zip_path = os.path.join(ROOT_DIR, "data", runtime_bundle)
        url = (artifact_url or os.getenv("DOSEWEAVE_ARTIFACT_URL", "")).strip()
        _download_release_asset(repo, tag, runtime_bundle, zip_path, custom_url=url)
        expected_bundle_sha = manifest.get("bundles", {}).get(runtime_bundle, {}).get("sha256")
        if expected_bundle_sha:
            got_sha = sha256_file(zip_path)
            if got_sha != expected_bundle_sha:
                os.remove(zip_path)
                raise RuntimeError(f"Downloaded {runtime_bundle} failed SHA-256 check ({got_sha} != {expected_bundle_sha}).")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(ROOT_DIR)
        os.remove(zip_path)
        print(f"[OK] Extracted {runtime_bundle}")

    # 2. Optional full research/handover restoration
    if include_research and research_bundle:
        handover_dir = os.path.join(ROOT_DIR, "DoseWeave_COMPLETE_HANDOVER")
        ml_part_dir = os.path.join(ROOT_DIR, "data", "ml_partitions")
        if not os.path.exists(handover_dir) or not os.path.exists(ml_part_dir):
            res_zip = os.path.join(ROOT_DIR, "data", research_bundle)
            _download_release_asset(repo, tag, research_bundle, res_zip)
            expected_res_sha = manifest.get("bundles", {}).get(research_bundle, {}).get("sha256")
            if expected_res_sha:
                got_sha = sha256_file(res_zip)
                if got_sha != expected_res_sha:
                    os.remove(res_zip)
                    raise RuntimeError(f"Downloaded {research_bundle} failed SHA-256 check.")
            with zipfile.ZipFile(res_zip, "r") as zf:
                zf.extractall(ROOT_DIR)
            os.remove(res_zip)
            print(f"[OK] Extracted {research_bundle}")

    # 3. Verify all runtime model + clinical DB artifacts strictly
    verify_all_artifacts(manifest, strict=strict)

    # 4. Initialize SQLite application database (safe if doseweave.db was already restored)
    from database.database import init_db
    init_db(force=True)
    print("[OK] Application database ready (data/doseweave.db)")

    # 5. Report SMTP status without printing any secrets
    from services.email_service import email_service
    smtp_ok, smtp_msg = email_service.is_configured()
    print(f"[{'OK' if smtp_ok else 'INFO'}] Email delivery: {smtp_msg}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DoseWeave AI Runtime Setup & Integrity Verifier")
    parser.add_argument("--artifact-url", default="", help="Optional direct URL for runtime bundle zip")
    parser.add_argument("--verify-only", action="store_true", help="Only verify SHA-256 checksums of runtime artifacts")
    parser.add_argument("--non-strict", action="store_true", help="Warn instead of failing on missing artifacts")
    parser.add_argument("--include-research", action="store_true", help="Also restore DoseWeave_COMPLETE_HANDOVER & data/ml_partitions")
    args = parser.parse_args()
    setup_runtime(
        artifact_url=args.artifact_url,
        verify_only=args.verify_only,
        strict=not args.non_strict,
        include_research=args.include_research,
    )
