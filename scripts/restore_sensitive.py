"""
DoseWeave AI - Encrypted Sensitive Data Restoration
Decrypts a backup created by scripts/backup_sensitive.py and restores
data/doseweave.db, .env, and maps/.env into the local repository.
"""

import argparse
import base64
import getpass
import io
import json
import os
import sys
import zipfile

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def restore_encrypted_backup(input_path: str, passphrase: str, target_root: str = ROOT_DIR) -> list:
    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Backup file not found: {input_path}")

    with open(input_path, "r", encoding="utf-8") as f:
        envelope = json.load(f)

    if envelope.get("format") != "doseweave-sensitive-backup-v1":
        raise ValueError(f"Unsupported backup format: {envelope.get('format')}")

    salt = base64.b64decode(envelope["salt_b64"])
    iterations = int(envelope["iterations"])
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
    token = base64.b64decode(envelope["payload_b64"])

    try:
        zip_bytes = Fernet(key).decrypt(token)
    except InvalidToken as exc:
        raise ValueError("Decryption failed: invalid passphrase or corrupted backup file.") from exc

    restored = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for member in zf.namelist():
            norm = member.replace("\\", "/").lstrip("/")
            if ".." in norm.split("/"):
                raise ValueError(f"Unsafe archive path rejected: {member}")
            dest = os.path.join(target_root, norm.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as out_f:
                out_f.write(zf.read(member))
            restored.append(norm)
    return restored


def main():
    parser = argparse.ArgumentParser(description="Restore DoseWeave sensitive files from an encrypted backup.")
    parser.add_argument(
        "-i", "--input",
        default=os.path.join(os.path.expanduser("~"), "doseweave_sensitive_backup.enc"),
        help="Encrypted backup file path (default: ~/doseweave_sensitive_backup.enc)",
    )
    parser.add_argument("--passphrase", default=os.getenv("DOSEWEAVE_BACKUP_PASSPHRASE", ""), help="Backup passphrase")
    args = parser.parse_args()

    pw = args.passphrase or getpass.getpass("Enter backup decryption passphrase: ")
    restored = restore_encrypted_backup(args.input, pw)
    print(f"[OK] Restored {len(restored)} sensitive file(s): {', '.join(restored)}")


if __name__ == "__main__":
    main()
