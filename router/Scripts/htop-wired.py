#!/usr/bin/env python3
"""Check htop over pinned wired SSH. A human must approve the live APK plan."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import io
import os
import re
import runpy
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "Reports/HTOP.md"
TRANSPORT = runpy.run_path(str(ROOT / "Scripts/ROUND-011/inspect-p2.py"))
COMPAT = ROOT / "Reports/ROUND-009/compat"
PIN = "3.5.3-r1"
FEEDS = {"htop": "packages", "libncurses6": "base", "terminfo": "base"}
ARCH = "aarch64_cortex-a53"
STATE = r"""
set -eu
set -o pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
board=$(ubus call system board)
for item in board_name=glinet,gl-axt1800 release.version=25.12.6 release.revision=r33311-981c978eff release.target=qualcommax/ipq60xx; do
    [ "$(echo "$board" | jsonfilter -e "@.${item%%=*}")" = "${item#*=}" ] || die "board or release changed"
done
check_root
require_mount /overlay ext4 /dev/mmcblk0p2
require_mount /tmp tmpfs tmpfs
[ "$(read_hex "$TARGET" 1128 16)" = 3907d375a57b4b1c9eaab600c1f13d85 ] || die "p2 UUID"
awk '$5=="/overlay" && $3=="179:2" && $NF~/(^|,)rw(,|$)/ {ok=1} END{exit !ok}' /proc/self/mountinfo
awk 'NR==2 && $1=="/dev/zram0" && $3==262140 {ok=1} END{exit !(ok && NR==2)}' /proc/swaps
[ "$(cat /sys/block/zram0/disksize)" = 268435456 ] || die "ZRAM size"
boot=$(cat /proc/sys/kernel/random/boot_id)
boot_state=$(sha256sum /proc/self/mountinfo | cut -d' ' -f1)
db() { apk --repositories-file /dev/null --network=no --cache=no --logfile=no "$@"; }
"""
INVENTORY = r"""
printf 'BOOT %s\nMOUNTS %s\n' "$boot" "$boot_state"
df -Pk /overlay
echo 'SWAP 256 MiB /dev/zram0 only'
db info -e libc >/dev/null
if db info -e htop >/dev/null; then
    [ -x "$(command -v htop)" ] || die 'htop registered but executable missing'
    echo 'HTOP installed'
else
    [ "$?" -eq 1 ] && ! command -v htop >/dev/null || die 'inconsistent htop inventory'
    echo 'HTOP missing'
fi
"""
STAGE = r"""
work=$(mktemp -d /tmp/wilko-htop.XXXXXX)
trap 'rm -rf "$work"' EXIT
cd "$work"
mkdir base packages
tar -xf -
sha256sum -cs SHA256SUMS
printf '%s\n' "$work/base/packages.adb" "$work/packages/packages.adb" > feeds
apk --network=no --cache=no --logfile=no verify base/packages.adb packages/packages.adb
feed_apk() { apk --network=no --cache=no --interactive=no --progress=no --repositories-file "$work/feeds" "$@"; }
feed_apk --logfile=no add --simulate 'htop=3.5.3-r1' > simulation
cat simulation
"""
PROOF = r"""
exe=$(command -v htop)
case "$exe" in /usr/bin/htop|/usr/sbin/htop|/bin/htop|/sbin/htop) ;; *) die "unexpected htop path";; esac
upper=/overlay/upper$exe
awk -v e="$exe" -v u="$upper" '$5!="/" && $5!="/overlay" &&
    ($5==e || $5==u || index(e,$5"/")==1 || index(u,$5"/")==1) {bad=1} END{exit bad}' /proc/self/mountinfo
