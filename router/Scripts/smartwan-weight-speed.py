#!/usr/bin/env python3
"""Paired four-stream benchmark with a scoped, expiring USB 70% router rule."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import ipaddress
import json
import os
import runpy
import secrets
import socket
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
SPEED = runpy.run_path(str(HERE / "smartwan-speed-test.py"))
TEST_IP = "77.247.126.223"


def host_state(ssh):
    SPEED["check_state"](ssh)
    text = SPEED["remote"](ssh, """
set -eu
nft -n list table ip smartwan05 | sha256sum
sha256sum /etc/config/firewall /etc/config/network /usr/libexec/wilko-smartwan/confirmed
cat /proc/sys/kernel/random/boot_id
""")
    return text.splitlines()


def rules(table, src):
    # Use exactly the production generator's balanced mark assignments. The
    # stock classifier then restores those marks to packets and selects routes.
    lib = HERE / "SmartWAN/balance-lib.sh"
    out = subprocess.check_output(["sh","-c",'. "$1"; emit_plan 192.168.0.1 10.238.78.192',
                                   "plan",str(lib)], env=dict(os.environ,HOME_PERCENT="30"),text=True)
    marker="NFT add rule ip smartwan05 select_wan ct state new "
    marks=[s.removeprefix("NFT add rule ip smartwan05 select_wan ").replace(" ct mark set "," counter ct mark set ")
           for s in out.splitlines() if s.startswith(marker)]
    if len(marks)!=2 or "numgen inc mod 100" not in marks[0]:
        raise ValueError("Unexpected production classifier")
    commands=[
        f'add table ip {table} {{ comment "{table}"; }}',
        f'add set ip {table} server {{ type ipv4_addr; flags timeout; timeout 90s; }}',
        f'add chain ip {table} choose',
        f'add chain ip {table} candidates {{ type filter hook prerouting priority -151; policy accept; }}',
        f'add rule ip {table} candidates iifname "br-lan" ip saddr {src} ip daddr @server tcp dport 443 ct direction original jump choose',
    ]
    commands.extend(f"add rule ip {table} choose {line}" for line in marks)
    return "\n".join(commands)+"\n"


def batch(ssh, text, check=False):
    cmd="nft "+("-c " if check else "")+"-f - <<'NFT'\n"+text+"NFT\n"
    SPEED["remote"](ssh,"set -eu\n"+cmd)


def main():
    directory=Path(sys.argv[1])
    if socket.getaddrinfo(SPEED["HOST"],443,socket.AF_INET,socket.SOCK_STREAM)[0][4][0]!=TEST_IP:
        raise RuntimeError("Benchmark host changed address")
    with (directory/"runs.jsonl").open("x",buffering=1) as output, TemporaryDirectory() as tmp:
        def record(row):
            line=json.dumps(row)
            print(line,file=output,flush=True)
            print(line,flush=True)
        transport=SPEED["TRANSPORT"]
        ssh=transport["pinned_ssh"](Path(tmp))
        src=str(ipaddress.IPv4Address(transport["TRANSPORT"]["wired_source"]()))
        dev=transport["TRANSPORT"]["WIRED"]
        baseline=host_state(ssh)
        prod=SPEED["remote"](ssh,"nft -n list chain ip smartwan05 select_wan")
        selection=next(line for line in prod.splitlines() if "numgen inc mod 100" in line)
        slots=[int(x.strip()) for x in selection.split("{",1)[1].split("}",1)[0].split(",")]
        if slots!=list(range(0,100,2)):
            raise RuntimeError("Saved router classifier is not 50/50")
        table="wilko_ab_"+secrets.token_hex(5)
        plan=rules(table,src)
        (directory/"trial.nft").write_text(plan)
        record({"baseline":baseline,"table":table,"server":TEST_IP,"usb_start":SPEED["cell_bytes"](ssh)})
        batch(ssh,plan,check=True)
        # The element expires independently after 90 seconds. The detached
        # janitor also removes the entire trial table if the client disappears.
        cleanup=f'nft delete table ip {table}'
        init=f"""set -eu
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
[ -f /usr/libexec/wilko-smartwan/confirmed ]
if nft list table ip {table} >/dev/null 2>&1; then exit 1; fi
setsid sh -c 'sleep 5; n=0; while nft list table ip {table} >/dev/null 2>&1; do n=$((n+1)); if [ "$n" -ge 84 ]; then {cleanup}; exit; fi; sleep 5; done' </dev/null >/dev/null 2>&1 &
nft -f - <<'NFT'
{plan}NFT
"""
        start=time.monotonic()
        totals=Counter()
        try:
            SPEED["remote"](ssh,init)
            for rnd in range(1,6):
                order=("50/50","70% USB") if rnd%2 else ("70% USB","50/50")
                for mode in order:
                    for direction in ("down","up"):
                        if time.monotonic()-start>340:
                            raise TimeoutError("Benchmark window elapsed")
                        enabled=mode=="70% USB"
                        toggle=f"flush set ip {table} server\n"
                        if enabled:
                            toggle+=f"add element ip {table} server {{ {TEST_IP} timeout 90s }}\n"
                        batch(ssh,toggle)
                        row=SPEED["measure"](ssh,TEST_IP,src,dev,mode,direction,rnd,natural=True)
                        active_set=SPEED["remote"](ssh,f"nft list set ip {table} server")
                        if (TEST_IP in active_set)!=enabled:
                            raise RuntimeError("Trial state changed during transfer")
                        record(row)
                        totals[mode,direction]+=row["connections"].get("usb",0)
                        time.sleep(1)
            record({"usb_connections_per_20":{f"{m} {d}":v for (m,d),v in totals.items()},
                    "rule_counters":SPEED["remote"](ssh,f"nft -n list chain ip {table} choose")})
        finally:
            SPEED["remote"](ssh,f"set -eu\nif nft list table ip {table} >/dev/null 2>&1; then {cleanup}; fi\nif nft list table ip {table} >/dev/null 2>&1; then exit 1; fi")
            final=host_state(ssh)
            record({"after_cleanup":final,"trial_table_removed":True,"usb_end":SPEED["cell_bytes"](ssh)})
            if final!=baseline:
                raise RuntimeError("Router baseline changed during measurement")

if __name__=="__main__":
    main()
