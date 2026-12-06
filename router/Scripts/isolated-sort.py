#!/usr/bin/env python3
"""Run the cgroup-limited BusyBox sort benchmark on the pinned wired router."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import runpy
import socket
import subprocess
import tempfile
import threading
import time

SCRIPTS = Path(__file__).resolve().parent
storage = runpy.run_path(str(SCRIPTS / "app-storage-zram.py"))
transport = storage["TRANSPORT"]
iface = transport["WIRED"]


def probe(stop, path):
    """Record every probe initiated during this pair, allowing an in-flight reply."""
    with path.open("x") as out:
        while not stop.is_set():
            start = time.monotonic()
            p = subprocess.run(["ping", "-4", "-n", "-I", iface, "-c", "1", "-W", "1", "1.1.1.1"],
                               capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
            match = re.search(r"time[=<]([\d.]+) ms", p.stdout)
            valid = re.search(r"1 packets transmitted, ([01]) received", p.stdout)
            row = {"time": time.time(), "rtt_ms": float(match[1]) if match else None,
                   "valid": bool(valid) and int(valid[1]) == int(match is not None)}
            if not row["valid"]:
                row["error"] = p.stdout + p.stderr
            print(json.dumps(row), file=out, flush=True)
            stop.wait(max(0, 0.2 - (time.monotonic() - start)))


def main():
    os.umask(0o077)
    if socket.gethostname() != "wilko-pc":
        raise SystemExit("Requires wired wilko-pc")
    source = transport["wired_source"]()
    storage["forward_route"](source)
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=SCRIPTS.parent / "Reports/ZRAM-ISOLATED"))
    print(folder, flush=True)
    with tempfile.NamedTemporaryFile("w") as key, tempfile.TemporaryFile("w+") as payload:
        ssh_dir = Path.home() / ".ssh"
        key.write(transport["pinned_key"](ssh_dir / "known_hosts"))
        key.flush()
        ssh = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(ssh_dir / "wilko-openwrt")]
        for opt in (f"UserKnownHostsFile={key.name}", "GlobalKnownHostsFile=/dev/null",
                    "HostKeyAlgorithms=ssh-ed25519", "StrictHostKeyChecking=yes", "UpdateHostKeys=no",
                    "IdentityAgent=none", "BatchMode=yes", "IdentitiesOnly=yes", "ForwardAgent=no",
                    "ClearAllForwardings=yes", "PreferredAuthentications=publickey", "ConnectTimeout=6",
                    "ServerAliveInterval=10", "ServerAliveCountMax=4"):
            ssh += ["-o", opt]
        src = "\n".join((SCRIPTS / name).read_text() for name in ("extroot-common.sh", "isolated-sort-device.sh"))
        payload.write("phase() {\n" + src + "\n}\nphase\n")
        payload.seek(0)
        active = None
        workers = []
        final = False
        with (folder / "router.log").open("x") as log:
            print(datetime.now(timezone.utc).isoformat(), iface, source, transport["ROUTER"], file=log)
            with subprocess.Popen([*ssh, "root@" + transport["ROUTER"], "sh -s"], stdin=payload,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as conn:
                try:
                    for line in conn.stdout:
                        print(line, end="", file=log, flush=True)
                        fields = line.split()
                        if fields[:1] == ["BEGIN"]:
                            stop = threading.Event()
                            thread = threading.Thread(target=probe, args=(stop, folder / ("ping-" + "-".join(fields[1:]) + ".jsonl")))
                            active = stop
                            workers.append(thread)
                            thread.start()
                        elif fields[:1] == ["DONE"] and active:
                            active.set()
                            active = None
                        if fields[:1] in (["DONE"], ["METRICS"], ["STOP"], ["FINAL_EXIT"]):
                            print(line, end="", flush=True)
                        if line.strip() == "FINAL_EXIT 0":
                            final = True
                finally:
                    if active:
                        active.set()
                    for thread in workers:
                        thread.join()
                status = conn.wait()
                print(f"SSH exit {status}", file=log)
    if status or not final:
        raise SystemExit("Run incomplete, see " + str(folder / "router.log"))


if __name__ == "__main__":
    main()
