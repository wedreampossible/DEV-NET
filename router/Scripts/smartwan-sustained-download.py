#!/usr/bin/env python3
"""Bounded wired-client large download, using verified NAT paths and persistent HTTPS."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import ipaddress
import json
import os
import runpy
import socket
import subprocess
import sys
import threading
import time

SPEED = runpy.run_path(str(Path(__file__).with_name("smartwan-speed-test.py")))
HOST = SPEED["HOST"]
MIB = 1024 ** 2
SIZE = 192 * MIB
SEGMENT = 4 * MIB
STEP = MIB
BLOCK = 64 * 1024


def allocation(percent):
    # Both fixed runs use exactly half their sockets on each link. Match the
    # automatic ratio across two repeats; prefer matching each repeat exactly.
    choices = []
    for n in range(4, 17, 2):
        total = round(2 * n * percent / 100)
        if percent != 50 and total == n:
            total += 1 if percent > 50 else -1
        a, b = total // 2, total - total // 2
        if 0 < a <= b < n:
            error = abs(total * 50 / n - percent)
            choices.append((round(error, 6), b-a, n, a, b))
    close = [v for v in choices if v[0] <= 0.6]
    if close:
        _, _, n, a, b = min(close, key=lambda v: (v[1], v[2], v[0]))
    else:
        _, _, n, a, b = min(choices)
    return n, a, b


def prepare(stack, pool, ssh, ip, src, dev, need, addresses):
    def connect():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(15)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, dev.encode() + b"\0")
            s.bind((src, 0))
            s.connect((ip, 443))
            return s
        except BaseException:
            s.close()
            raise

    sockets = []
    selected = []
    remaining = dict(need)
    for _ in range(16):
        if not sum(remaining.values()):
            break
        batch = [pool.submit(connect) for _ in range(min(16, max(2, sum(remaining.values()))))]
        for future in batch:
            sock = future.result()
            stack.callback(sock.close)
            sockets.append(sock)
        ports = {sock.getsockname()[1]: sock for sock in sockets}
        labels = SPEED["classify"](ssh, ip, src, ports, addresses)
        for port, label in labels.items():
            sock = ports[port]
            if remaining[label]:
                selected.append((label, sock))
                remaining[label] -= 1
            else:
                sock.close()
            sockets.remove(sock)
    if sum(remaining.values()):
        raise RuntimeError(f"Could not verify requested path counts {need}")
    for s in sockets:
        s.close()

    def handshake(item):
        label, raw = item
        tls = SPEED["CTX"].wrap_socket(raw, server_hostname=HOST)
        conn = HTTPConnection(HOST, 443, timeout=15)
        conn.sock = tls
        conn.auto_open = False
        return label, conn

    streams = []
    for label, conn in pool.map(handshake, selected):
        stack.callback(conn.close)
        streams.append((label, conn))
    return streams


def measure(ssh, ip, src, dev, n, home, name):
    state = SPEED["check_state"](ssh)
    addresses = {k: line.split(" inet ")[1].split("/")[0] for k, line in zip(("home","usb"), state.splitlines(), strict=True)}
    need = {"home": home, "usb": n-home}
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=n) as pool:
        streams = prepare(stack, pool, ssh, ip, src, dev, need, addresses)
        gate = threading.Event()
        lock = threading.Lock()
        stop = threading.Event()
        # Each verified connection is assigned a first segment before release.
        # Thereafter the next free connection takes the next unassigned segment.
        unassigned = SIZE // SEGMENT - n
        received = 0
        by_path = Counter()
        trace = [(0.0, 0)]
        finish = 0.0
        def transfer(label, conn):
            nonlocal unassigned, received, finish
            gate.wait()
            try:
                while not stop.is_set():
                    conn.request("GET","/backend/garbage.php?ckSize=4",headers={"Accept-Encoding":"identity"})
                    with conn.getresponse() as response:
                        if response.status != 200:
                            raise RuntimeError(f"Unexpected HTTP {response.status}")
                        amount = 0
                        while data := response.read(BLOCK):
                            if stop.is_set():
                                return
                            amount += len(data)
                            if amount > SEGMENT:
                                raise RuntimeError("Response exceeded requested segment")
                            with lock:
                                before = received
                                received += len(data)
                                by_path[label] += len(data)
                                if received // STEP != before // STEP:
                                    elapsed = time.monotonic() - start
                                    trace.append((elapsed, received))
                                    if received == SIZE:
                                        finish = elapsed
                        if amount != SEGMENT:
                            raise RuntimeError("Incomplete segment")
                    with lock:
                        if not unassigned:
                            return
                        unassigned -= 1
            except BaseException:
                stop.set()
                raise
        jobs = [pool.submit(transfer, label, conn) for label,conn in streams]
        start = time.monotonic()
        gate.set()
        for job in jobs:
            job.result()
        if not finish or received != SIZE or any(by_path[k] < v*SEGMENT for k,v in need.items()):
            raise RuntimeError("Incomplete measured file or unverified uplink")
        return dict(arm=name, streams=need, seconds=finish, mbps=SIZE*8/finish/1e6,
                    pathBytes=by_path, progress=trace)


def main(outdir):
    remote = SPEED["remote"]
    transport = SPEED["TRANSPORT"]
    src = str(ipaddress.IPv4Address(transport["TRANSPORT"]["wired_source"]()))
    dev = transport["TRANSPORT"]["WIRED"]
    ip = socket.getaddrinfo(HOST,443,socket.AF_INET,socket.SOCK_STREAM)[0][4][0]
    if not ipaddress.ip_address(ip).is_global:
        raise RuntimeError("Unexpected server address")
    with TemporaryDirectory() as tmp, (outdir/"runs.jsonl").open("x",buffering=1) as out:
        ssh = transport["pinned_ssh"](Path(tmp))
        # Holding the existing benchmark lock keeps test traffic out of the
        # capacity estimator. EOF releases it even if the client exits.
        lockcmd = """set -eu