owner=$(db info -W "$exe")
case "$owner" in *" is owned by htop-"*) ;; *) die 'htop ownership mismatch';; esac
ucode -e 'import * as fs from "fs"; let s=fs.lstat(ARGV[0]); if (s?.type!="file" || s.dev.major!=179 || s.dev.minor!=2) die("upper is not a regular file on p2");' "$upper"
cmp -s "$exe" "$upper" || die "htop differs from physical upper"
echo "$owner"
"$exe" --version
sha256sum "$exe" "$upper"
echo 'HTOP_BACKING /dev/mmcblk0p2 179:2'
"""


def section(title, message):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with REPORT.open("a") as output:
        output.write(f"\n## {title} · {stamp}\n\n{message.rstrip()}\n")
    print(message, flush=True)


def bundle(files):
    contents = {name: path.read_bytes() for name, path in files.items()}
    contents["SHA256SUMS"] = "".join(f"{sha256(b).hexdigest()}  {n}\n" for n, b in contents.items()).encode()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, data in contents.items():
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o600
            tar.addfile(member, io.BytesIO(data))
    return stream.getvalue()


def additions(sim):
    rows = re.findall(r"^\(.*$", sim, re.M)
    result = {}
    for i, line in enumerate(rows, 1):
        m = re.fullmatch(r"\((\d+)/(\d+)\) Installing ([\w.+-]+) \(([^ )]+)\)", line)
        if not m or (int(m[1]), int(m[2])) != (i, len(rows)) or m[3] not in FEEDS or m[3] in result:
            raise ValueError("Unreviewed solver action: " + line)
        result[m[3]] = m[4]
    if result.get("htop") != PIN:
        raise ValueError("The solver did not select the pinned htop release")
    return result, "\n".join(rows)


def verify_payload(path, expected, apk):
    """Bind the metadata to the signed index and verify every regular file's data block."""
    raw = path.read_bytes()
    if raw[:4] != b"ADBd":
        raise ValueError("Unexpected APK encoding")
    data = zlib.decompress(raw[4:], -15)
    if data[:8] != b"ADB.pckg":
        raise ValueError("Unexpected APK schema")
    offset, blocks = 8, {}
    while offset < len(data):
        tag, = struct.unpack_from("<I", data, offset)
        size, kind = tag & 0x3fffffff, tag >> 30
        if size < 4 or offset + size > len(data):
            raise ValueError("Invalid APK block size")
        payload = data[offset+4:offset+size]
        if offset == 8 and kind == 0:
            if sha256(payload).hexdigest() != expected:
                raise ValueError("Package metadata differs from the signed index")
        elif offset > 8 and kind == 2:
            coord = struct.unpack_from("<II", payload)
            if coord in blocks:
                raise ValueError("Duplicate APK file data")
            blocks[coord] = payload[8:]
        else:
            raise ValueError("Unexpected APK block")
        offset += (size + 7) & ~7
    if offset != len(data) or offset == 8:
        raise ValueError("Incomplete APK")
    meta = yaml.safe_load(subprocess.check_output([*apk, "adbdump", path]))
    binaries = []
    for di, folder in enumerate(meta["paths"], 1):
        for fi, entry in enumerate(folder.get("files", []), 1):
            if "target" in entry:
                continue
            content = blocks.pop((di, fi), b"")
            if len(content) != entry.get("size", 0) or sha256(content).hexdigest() != entry["hash"]:
                raise ValueError("Package file data failed authentication")
            filename = Path(folder.get("name", "")) / entry["name"]
            if filename.as_posix() in ("usr/bin/htop", "usr/sbin/htop", "bin/htop", "sbin/htop"):
                binaries.append(entry["hash"])
    if blocks:
        raise ValueError("Unreferenced APK data")
    return binaries


def authenticate(tmp, actions, files):
    support = runpy.run_path(str(COMPAT / "board-ucode-fixture.py"))
    archive = support["ROOTFS"]
    if sha256(archive.read_bytes()).hexdigest() != support["ROOTFS_SHA"]:
        raise ValueError("Release APK reader digest mismatch")
    reader = tmp / "reader"
    reader.mkdir()
    subprocess.run(["tar", "--no-same-owner", "-xzf", archive, "-C", reader, "./lib", "./usr/lib",
                    "./usr/bin/apk", "./etc/apk/keys"], check=True)
    apk = [reader/"lib/ld-musl-x86_64.so.1", "--library-path", f"{reader}/lib:{reader}/usr/lib",
           reader/"usr/bin/apk", "--keys-dir", reader/"etc/apk/keys", "--network=no", "--logfile=no"]
    binaries = []
    total = 0
    details = []
    for name, version in actions.items():
        feed = FEEDS[name]
        index = files[f"{feed}/packages.adb"]
        subprocess.run([*apk, "verify", index], check=True)
        dump = subprocess.check_output([*apk, "adbdump", index], text=True)
        rows = [entry for entry in dump.split("\n  - name: ") if entry.startswith(name + "\n")]
        row, = rows
        meta = dict(re.findall(r"^    ([\w-]+): (\S+)$", row, re.M))
        if meta["version"] != version or meta["arch"] != ARCH:
            raise ValueError("Package identity differs from the signed index")
        filename = f"{name}-{version}.apk"
        path = tmp / filename
        url = f"https://downloads.openwrt.org/releases/25.12.6/packages/{ARCH}/{feed}/{filename}"
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                        "--proto-redir", "=https", "--max-time", "90", "--output", path, url], check=True)
        if path.stat().st_size != int(meta["file-size"]):
            raise ValueError("Package length differs from the release index")
        verified = verify_payload(path, meta["hashes"], apk)
        if len(verified) != int(name == "htop"):
            raise ValueError("Unexpected package ownership of the htop executable")
        binaries.extend(verified)
        files[f"{feed}/{filename}"] = path
        size = int(meta["installed-size"])
        total += size
        details.append(f"| {name} | {version} | {size:,} |")
    exe_hash, = binaries
    return details, total, exe_hash


