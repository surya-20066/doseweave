"""
DoseWeave AI - Encrypted Sensitive Data Backup
Packages sensitive local state (data/doseweave.db, .env, maps/.env) into a
password-encrypted archive (.enc) using PBKDF2-HMAC-SHA256 (600,000 iterations)
and Fernet (AES-128-CBC + HMAC-SHA256). Never upload the output to GitHub.
"""

import argparse
import base64
import getpass
import io
import json
import os
import sys
import zipfile
from datetime import datetime, timezone

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SENSITIVE_PATHS = [
    "data/doseweave.db",
    ".env",
    "maps/.env",
]
PBKDF2_ITERATIONS = 600_000


def _derive_fernet_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def create_encrypted_backup(output_path: str, passphrase: str) -> int:
    if not passphrase or len(passphrase) < 8:
        raise ValueError("Passphrase must be at least 8 characters long.")

    buf = io.BytesIO()
    included = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in SENSITIVE_PATHS:
            full = os.path.join(ROOT_DIR, rel.replace("/", os.sep))
            if os.path.exists(full):
                zf.write(full, rel)
                included.append(rel)

    if not included:
        raise FileNotFoundError("No sensitive files found to back up (data/doseweave.db, .env, maps/.env).")

    salt = os.urandom(16)
    key = _derive_fernet_key(passphrase, salt)
    token = Fernet(key).encrypt(buf.getvalue())

    envelope = {
        "format": "doseweave-sensitive-backup-v1",
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kdf": "PBKDF2-HMAC-SHA256",
        "iterations": PBKDF2_ITERATIONS,
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "included_files": included,
        "payload_b64": base64.b64encode(token).decode("ascii"),
    }

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(envelope, f, indent=2)
    return len(included)


def main():
    parser = argparse.ArgumentParser(description="Create an encrypted backup of DoseWeave sensitive files.")
    parser.add_argument(
        "-o", "--output",
        default=os.path.join(os.path.expanduser("~"), "doseweave_sensitive_backup.enc"),
        help="Output encrypted backup path (default: ~/doseweave_sensitive_backup.enc)",
    )
    parser.add_argument("--passphrase", default=os.getenv("DOSEWEAVE_BACKUP_PASSPHRASE", ""), help="Backup passphrase")
    args = parser.parse_args()

    pw = args.passphrase
    if not pw:
        pw1 = getpass.getpass("Enter backup encryption passphrase (min 8 chars): ")
        pw2 = getpass.getpass("Confirm passphrase: ")
        if pw1 != pw2:
            print("[ERROR] Passphrases do not match.", file=sys.stderr)
            sys.exit(1)
        pw = pw1

    count = create_encrypted_backup(args.output, pw)
    print(f"[OK] Encrypted backup created at {args.output} ({count} sensitive files protected).")
    print("[IMPORTANT] Store this .enc file and passphrase offline or in encrypted cloud storage — NEVER commit to GitHub.")


if __name__ == "__main__":
    main()
