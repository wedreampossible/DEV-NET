#!/usr/bin/env python3
"""Run WILKO's p3 NAS phase from the wired CLI and retain a private local transcript."""
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timezone


scripts = Path(__file__).resolve().parent
transport = runpy.run_path(str(scripts / "ROUND-011" / "inspect-p2.py"))


def run(log):
    if socket.gethostname() != "wilko-pc":
        raise ValueError("Expected wilko-pc")
    source = transport["wired_source"]()
    ssh_dir = Path.home() / ".ssh"
    saved_key = transport["pinned_key"](ssh_dir / "known_hosts")
    print(f"Wired source {source} via {transport['WIRED']}, host {transport['HOST_PIN']}",
          file=log, flush=True)
    with tempfile.NamedTemporaryFile(mode="w") as pin:
        pin.write(saved_key)
        pin.flush()
        args = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(ssh_dir / "wilko-openwrt")]
        for option in (f"UserKnownHostsFile={pin.name}", "GlobalKnownHostsFile=/dev/null",
                       "HostKeyAlgorithms=ssh-ed25519", "StrictHostKeyChecking=yes", "UpdateHostKeys=no",
                       "BatchMode=yes", "IdentitiesOnly=yes", "IdentityAgent=none",
                       "PreferredAuthentications=publickey", "ClearAllForwardings=yes", "ForwardAgent=no",
                       "ConnectTimeout=6", "ServerAliveInterval=15", "ServerAliveCountMax=4"):
            args += ["-o", option]
        # Parse the complete function before starting the first router operation.
        body = (scripts / "extroot-common.sh").read_text() + "\n" + (scripts / "nas-p3-device.sh").read_text()
        result = subprocess.run([*args, "root@" + transport["ROUTER"], "sh -s"],
                                input="phase() {\n" + body + "\n}\nphase\n", text=True,
                                stdout=log, stderr=subprocess.STDOUT)
    print(f"SSH exit {result.returncode}", file=log, flush=True)
    if result.returncode == 0 and "PASS NAS-P3" not in Path(log.name).read_text().splitlines():
        raise RuntimeError("Missing final router readback")
    return result.returncode


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("Run without arguments.")
    os.umask(0o077)
    with tempfile.NamedTemporaryFile(mode="w", prefix="session-", suffix=".log", delete=False,
                                     dir=scripts.parent / "Reports" / "NAS-P3") as log:
        print(f"Private transcript: {log.name}", flush=True)
        print(datetime.now(timezone.utc).isoformat(), file=log, flush=True)
        try:
            status = run(log)
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
            print(f"HOLD {err}", file=log)
            status = 1
        print(datetime.now(timezone.utc).isoformat(), file=log)
    print(f"Collector exit {status}")
    sys.exit(status)
