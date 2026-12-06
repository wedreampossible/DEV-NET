#!/usr/bin/env python3
"""Make a private, verified laptop snapshot of DEV-NET. Never deploys to a router."""
import argparse
from datetime import datetime
import fcntl
import hashlib
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OPS = Path.home() / "WILKO-SmartWAN"
DEFAULT = OPS / "Backups" / "Build snapshots"


def sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def run(args, **kwargs):
    return sp.run(args, check=True, **kwargs)


def latest_receipt(target):
    for path in sorted((ROOT / "reports/builds").glob(f"*-{target}-*.md"), reverse=True):
        data = path.read_text()
        match = re.search(r"(?m)^SHA-256: `([a-f0-9]{64})`$", data)
        artifact = re.search(r"(?m)^Artifact: `([\w.+-]+)`$", data)
        if match and artifact:
            return path, artifact[1], match[1]
    raise ValueError(f"No successful shared {target} build receipt")


def include_source(out):
    run(["git", "bundle", "create", str(out / "source.bundle"), "--all"], cwd=ROOT)
    run(["git", "bundle", "verify", str(out / "source.bundle")], cwd=ROOT, capture_output=True)
    # Capture unfinished work too. A local private backup never publishes a file.
    names = sp.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT)
    files = [n for n in names.split(b"\0") if n and os.path.lexists(ROOT / os.fsdecode(n))]
    run(["tar", "--zstd", "-cf", out / "working-tree.tar.zst", "--null", "-T", "-"], cwd=ROOT,
        input=b"\0".join(files) + b"\0")
    run(["tar", "--zstd", "-df", out / "working-tree.tar.zst"], cwd=ROOT)


def include_builds(out, kits, with_router=False):
    include_source(out)
    for t in ("router", "mobile"):
        receipt, filename, expected = latest_receipt(t)
        candidates = [ROOT / "router/build" / filename, ROOT / "projects/devnet-mobile/build" / filename,
                      Path.home() / ".local/state/devnet-build-artifacts" / expected]
        # A mobile build may have been published on the Samsung. Reuse only bytes
        # matching its shared build receipt from a local installer or prior backup.
        if t == "mobile":
            candidates.extend([Path.home() / "Downloads" / filename, Path.home() / "Downloads/DEV-NET-latest.apk"])
            for kit in kits:
                candidates.extend(kit.glob("*.apk"))
            candidates.extend((OPS / "Backups").glob("DEV-NET-*/owner-recovery/*.apk"))
            candidates.extend(DEFAULT.glob("*/devnet-mobile-*.apk"))
            candidates.extend((DEFAULT / "Automatic").glob("*/" + filename))
        for path in candidates:
            if path.is_file() and sha(path) == expected:
                shutil.copyfile(path, out / filename)
                if sha(out / filename) != expected:
                    raise ValueError(f"{filename} changed during backup")
                break
        else:
            if t != "mobile" or not with_router:
                raise ValueError(f"Copy {filename} matching {receipt.name} into Downloads, or choose the wired backup for a published APK")
            pinned = runpy.run_path(str(ROOT / "router/Scripts/smb-deploy-wired.py"))["pinned_ssh"]
            with tempfile.TemporaryDirectory(prefix="devnet-ssh-", dir="/tmp") as tmp:
                ssh = pinned(Path(tmp))
                with (out / filename).open("wb") as apk:
                    run(ssh + ["cat /mnt/nas/DEV-NET-Apps/DEV-NET-latest.apk"], stdout=apk)
            if sha(out / filename) != expected:
                raise ValueError("The published APK differs from the laptop’s latest shared build receipt")
        shutil.copyfile(receipt, out / receipt.name)
    include_kits(out, kits)


def include_kits(out, kits):
    for i, kit in enumerate(kits):
        run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=kit)
        dest = out / f"flash-kit-{i+1}"
        shutil.copytree(kit, dest, symlinks=True)
        run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=dest)