def main():
    os.umask(0o077)
    if socket.gethostname() != "wilko-pc":
        sys.exit("Run from wired wilko-pc")
    source = TRANSPORT["wired_source"]()
    home = Path.home() / ".ssh"
    with tempfile.TemporaryDirectory(prefix="wilko-htop-") as scratch:
        tmp = Path(scratch)
        pin = tmp / "known_hosts"
        pin.write_text(TRANSPORT["pinned_key"](home/"known_hosts"))
        ssh = ["ssh", "-4", "-F", "/dev/null", "-b", source, "-i", str(home/"wilko-openwrt")]
        for opt in (f"UserKnownHostsFile={pin}", "GlobalKnownHostsFile=/dev/null", "HostKeyAlgorithms=ssh-ed25519",
                    "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "BatchMode=yes", "IdentitiesOnly=yes",
                    "IdentityAgent=none", "PreferredAuthentications=publickey", "ClearAllForwardings=yes",
                    "ForwardAgent=no", "ConnectTimeout=6"):
            ssh += ["-o", opt]
        guards = (ROOT/"Scripts/extroot-common.sh").read_text() + "\n" + STATE
        same = ""

        def remote(body, data=b"", tty=False):
            command = "sh -c " + shlex.quote(guards + "\n" + same + "\n" + body)
            args = [*ssh, "-tt" if tty else "-T", "root@" + TRANSPORT["ROUTER"], command]
            if tty:
                subprocess.run(args, check=True)
                return ""
            return subprocess.check_output(args, input=data).decode()

        initial = remote(INVENTORY)
        section("Live inventory", "```text\n" + initial + "```")
        boot = re.search(r"^BOOT ([0-9a-f-]{36})$", initial, re.M)[1]
        mounts = re.search(r"^MOUNTS ([0-9a-f]{64})$", initial, re.M)[1]
        same = f'[ "$boot" = {boot} ] && [ "$boot_state" = {mounts} ] || die "boot or mounts changed"'
        proof = PROOF
        if "HTOP missing" in initial.splitlines():
            files = {}
            for feed in sorted(set(FEEDS.values())):
                index = tmp / f"{feed}.adb"
                shutil.copyfile(ROOT / "Scripts/packages" / feed / "packages.adb", index)
                files[f"{feed}/packages.adb"] = index
            simulation = remote(STAGE, bundle(files))
            print(simulation, flush=True)
            actions, lines = additions(simulation)
            details, total, exe_hash = authenticate(tmp, actions, files)
            proof += f'\nprintf "%s  %s\\n" {exe_hash} "$exe" | sha256sum -c -\n'
            section("Authenticated live installation proposal", "\n".join([
                "| Package to add | Version | Installed bytes |", "|---|---|---:|", *details, "",
                f"Total installed payload **{total:,} bytes**. Upgrades 0. Removals 0.", "",
                "```text", simulation.rstrip(), "```"]))
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                sys.exit("Interactive wired terminal required for approval and htop")
            if input("Type INSTALL to approve exactly the changes above, or press Enter to stop: ").strip() != "INSTALL":
                print("Stopped before installation.")
                return
            section("WILKO installation authorization", f"Approved on wired wilko-pc for boot `{boot}`.\n\n```text\n{lines}\n```")
            # Compare with the whole dry run, from the same feed bytes, immediately before committing.
            expected = simulation[simulation.index(lines):].strip()
            apply = STAGE + '\n[ "$(cat simulation)" = ' + shlex.quote(expected) + ' ] || die "APK transaction changed"\n'
            apply += "feed_apk add 'htop=3.5.3-r1'\n"
            output = remote(apply, bundle(files))
            section("APK transaction", "```text\n" + output + "```")
        print(remote(proof), flush=True)
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            sys.exit("Interactive wired terminal required to open htop")
        print("Opening htop over wired SSH. Press q to finish.", flush=True)
        remote('test -t 0 && test -t 1 || die "PTY required"\n'
               'work=$(mktemp -d /tmp/wilko-htop-ui.XXXXXX)\ntrap \'rm -rf "$work"\' EXIT\n'
               'HOME="$work" XDG_CONFIG_HOME="$work" TERM=xterm htop', tty=True)
        final = remote(proof + "\n" + INVENTORY)
        section("Terminal acceptance and remaining app space", "htop exited successfully from the wired SSH terminal. "
                "The available column is in KiB.\n\n```text\n" + final + "```")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"HOLD {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"HOLD {error}")
