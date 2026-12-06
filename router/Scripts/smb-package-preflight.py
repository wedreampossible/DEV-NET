#!/usr/bin/env python3
"""Freeze and authenticate the approved SMB APK closure, then simulate it on wired OpenWrt."""
import csv
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import os
import re
import runpy
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "Reports/SMB-SHARE"
SUPPORT = runpy.run_path(str(ROOT / "Scripts/htop-wired.py"))
TRANSPORT = SUPPORT["TRANSPORT"]
MANIFEST = REPORT / "package-sizes.tsv"
MANIFEST_SHA = "5a6e269cecf1b95b4f938da87a42a196e6e3a563de61ef17f125eedec1f265db"
INDICES = {
    "base": ROOT / "Scripts/packages/base/packages.adb",
    "packages": ROOT / "Scripts/packages/packages/packages.adb",
    "target": ROOT / "Scripts/packages/target/packages.adb",
    "kmods": ROOT / "Reports/ZRAM-TRIAL/feed/kmods/packages.adb",
}
RELEASE = "https://downloads.openwrt.org/releases/25.12.6"
ARCH = "aarch64_cortex-a53"
KABI = "6.12.112-1-b5fefb5a894e3008353ac9f988245f52"

SIMULATE = r"""
check_card
require_mount /rwm ubifs /dev/ubi0_2
db info -e 'kernel=6.12.112~b5fefb5a894e3008353ac9f988245f52-r1' >/dev/null
printf 'BOOT %s\n' "$boot"
df -Pk /overlay
cat /proc/swaps
umask 077
scratch=$(mktemp -d /tmp/wilko-smb-plan.XXXXXX)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"
mkdir base packages target kmods
tar -xf -
sha256sum -cs SHA256SUMS
for feed in base packages target kmods; do
    apk --network=no --cache=no --logfile=no verify "$feed/packages.adb"
    echo "$scratch/$feed/packages.adb" >> feeds
done
echo BEGIN_SIMULATION
apk --network=no --cache=no --logfile=no --interactive=no --progress=no --repositories-file "$scratch/feeds" add --simulate 'ksmbd-server=3.5.6-r1'
echo END_SIMULATION
"""


def manifest():
    if sha256(MANIFEST.read_bytes()).hexdigest() != MANIFEST_SHA:
        raise ValueError("The owner's approved package manifest changed")
    with MANIFEST.open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    if (len({r["name"] for r in rows}) != 14 or len(rows) != 14
            or sum(int(r["installed_bytes"]) for r in rows) != 1070496):
        raise ValueError("Package count or installed bytes differ from the approval")
    return rows


def freeze(folder, reader, rows):
    """Authenticate against the release APK reader, signed indexes and individual file hashes."""
    kit = runpy.run_path(str(ROOT / "Reports/ROUND-009/compat/board-ucode-fixture.py"))
    if sha256(kit["ROOTFS"].read_bytes()).hexdigest() != kit["ROOTFS_SHA"]:
        raise ValueError("Release APK reader digest mismatch")
    subprocess.run(["tar", "--no-same-owner", "-xzf", kit["ROOTFS"], "-C", reader,
                    "./lib", "./usr/lib", "./usr/bin/apk", "./etc/apk/keys"], check=True)
    apk = [reader / "lib/ld-musl-x86_64.so.1", "--library-path", f"{reader}/lib:{reader}/usr/lib",
           reader / "usr/bin/apk", "--keys-dir", reader / "etc/apk/keys", "--network=no", "--logfile=no"]
    headers, files = {}, {}
    for feed, original in INDICES.items():
        (folder / feed).mkdir()
        key = f"{feed}/packages.adb"
        files[key] = folder / key
        shutil.copyfile(original, files[key])
        subprocess.run([*apk, "verify", files[key]], check=True)
        dump = subprocess.check_output([*apk, "adbdump", files[key]], text=True)
        headers[feed] = dump.split("\n  - name: ")[1:]
    for row in rows:
        name, ver, feed = (row[k] for k in ("name", "version", "feed"))
        entry, = [e for e in headers[feed] if e.startswith(name + "\n")]
        meta = dict(re.findall(r"^    ([\w-]+): (\S+)$", entry, re.M))
        if (meta["version"], meta["arch"], meta["installed-size"], meta["file-size"], meta["hashes"]) != (
                ver, ARCH, row["installed_bytes"], row["archive_bytes"], row["metadata_sha256"]):
            raise ValueError(f"{name} differs from the approved signed metadata")
        origin = (f"{RELEASE}/targets/qualcommax/ipq60xx/kmods/{KABI}" if feed == "kmods"
                  else f"{RELEASE}/packages/{ARCH}/{feed}")
        filename = f"{name}-{ver}.apk"
        key = f"{feed}/{filename}"
        path = folder / key
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                        "--proto-redir", "=https", "--max-time", "90", "--retry", "2", "--output", path,
                        f"{origin}/{filename}"], check=True)
        if path.stat().st_size != int(row["archive_bytes"]):
            raise ValueError(f"{name} archive length mismatch")
        SUPPORT["verify_payload"](path, meta["hashes"], apk)
        files[key] = path
    return files


