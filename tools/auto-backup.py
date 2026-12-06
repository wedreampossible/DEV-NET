#!/usr/bin/env python3
"""Collect completed DEV-NET builds on the owner's Xubuntu laptop."""
import argparse
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BACKUP = runpy.run_path(str(ROOT / "tools/backup-devnet.py"))
DEST = BACKUP["DEFAULT"]
CONFIG = Path.home() / ".config/devnet-build-backup/config.json"
CACHE = Path.home() / ".local/state/devnet-build-artifacts"
REMOTE = "refs/devnet-backup/upstream"
NAME = re.compile(r"\d{8}T\d{6}Z-(router|mobile)-[a-f0-9]{10}\.md")
TABLET_HOME = "/data/data/com.termux/files/home"


def git(*args):
    return sp.check_output(["git", *args], cwd=ROOT, text=True).strip()


def names(tip):
    return {Path(p).name for p in git("ls-tree", "-r", "--name-only", tip, "reports/builds").splitlines()
            if NAME.fullmatch(Path(p).name) and str(Path(p).parent) == "reports/builds"}


@dataclass
class Build:
    name: str
    target: str
    source: str
    filename: str
    digest: str
    size: int
    receipt: str


def read_build(tip, name):
    target = NAME.fullmatch(name)[1]
    text = git("show", f"{tip}:reports/builds/{name}") + "\n"
    if not text.startswith(f"# {target.title()} build passed\n"):
        return None
    def field(pattern):
        match = re.search(pattern, text, re.M)
        if not match:
            raise ValueError(f"Invalid build receipt: {name}")
        return match[1]
    if field(r"^Build exit code: (\d+)$") != "0":
        raise ValueError(f"Conflicting build result: {name}")
    file_pattern = r"devnet-mobile-[\w.+-]+\.apk" if target == "mobile" else r"devnet-router-arm64\.tar\.gz"
    return Build(name, target, field(r"/DEV-NET/commit/([0-9a-f]{40})\)$"),
                 field(r"^Artifact: `(" + file_pattern + r")`$"), field(r"^SHA-256: `([0-9a-f]{64})`$"),
                 int(field(r"^Bytes: ([1-9]\d*)$")), text)


def matches(path, build):
    return path.is_file() and path.stat().st_size == build.size and BACKUP["sha"](path) == build.digest


def tablet_copy(build, serial, dest):
    adb = shutil.which("adb") or str(Path.home() / ".local/bin/adb")
    listing = sp.check_output([adb, "devices"], text=True, timeout=10)
    for row in listing.splitlines():
        fields = row.split()
        if len(fields) != 2 or fields[1] != "device":
            continue
        cmd = [adb, "-s", fields[0]]
        ident = sp.run(cmd + ["shell", "getprop", "ro.serialno"], capture_output=True, text=True, timeout=8)
        if ident.returncode or ident.stdout.strip() != serial:
            continue
        cached = f"{TABLET_HOME}/.local/state/devnet-build-artifacts/{build.digest}"
        legacy = f"{TABLET_HOME}/WILKO-DevNet/projects/devnet-mobile/build/{build.filename}"
        remote = f'if [ -f {cached} ]; then cat {cached}; else cat {legacy}; fi'
        with dest.open("wb") as f:
            sp.run(cmd + ["exec-out", "su -c " + shlex.quote(remote)], stdout=f, stderr=sp.DEVNULL, timeout=120)
        if matches(dest, build):
            print("Read the signed APK from the enrolled Samsung.", flush=True)
            return True
    return False


def artifact(out, build, config, kit, *, network):
    dest = out / build.filename
    component = ROOT / ("projects/devnet-mobile/build" if build.target == "mobile" else "router/build")
    candidates = [CACHE / build.digest, component / build.filename, Path.home() / "Downloads" / build.filename]
    if build.target == "mobile":
        candidates.extend([Path.home() / "Downloads/DEV-NET-latest.apk", kit / build.filename])
    # Prefer the actual tablet for its build before borrowing a copy from an older snapshot.
    for p in candidates:
        if matches(p, build):
            shutil.copyfile(p, dest)
            return
    if network and build.target == "mobile" and config.get("tablet"):
        try:
            if tablet_copy(build, config["tablet"], dest):
                return
        except (OSError, sp.SubprocessError) as exc:
            print("Tablet copy unavailable:", exc, file=sys.stderr)
    older = [*DEST.glob("*/" + build.filename), *(DEST / "Automatic").glob("*/" + build.filename)]
    if build.target == "mobile":
        older.extend((BACKUP["OPS"] / "Backups").glob("DEV-NET-*/owner-recovery/*.apk"))
    for p in older:
        if matches(p, build):
            shutil.copyfile(p, dest)
            return
    if network and build.target == "mobile":
        pinned = runpy.run_path(str(ROOT / "router/Scripts/smb-deploy-wired.py"))["pinned_ssh"]
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, dest.open("wb") as f:
            sp.run(pinned(Path(tmp)) + ["cat /mnt/nas/DEV-NET-Apps/DEV-NET-latest.apk"],
                   stdout=f, stderr=sp.DEVNULL, check=True, timeout=90)
        if matches(dest, build):
            return
    raise FileNotFoundError(f"Waiting for exact {build.filename} ({build.digest[:12]})")