def capture_router(out):
    pinned = runpy.run_path(str(ROOT / "router/Scripts/smb-deploy-wired.py"))["pinned_ssh"]
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, tempfile.TemporaryDirectory(prefix="devnet-ssh-", dir="/tmp") as trust:
        work = Path(tmp)
        ssh = pinned(Path(trust))
        def read(cmd):
            return sp.check_output(ssh + ['set -eu; test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800; ' + cmd])
        def layout():
            return read('cat /proc/sys/kernel/random/boot_id; awk \'$5=="/overlay"||$5=="/mnt/nas"||$5=="/rwm"{print $3,$4,$5,$(NF-2),$(NF-1)}\' /proc/self/mountinfo; block info')
        initial = layout()
        for record in (b"179:2 / /overlay ext4 /dev/mmcblk0p2", b"179:3 / /mnt/nas ext4 /dev/mmcblk0p3", b"/rwm ubifs /dev/ubi0_2"):
            if record not in initial:
                raise ValueError("Reference storage layout differs. No source files changed.")
        (out / "storage.txt").write_bytes(initial)
        (out / "board.json").write_bytes(read("ubus call system board"))
        (out / "packages.json").write_bytes(read("apk query --installed --fields name,version --format json '*'"))
        (out / "config.tar.gz").write_bytes(read("/sbin/sysupgrade -b -"))
        with tarfile.open(out / "config.tar.gz") as archive:
            if not any(m.name.lstrip("./") == "etc/config/network" for m in archive):
                raise ValueError("Incomplete native OpenWrt backup")
        for number, name in enumerate(("kernel", "rootfs")):
            node = f"/dev/ubi0_{number}"
            data = read(f'test "$(cat /sys/class/ubi/ubi0_{number}/name)" = {name}; cat {node}')
            if hashlib.sha256(data).hexdigest() != read("sha256sum "+node).decode().split()[0]:
                raise ValueError(f"{name} changed during backup")
            (out / (name + ".ubi-volume")).write_bytes(data)
        trees = work / "trees"
        trees.mkdir()
        rs = ["rsync", "-aHAXx", "--fake-super", "--numeric-ids", "--delete", "--timeout=90",
              "--exclude=.devnet-upload-*", "-e", shlex.join(ssh[:-1])]
        sources = {"extroot-upper":"/overlay/upper/", "internal-upper":"/rwm/upper/", "nas":"/mnt/nas/"}
        for name, source in sources.items():
            print("Copying", name, flush=True)
            dest = trees / name
            dest.mkdir()
            args = [ssh[-1]+":"+source, str(dest)+"/"]
            for _ in range(4):
                copied = sp.run(rs + args)
                if copied.returncode not in (0,24):
                    raise ValueError(f"Copy failed for {name}")
                check = sp.run(rs + ["--dry-run", "--checksum", "--itemize-changes"] + args, capture_output=True)
                if check.returncode == 0 and not check.stdout.strip():
                    break
            else:
                raise ValueError(f"{name} is changing. Retry after transfers settle.")
        if initial != layout():
            raise ValueError("Router restarted or storage changed during backup")
        tar = out / "router-files.tar.zst"
        flags = ["--format=pax", "--numeric-owner", "--acls", "--xattrs", "--xattrs-include=*", "--zstd"]
        run(["tar", *flags, "-cf", tar, *sources], cwd=trees)
        run(["tar", *flags, "-df", tar], cwd=trees)


def seal(out):
    lines = [sha(p)+"  "+str(p.relative_to(out)) for p in sorted(out.rglob("*")) if p.is_file()]
    (out / "SHA256SUMS").write_text("\n".join(lines)+"\n")
    run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-router", action="store_true", help="also capture the original wired reference router and NAS")
    parser.add_argument("--menu", action="store_true")
    parser.add_argument("--destination", type=Path, default=DEFAULT)
    parser.add_argument("--kit", type=Path, help="additional finished flash kit containing SHA256SUMS")
    args = parser.parse_args()
    if args.menu:
        print("1. Build, source and flash kit (works offline)\n2. Include the wired router, settings and NAS files")
        choice = input("Choose 1 or 2 [1]: ").strip() or "1"
        if choice not in ("1","2"):
            raise ValueError("Choose 1 or 2")
        args.with_router = choice == "2"
    os.umask(0o077)
    dest = args.destination.expanduser().resolve()
    if dest.is_relative_to(ROOT):
        raise ValueError("Choose a destination outside the source checkout")
    dest.mkdir(exist_ok=True, parents=True)
    kits = []
    pointer = Path.home() / ".local/state/devnet-wizard/current-kit"
    if args.kit:
        kits.append(args.kit.expanduser().resolve())
    elif pointer.is_file():
        kits.append(Path(pointer.read_text().strip()).resolve(strict=True))
    if not kits:
        raise ValueError("Select the installed wizard kit with --kit")
    if any(not (k / "SHA256SUMS").is_file() or dest.is_relative_to(k) for k in kits):
        raise ValueError("Invalid flash kit or backup destination")
    with (dest / ".backup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(prefix=".making-", dir=dest) as tmp:
            out = Path(tmp) / "snapshot"
            out.mkdir()
            print("Saving the source, compiled builds and flash kit…", flush=True)
            include_builds(out, kits, args.with_router)
            if args.with_router:
                print("Saving the wired reference router and NAS. This can take several minutes…", flush=True)
                r = out / "private-router"
                r.mkdir()
                capture_router(r)
            (out / "RESTORE.txt").write_text(
                "In a terminal in this backup folder, run: sha256sum --quiet -c SHA256SUMS\n"
                "To recover the exact working copy in a NEW folder, run:\n"
                "  mkdir restored-devnet && tar --zstd -xf working-tree.tar.zst -C restored-devnet\n"
                "For the committed source and its history, run: git clone source.bundle devnet-history\n"
                "To open the firmware and card wizard: /usr/bin/python3 flash-kit-1/laptop.py --kit flash-kit-1\n"
                "The dated receipts identify the compiled artifacts. Open flash-kit-1/START-HERE.md for a spare.\n"
                + ("private-router contains credentials and owner data. Its three trees use rsync fake-super metadata. "
                   "Extract with GNU tar --acls --xattrs --xattrs-include='*' --same-permissions on Linux and use "
                   "rsync -aHAX --numeric-ids --fake-super from that sender to a privileged offline recovery receiver. "
                   "See the original owner-recovery/RESTORE.md for the reference unit procedure.\n" if args.with_router else ""))
            seal(out)
            target = dest / (datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f") + ("_router-and-build" if args.with_router else "_build"))
            out.rename(target)
    print("Verified backup saved to", target, flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        print("Backup stopped:", error, file=sys.stderr)
        sys.exit(1)
    finally:
        if "--menu" in sys.argv and sys.stdin.isatty():
            input("Press Enter to close.")
