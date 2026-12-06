#!/usr/bin/env python3
"""Bounded, four-stream LibreSpeed comparison over the router's existing IPv4 policy."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import runpy
import socket
import ssl
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
TRANSPORT = runpy.run_path(str(HERE / "smb-deploy-wired.py"))
HOST = "la.speedtest.clouvider.net"
MIB = 1024 ** 2
BLOCK = 64 * 1024
DOWN = 40 * MIB
UP = 12 * MIB
SPLITS = {"home": (4, 0), "usb": (0, 4), "50/50": (2, 2)}
MARKS = {0x10000000: "home", 0x20000000: "usb"}
CTX = ssl.create_default_context()
PAYLOAD = os.urandom(BLOCK)
UPLOAD_BLOCK = os.urandom(MIB)


def remote(ssh, cmd):
    reply = TRANSPORT["run_step"](ssh, cmd)
    reply.check_returncode()
    return reply.stdout.decode()


def check_state(ssh):
    return remote(ssh, """
set -eu
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
[ -f /usr/libexec/wilko-smartwan/confirmed ]
grep -q '^BEGIN balanced ' /var/run/wilko-balance/current
/etc/init.d/wilko-balance running
ip -4 -o addr show dev phy0-sta0 scope global
ip -4 -o addr show dev usb0 scope global
""")


def cell_bytes(ssh):
    data = remote(ssh, "cat /sys/class/net/usb0/statistics/rx_bytes /sys/class/net/usb0/statistics/tx_bytes")
    return [int(x) for x in data.split()]


def classify(ssh, ip, src, ports, addresses):
    wanted = set(ports)
    # /proc reports both NAT tuples. Emit only established connections for this
    # wired client and server. Filter to our ephemeral ports before recording.
    body = """awk '$3=="tcp" && $6=="ESTABLISHED" && $7=="src=SRC" && $8=="dst=DEST" && $10=="dport=443" {
        split($9,p,"="); for(i=11;i<=NF;i++){if($i~/^dst=/)nat=substr($i,5);if($i~/^mark=/)mark=substr($i,6)}
        print p[2],mark,nat
    }' /proc/net/nf_conntrack""".replace("SRC",src).replace("DEST",ip)
    result = {}
    for line in remote(ssh,body).splitlines():
        port, mark, nat = line.split()
        port = int(port)
        if port in wanted:
            label = MARKS.get(int(mark) & 0x30000000)
            if label is None or addresses[label] != nat:
                raise RuntimeError("Unexpected mark or translated source for a test connection")
            result[port] = label
    return result