test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800
exec 8>/tmp/wilko-dashboard-speed/lock
flock -n 8
echo READY
read -r done || :
"""
        held = subprocess.Popen([*ssh,lockcmd],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            if held.stdout.readline().strip() != "READY":
                raise RuntimeError("The router benchmark lock is busy or unavailable")
            def check():
                if held.poll() is not None:
                    raise RuntimeError("Lost the router benchmark lock")
                # Same phone on Wi-Fi/tether loop check as the dashboard.
                linked = remote(ssh,"""set -eu
test "$(cat /sys/class/net/usb0/device/../product)" = 'OnePlus 15'
if [ -d /sys/class/net/phy0-ap0 ]; then
  stations=$(iw dev phy0-ap0 station dump | awk '$1=="Station"{print tolower($2)}')
  for mac in $(awk 'tolower($4)=="oneplus-15"{print tolower($2)}' /tmp/dhcp.leases); do
    if echo "$stations" | grep -Fxiq "$mac"; then echo LOOP; fi
  done
fi
""")
                if linked.strip():
                    raise RuntimeError("OnePlus is associated to router Wi-Fi")
                s=json.loads(remote(ssh,"ubus call wilko.uplinks status"))
                if not s["ok"] or s["settings"]["mode"]!="auto" or not all(s["connected"]) or min(s["effective"])<=0:
                    raise RuntimeError("Both uplinks must be eligible in Automatic")
                return s["effective"][0]
            percent = check()
            tested = percent
            if percent == 50:
                # The live profiles are identical. Replay the preceding comparison
                # for the requested small-file versus large-file contrast.
                last = json.loads(remote(ssh,"ubus call wilko.speed status")).get("comparison",{})
                prior = last.get("homePercent")
                if last.get("finished") and not last.get("note") and isinstance(prior,int) and 0<prior<100:
                    tested = prior
            n, a, b = allocation(tested)
            schedule=[("fixed-1",n//2),("auto-1",a),("usb",0),("auto-2",b),("fixed-2",n//2)]
            meta=dict(time=datetime.now().astimezone().isoformat(),target=HOST,ipv4=ip,
                      capturedHome=percent,testedHome=tested,streamCount=n,schedule=schedule,
                      usbCounters=SPEED["cell_bytes"](ssh),size=SIZE,segment=SEGMENT)
            out.write(json.dumps(meta)+"\n")
            print("Starting",percent,tested,n,schedule,flush=True)
            for arm,h in schedule:
                if check()!=percent:
                    raise RuntimeError("The router's automatic split changed")
                row=measure(ssh,ip,src,dev,n,h,arm)
                if check()!=percent:
                    raise RuntimeError("The router's automatic split changed during the transfer")
                out.write(json.dumps(row)+"\n")
                print(arm,row["streams"],round(row["seconds"],3),round(row["mbps"],2),flush=True)
            out.write(json.dumps({"usbCountersEnd":SPEED["cell_bytes"](ssh)})+"\n")
        finally:
            held.stdin.close()
            held.wait(timeout=15)

if __name__=="__main__":
    os.umask(0o077)
    main(Path(sys.argv[1]))
