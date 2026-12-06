#!/usr/bin/env python3
"""Run one read-only GL-AXT1800 check from wilko-pc and keep a private transcript."""
import ipaddress
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timezone


SCRIPTS = Path(__file__).resolve().parent
RELEASE = SCRIPTS / "ROUND-009"
MANIFEST = "2ff35efe0cc5f52f5c29a62e3bc13e145fc435d3365bddbd98992839d40183ad"
ROUTER = "192.168.1.1"
WIRED = "enx6c1ff7704846"


def router_script():
    subprocess.run(["sha256sum", "--check", "--strict", "--quiet", "-"], cwd=RELEASE,
                   input=f"{MANIFEST}  SHA256SUMS\n", text=True, check=True)
    subprocess.run(["sha256sum", "--check", "--strict", "--quiet", "SHA256SUMS"],
                   cwd=RELEASE, check=True)
    return "\n".join([
        "set -eu", "umask 077", "export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C",
        (RELEASE / "guards.sh").read_text(),
        "mount_parser=" + shlex.quote((RELEASE / "mounts.awk").read_text()),
        "link_verifier=" + shlex.quote((RELEASE / "extroot-links.uc").read_text()),
        "run_preflight() {", (SCRIPTS / "extroot-preflight-device.sh").read_text(),
        "}", "run_preflight", "",
    ])


def wired_source():
    output = subprocess.run(["ip", "-j", "-4", "route", "get", ROUTER],
                            capture_output=True, text=True)
    if output.returncode:
        raise ValueError("wired route lookup failed: " + output.stderr.strip())
    routes = json.loads(output.stdout)
    if len(routes) != 1:
        raise ValueError("expected one IPv4 route to the router")
    route = routes[0]
    if route.get("dev") != WIRED or route.get("dst") != ROUTER or route.get("gateway"):
        raise ValueError("router route does not use the direct Ethernet link")
    source = ipaddress.IPv4Address(route["prefsrc"])
    if source not in ipaddress.IPv4Network("192.168.1.0/24") or str(source) == ROUTER:
        raise ValueError("unexpected Ethernet source address")
    return str(source)


def collect(log):
    if socket.gethostname() != "wilko-pc":
        raise ValueError("expected wilko-pc")
    payload = router_script()
    source = wired_source()
    print(f"Wired route {source} via {WIRED} to {ROUTER}", file=log, flush=True)
    ssh_dir = Path.home() / ".ssh"
    known = ssh_dir / "known_hosts"
    subprocess.run(["ssh-keygen", "-F", ROUTER, "-f", str(known)],
                   stdout=subprocess.DEVNULL, check=True)
    args = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source,
            "-i", str(ssh_dir / "wilko-openwrt")]
    for option in ("BatchMode=yes", "IdentitiesOnly=yes", "PreferredAuthentications=publickey",
                   "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "ClearAllForwardings=yes",
                   "ForwardAgent=no", "ConnectTimeout=6", "GlobalKnownHostsFile=/dev/null",
                   f"UserKnownHostsFile={known}"):
        args.extend(["-o", option])
    result = subprocess.run([*args, "root@" + ROUTER, "sh -s"], input=payload, text=True,
                            stdout=log, stderr=subprocess.STDOUT)
    print(f"SSH exit {result.returncode}", file=log)
    log.flush()
    if result.returncode == 0 and "Remote exit 0" not in Path(log.name).read_text().splitlines():
        print("Missing remote completion record.", file=log)
        return 1
    return result.returncode


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("Run this collector without arguments.")
    os.umask(0o077)
    reports = SCRIPTS.parent / "Reports"
    with tempfile.NamedTemporaryFile(mode="w", prefix="extroot-preflight-", suffix=".log",
                                     dir=reports, delete=False) as log:
        print(f"Private transcript: {log.name}", flush=True)
        print(datetime.now(timezone.utc).isoformat(), file=log, flush=True)
        try:
            status = collect(log)
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
            print(f"Stopped before SSH: {exc}", file=log)
            print(f"Stopped before SSH: {exc}", file=sys.stderr)
            status = 1
        print(datetime.now(timezone.utc).isoformat(), file=log)
    print("Read-only preflight passed." if status == 0 else "Preflight incomplete. See transcript.")
    sys.exit(status)