def snapshot(build, companion_names, catalogue, config):
    auto = DEST / "Automatic"
    auto.mkdir(exist_ok=True)
    final = auto / Path(build.name).stem
    if final.is_dir():
        return
    kit = Path((Path.home() / ".local/state/devnet-wizard/current-kit").read_text().strip()).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix=".making-", dir=auto) as tmp:
        out = Path(tmp) / "snapshot"
        out.mkdir()
        artifact(out, build, config, kit, network=True)
        if not matches(out / build.filename, build):
            raise ValueError("Trigger artifact checksum mismatch")
        (out / build.name).write_text(build.receipt)
        # A delayed tablet upload must not hold up a completed router backup.
        for name in companion_names:
            companion = read_build(catalogue[name], name)
            if companion is None:
                continue
            try:
                artifact(out, companion, config, kit, network=False)
            except FileNotFoundError:
                continue
            if not matches(out / companion.filename, companion):
                raise ValueError("Companion artifact checksum mismatch")
            (out / companion.name).write_text(companion.receipt)
            break
        else:
            companion = None
        BACKUP["include_source"](out)
        sp.run(["git", "archive", "--format=tar.gz", "-o", out / "build-source.tar.gz", build.source], cwd=ROOT, check=True)
        BACKUP["include_kits"](out, [kit])
        (out / "RESTORE.txt").write_text(
            f"Triggered by {build.name}.\nVerified {build.filename} from source {build.source}.\n"
            + (f"Companion artifact: {companion.filename} from {companion.name}.\n" if companion else "")
            + "Run sha256sum --quiet -c SHA256SUMS in this directory. Extract build-source.tar.gz for the triggering "
              "build's exact source. Extract working-tree.tar.zst separately for the laptop edits at collection time. "
              "Clone source.bundle for Git history. Open flash-kit-1/START-HERE.md to commission a spare.\n")
        BACKUP["seal"](out)
        out.rename(final)
    print("Verified automatic backup:", final, flush=True)


def scan():
    config = json.loads(CONFIG.read_text())
    # Fetch into a private ref. The user's branch, index and working files remain theirs to edit.
    try:
        result = sp.run(["git", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin",
                         "+refs/heads/main:" + REMOTE], cwd=ROOT, timeout=45)
        errors = bool(result.returncode)
    except sp.TimeoutExpired:
        print("Remote fetch timed out; collecting locally available receipts.", file=sys.stderr)
        errors = True
    dest_git = Path(git("rev-parse", "--absolute-git-dir"))
    DEST.mkdir(parents=True, exist_ok=True)
    with (dest_git / "devnet-build.lock").open("a") as build_lock, (DEST / ".backup.lock").open("a") as backup_lock:
        fcntl.flock(build_lock, fcntl.LOCK_SH)
        try:
            fcntl.flock(backup_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another backup is active. The timer will retry.")
            return
        catalogue = {}
        if sp.run(["git", "show-ref", "--verify", "--quiet", REMOTE], cwd=ROOT).returncode == 0:
            remote_tip = git("rev-parse", REMOTE)
            catalogue.update(dict.fromkeys(names(remote_tip), remote_tip))
        local_tip = git("rev-parse", "HEAD")
        catalogue.update(dict.fromkeys(names(local_tip), local_tip))
        # Ignore pre-install history, except the selected baseline. Successful receipts are immutable events.
        for name in sorted(catalogue.keys() - set(config["baseline"])):
            if (DEST / "Automatic" / Path(name).stem).is_dir():
                continue
            try:
                build = read_build(catalogue[name], name)
                if build:
                    other = sorted((n for n in catalogue if NAME.fullmatch(n)[1] != build.target), reverse=True)
                    snapshot(build, other, catalogue, config)
            except (ValueError, OSError, sp.SubprocessError) as exc:
                errors = True
                print(f"Pending {name}: {exc}", file=sys.stderr, flush=True)
    if errors:
        raise RuntimeError("Collection incomplete. The laptop timer will retry.")


def install(serial):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    if CONFIG.is_file():
        config = json.loads(CONFIG.read_text())
    else:
        baseline = names("HEAD")
        # Seed the Android side with the most recent real signed build.
        mobile = sorted((n for n in baseline if NAME.fullmatch(n)[1] == "mobile"), reverse=True)
        seed = next((n for n in mobile if read_build("HEAD", n)), None)
        config = {"baseline": sorted(baseline - {seed})}
    if serial:
        config["tablet"] = serial
    temp = CONFIG.with_suffix(".tmp")
    temp.write_text(json.dumps(config, indent=2) + "\n")
    temp.replace(CONFIG)
    units = Path.home() / ".config/systemd/user"
    units.mkdir(parents=True, exist_ok=True)
    script = str(Path(__file__).resolve()).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    (units / "devnet-build-backup.service").write_text(
        "[Unit]\nDescription=Verify and back up successful DEV-NET builds\n[Service]\nType=oneshot\nUMask=0077\n"
        "Environment=GIT_TERMINAL_PROMPT=0\n" + f'ExecStart=/usr/bin/python3 "{script}" scan\n')
    (units / "devnet-build-backup.timer").write_text(
        "[Unit]\nDescription=Collect DEV-NET builds completed while the laptop was away\n"
        "[Timer]\nOnStartupSec=30s\nOnUnitInactiveSec=2min\nAccuracySec=3s\n"
        "[Install]\nWantedBy=timers.target\n")
    for args in (["daemon-reload"], ["enable", "--now", "devnet-build-backup.timer"],
                 ["start", "devnet-build-backup.service"]):
        sp.run(["systemctl", "--user", *args], check=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "scan"])
    parser.add_argument("--tablet-serial")
    args = parser.parse_args()
    if args.action == "install":
        install(args.tablet_serial)
    else:
        scan()