def check_solver(output, rows):
    start, end = "BEGIN_SIMULATION\n", "\nEND_SIMULATION"
    if output.count(start) != 1 or output.count(end) != 1:
        raise ValueError("Incomplete native APK solver output")
    lines = output.split(start)[1].split(end)[0].splitlines()
    if len(lines) != 15 or not re.fullmatch(r"OK: .+ in \d+ packages", lines[-1]):
        raise ValueError("Live APK transaction differs from the approved plan")
    actual = []
    for i, line in enumerate(lines[:-1], 1):
        match = re.fullmatch(r"\(\s*(\d+)/14\) Installing ([\w.-]+) \(([^\s)]+)\)", line)
        if not match or int(match[1]) != i:
            raise ValueError(f"Unapproved APK action: {line}")
        actual.append((match[2], match[3]))
    if sorted(actual) != sorted((r["name"], r["version"]) for r in rows):
        raise ValueError("Live package names or versions differ from the approval")


def main():
    os.umask(0o077)
    if socket.gethostname() != "wilko-pc":
        sys.exit("Run on wired wilko-pc")
    rows = manifest()
    source = TRANSPORT["wired_source"]()
    with tempfile.TemporaryDirectory() as temp:
        reader = Path(temp)
        pin = reader / "known_hosts"
        pin.write_text(TRANSPORT["pinned_key"](Path.home() / ".ssh/known_hosts"))
        ssh = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(Path.home() / ".ssh/wilko-openwrt")]
        for option in (f"UserKnownHostsFile={pin}", "GlobalKnownHostsFile=/dev/null", "HostKeyAlgorithms=ssh-ed25519",
                       "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "BatchMode=yes", "IdentitiesOnly=yes",
                       "IdentityAgent=none", "ClearAllForwardings=yes", "ForwardAgent=no",
                       "PreferredAuthentications=publickey", "ConnectTimeout=6"):
            ssh += ["-o", option]
        folder = Path(tempfile.mkdtemp(prefix="wired-", dir=REPORT))
        print("Package evidence directory", folder, flush=True)
        files = freeze(folder, reader, rows)
        sums = "\n".join(f"{sha256(path.read_bytes()).hexdigest()}  {key}" for key, path in sorted(files.items())) + "\n"
        (folder / "SHA256SUMS").write_text(sums)
        body = (ROOT / "Scripts/extroot-common.sh").read_text() + "\n" + SUPPORT["STATE"] + SIMULATE
        result = subprocess.run([*ssh, "root@" + TRANSPORT["ROUTER"], "sh -c " + shlex.quote(body)],
                                input=SUPPORT["bundle"](files), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = result.stdout.decode(errors="replace")
        (folder / "live-dry-run.log").write_text(datetime.now(timezone.utc).isoformat() + "\n" + output
                                                + f"\nSSH exit {result.returncode}\n")
        print(output, flush=True)
        result.check_returncode()
        check_solver(output, rows)
        message = "Authenticated 14 archives. Native simulation matched 14 additions, 1,070,496 installed bytes, zero upgrades and zero removals."
        (folder / "verified.txt").write_text(message + "\n")
        print(message)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"HOLD {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"HOLD {error}")
