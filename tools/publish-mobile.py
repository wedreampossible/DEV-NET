"""Copy a verified DEV-NET build to the enrolled router over private SSH."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import runpy
import tempfile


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


def publish_wired(apk):
    """Retry the exact latest shared build when the signing tablet cannot reach its publisher."""
    root = Path(__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
    allowed = runpy.run_path(str(root / "tools/shared-build.py"))["REMOTES"]
    if git("remote", "get-url", "origin") not in allowed:
        raise ValueError("Expected the shared DEV-NET repository")
    git("fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main")
    tree = git("rev-parse", "refs/remotes/origin/main")
    receipts = sorted(name for name in git("ls-tree", "-r", "--name-only", tree, "reports/builds").splitlines()
                      if re.fullmatch(r"reports/builds/[0-9]{8}T[0-9]{6}Z-mobile-[a-f0-9]+\.md", name))
    if not receipts:
        raise ValueError("No shared mobile build receipt")
    receipt = git("show", tree + ":" + receipts[-1])
    expected = re.search(r"^SHA-256: `([a-f0-9]{64})`$", receipt, re.M)
    size = apk.stat().st_size
    if not 0 < size <= 64 * 1024 * 1024:
        raise ValueError("Invalid APK size")
    data = apk.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if (not expected or expected[1] != digest or f"Bytes: {len(data)}" not in receipt.splitlines()
            or "Build exit code: 0" not in receipt.splitlines()):
        raise ValueError("APK does not match the latest passing mobile build on shared main")
    pinned_ssh = runpy.run_path(str(root / "router/Scripts/smb-deploy-wired.py"))["pinned_ssh"]
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ('set -eu; test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800; '
               'SSH_ORIGINAL_COMMAND=' + digest + ' /usr/libexec/devnet-publish-apk')
        result = subprocess.check_output(pinned_ssh(Path(tmp)) + [cmd],
                                         input=f"{len(data)}\n".encode() + data).decode().strip()
    if result != digest:
        raise RuntimeError("Router did not confirm the APK")
    print(f"Verified on router microSD: DEV-NET-latest.apk ({digest})")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--wired":
        publish_wired(Path(sys.argv[2]))
    else:
        publish_mobile(Path(sys.argv[1]), Path(sys.argv[2]))