def measure(ssh, host_ip, src, dev, mode, direction, round_no, *, natural=False):
    state = check_state(ssh)
    addresses = {label: line.split(" inet ")[1].split("/")[0] for label,line in zip(("home","usb"),state.splitlines(),strict=True)}
    need = None if natural else dict(zip(("home","usb"), SPLITS[mode]))
    with ExitStack() as opened, ThreadPoolExecutor(max_workers=12) as pool:
        def connect(_):
            sock = socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            try:
                sock.settimeout(18)
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,dev.encode()+b"\0")
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,512*1024)
                sock.bind((src,0))
                sock.connect((host_ip,443))
                return sock
            except BaseException:
                sock.close()
                raise
        sockets = {}
        selected = []
        for _ in range(3):
            for sock in pool.map(connect, range(4 if natural else 8)):
                opened.callback(sock.close)
                sockets[sock.getsockname()[1]] = sock
            path = classify(ssh,host_ip,src,sockets,addresses)
            if natural:
                # Keep every connection issued by this batch, including a split
                # different from the configured long-run percentage.
                for attempt in range(3):
                    if len(path)==4:
                        break
                    time.sleep(0.2)
                    path=classify(ssh,host_ip,src,sockets,addresses)
                if len(path)!=4:
                    raise RuntimeError("Could not identify all four wired test connections")
                selected=list(path.items())
                need=dict(Counter(path.values()))
                break
            if all(list(path.values()).count(k)>=v for k,v in need.items()):
                for label,count in need.items():
                    selected.extend((port,label) for port in [p for p in sockets if path.get(p)==label][:count])
                break
        if len(selected)!=4:
            raise RuntimeError("Could not verify four test connections with the requested split")
        chosen = {p for p,_ in selected}
        for p,sock in sockets.items():
            if p not in chosen:
                sock.close()
        def prepare(item):
            port,label = item
            tls = CTX.wrap_socket(sockets[port],server_hostname=HOST)
            conn = HTTPConnection(HOST,443,timeout=18)
            conn.sock = tls
            conn.auto_open = False
            try:
                # Warm each TCP connection in the same direction as the measurement.
                if direction=="down":
                    conn.request("GET","/backend/garbage.php?ckSize=1",headers={"Accept-Encoding":"identity"})
                else:
                    conn.request("POST","/backend/empty.php",body=PAYLOAD*4,headers={"Content-Type":"application/octet-stream"})
                reply=conn.getresponse()
                warm=reply.read()
                if reply.status!=200 or conn.sock is None or (direction=="down" and len(warm)!=MIB):
                    raise RuntimeError(f"Warmup failed: HTTP {reply.status}, {len(warm)} bytes")
            except BaseException:
                conn.close()
                raise
            return port,label,conn
        streams=list(pool.map(prepare,selected))
        for _,_,conn in streams:
            opened.callback(conn.close)
        remaining = DOWN if direction=="down" else UP
        gate = threading.Barrier(5)
        lock = threading.Lock()
        start = [0.0]
        end = [0.0]
        def worker(stream):
            nonlocal remaining
            _,label,conn=stream
            used=0
            gate.wait(10)
            if direction=="down":
                conn.request("GET","/backend/garbage.php?ckSize=48",headers={"Accept-Encoding":"identity"})
                reply=conn.getresponse()
                if reply.status!=200:
                    raise RuntimeError(f"Download failed: HTTP {reply.status}")
                while remaining:
                    chunk=reply.read(BLOCK)
                    if not chunk:
                        raise RuntimeError("Measurement response ended early")
                    with lock:
                        take=min(remaining,len(chunk))
                        remaining-=take
                        used+=take
                        if take and not remaining:
                            end[0]=time.monotonic()
                reply.close()
            else:
                # The server limits the size of an individual upload. Issue
                # equal-sized, length-delimited requests on the same verified
                # sockets; faster streams can pick up more of the shared work.
                while True:
                    with lock:
                        take=min(remaining,MIB)
                        remaining-=take
                    if not take:
                        break
                    conn.request("POST","/backend/empty.php",body=UPLOAD_BLOCK[:take],
                                 headers={"Content-Type":"application/octet-stream"})
                    response=conn.getresponse()
                    response.read()
                    if response.status!=200:
                        raise RuntimeError(f"Upload failed: HTTP {response.status}")
                    used+=take
                with lock:
                    end[0]=max(end[0],time.monotonic())
            return label,used
        jobs=[pool.submit(worker,s) for s in streams]
        start[0]=time.monotonic()
        gate.wait(10)
        counts=Counter()
        for job in jobs:
            label,used=job.result()
            counts[label]+=used
        duration=end[0]-start[0]
        total=sum(counts.values())
        if remaining or total!=(DOWN if direction=="down" else UP) or any(counts[k]<=0 for k,v in need.items() if v):
            raise RuntimeError("Incomplete measured transfer")
        return {"time":datetime.now().astimezone().isoformat(timespec="seconds"),"round":round_no,"mode":mode,
                "direction":direction,"connections":need,"bytes_by_path":dict(counts),"seconds":duration,
                "Mbps":round(total*8/duration/1e6,3),"ipv4":host_ip}


def main():
    dest=Path(sys.argv[1])
    with dest.open("x",buffering=1) as file, TemporaryDirectory() as tmp:
        ssh=TRANSPORT["pinned_ssh"](Path(tmp))
        src=TRANSPORT["TRANSPORT"]["wired_source"]()
        dev=TRANSPORT["TRANSPORT"]["WIRED"]
        ip=socket.getaddrinfo(HOST,443,socket.AF_INET,socket.SOCK_STREAM)[0][4][0]
        def record(value):
            text=json.dumps(value)
            print(text,file=file,flush=True)
            print(text,flush=True)
        record({"host":HOST,"ip":ip,"state_start":check_state(ssh),"usb_counters_start":cell_bytes(ssh),"wired":dev})
        completed = set()
        if len(sys.argv)==3:
            # Resume verified download samples only. Upload methods can differ.
            for line in Path(sys.argv[2]).read_text().splitlines():
                prior=json.loads(line)
                if prior.get("direction")=="down":
                    if prior["ipv4"]!=ip or sum(prior["bytes_by_path"].values())!=DOWN:
                        raise ValueError("Prior download used a different test target or size")
                    completed.add((prior["round"],prior["mode"],"down"))
                    record(prior)
        try:
            for index,order in enumerate([("home","usb","50/50"),("usb","50/50","home"),("50/50","home","usb")],1):
                for mode in order:
                    for direction in ("down","up"):
                        if (index,mode,direction) in completed:
                            continue
                        record(measure(ssh,ip,src,dev,mode,direction,index))
                        time.sleep(1)
        finally:
            record({"state_end":check_state(ssh),"usb_counters_end":cell_bytes(ssh)})

if __name__=="__main__":
    main()
