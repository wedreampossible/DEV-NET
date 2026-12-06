"""Copy a verified DEV-NET build to the enrolled router over private SSH."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


def publish_mobile(apk, config):
    settings = json.loads(config.read_text())
    signer = settings["signer_sha256"].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", signer):
        raise ValueError("Invalid publishing certificate fingerprint")
    verified = subprocess.check_output(["apksigner", "verify", "--print-certs", str(apk)], text=True)
    actual = re.findall(r"^(?:Signer #\d+|V[\d.]+ Signer:) certificate SHA-256 digest: ([a-fA-F0-9]{64})$", verified, re.M)
    if {s.lower() for s in actual} != {signer}:
        raise ValueError("APK was not signed by the enrolled DEV-NET certificate")
    with apk.open("rb") as src:
        size = apk.stat().st_size
        digest = hashlib.file_digest(src, "sha256").hexdigest()
        src.seek(0)
        command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                   "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=10",
                   "devnet-apk-publisher", digest]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                proc.stdin.write(f"{size}\n".encode())
                shutil.copyfileobj(src, proc.stdin)
            finally:
                proc.stdin.close()
            result = proc.stdout.read().decode().strip()
            if proc.wait() or result != digest:
                raise RuntimeError("Router did not confirm the APK. Retry the saved build when connected.")
    print(f"Verified on router microSD: DEV-NET-latest.apk ({digest})")


if __name__ == "__main__":
    publish_mobile(Path(sys.argv[1]), Path(sys.argv[2]))
