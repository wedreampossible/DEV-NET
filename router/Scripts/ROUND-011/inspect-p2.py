#!/usr/bin/env python3
"""Run the single ROUND-011 inspection from wilko-pc and retain a private transcript."""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
RELEASE = HERE.parent / "ROUND-009"
REPORTS = HERE.parents[1] / "Reports"
ROUTER = "192.168.1.1"
WIRED = "enx6c1ff7704846"
HOST_PIN = "SHA256:EDUE2zu/MB+8zu9AHvkGna7gtracMbi9ldolz+1rsS8"
GUARDS = ("g_die", "g_boot", "g_private", "g_recovery_node", "g_board", "g_node",
          "g_signature", "g_card", "g_effective", "g_packages")


def verified(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Source digest mismatch for {path.name}")
    return data.decode("ascii")


def payload():
    guards = verified(RELEASE / "guards.sh", "d3818cd2c0fbc8c40f9a3fa9b80da5ea850cef2ed51da1b64ab553a05bf39945")
    # Split the pinned source only at top-level function declarations. Include
    # observations only; the old transaction and mount functions stay on disk.
    sections = re.split(r"(?=^g_[a-z_]+\(\) \{)", guards, flags=re.M)[1:]
    by_name = {section.split("(", 1)[0]: section for section in sections}
    parser = verified(RELEASE / "mounts.awk", "f1f1aa205c5131a6654aee024182af079db2b469bc1628b920b3539d9b345ba2")
    links = verified(RELEASE / "extroot-links.uc", "e67984670a18290dbf1963389edf4b549c485690ca7f74b2d91cf683a0a373df")
    body = verified(HERE / "inspect-device.sh", "ff60bdfc4ca934a56f6b50fc02697df120a2b5f9df51b2abf93b75f049d0f925")
    return "".join(by_name[name] for name in GUARDS) + "\n".join((
        "mount_parser=" + shlex.quote(parser), "link_verifier=" + shlex.quote(links), body))


def wired_source():
    output = subprocess.check_output(["ip", "-j", "-4", "route", "get", ROUTER], text=True)
    routes = json.loads(output)
    if len(routes) != 1:
        raise ValueError("Expected a single IPv4 route")
    route = routes[0]
    if route.get("dev") != WIRED or route.get("dst") != ROUTER or route.get("gateway"):
        raise ValueError("Direct wired route required")
    source = ipaddress.IPv4Address(route["prefsrc"])
    if source not in ipaddress.IPv4Network("192.168.1.0/24").hosts() or str(source) == ROUTER:
        raise ValueError("Unexpected wired source")
    return str(source)


def pinned_key(trust):
    found = subprocess.check_output(["ssh-keygen", "-F", ROUTER, "-f", str(trust)], text=True)
    for line in found.splitlines():
        if line.startswith("@revoked "):
            raise ValueError("Revoked key in the saved host entry")
    for line in found.splitlines():
        fields = line.split()
        if len(fields) < 3 or fields[1] != "ssh-ed25519":
            continue
        key = base64.b64decode(fields[2], validate=True)
        fingerprint = base64.b64encode(hashlib.sha256(key).digest()).decode().rstrip("=")
        if "SHA256:" + fingerprint == HOST_PIN:
            return f"{ROUTER} ssh-ed25519 {fields[2]}\n"
    raise ValueError("Saved ED25519 host key does not match the recorded fingerprint")


def collect(log):
    if socket.gethostname() != "wilko-pc":
        raise ValueError("Expected wilko-pc")
    script = payload()
    source = wired_source()
    print(f"Wired route {source} via {WIRED} to {ROUTER}", file=log, flush=True)
    ssh_dir = Path.home() / ".ssh"
    with tempfile.NamedTemporaryFile(mode="w") as pin:
        pin.write(pinned_key(ssh_dir / "known_hosts"))
        pin.flush()
        print(f"Saved host fingerprint {HOST_PIN}", file=log, flush=True)
        args = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(ssh_dir / "wilko-openwrt")]
        for opt in (f"UserKnownHostsFile={pin.name}", "GlobalKnownHostsFile=/dev/null", "HostKeyAlgorithms=ssh-ed25519",
                    "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "BatchMode=yes", "IdentitiesOnly=yes",
                    "IdentityAgent=none", "PreferredAuthentications=publickey", "ClearAllForwardings=yes",
                    "ForwardAgent=no", "ConnectTimeout=6"):
            args.extend(["-o", opt])
        status = subprocess.run([*args, "root@" + ROUTER, "sh -s"], input=script, text=True,
                                stdout=log, stderr=subprocess.STDOUT).returncode
    log.flush()
    tail = Path(log.name).read_bytes().splitlines()[-2:]
    print(f"SSH exit {status}", file=log)
    if status == 0 and tail != [b"PASS ROUND-011 p2 inspection", b"Remote exit 0"]:
        print("HOLD missing remote completion", file=log)
        return 1
    return status if status >= 0 else 128 - status


def main():
    if len(sys.argv) != 1:
        sys.exit("The ROUND-011 inspector accepts no arguments.")
    os.umask(0o077)
    with tempfile.NamedTemporaryFile(mode="w", dir=REPORTS, prefix="round-011-p2-", suffix=".log", delete=False) as log:
        print(f"Private transcript: {log.name}", flush=True)
        print(datetime.now(timezone.utc).isoformat(), file=log, flush=True)
        try:
            status = collect(log)
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
            print(f"HOLD {exc}", file=log)
            status = 1
        print(f"Collector exit {status}", datetime.now(timezone.utc).isoformat(), sep="\n", file=log)
    print(f"Collector exit {status}")
    return status


if __name__ == "__main__":
    sys.exit(main())
