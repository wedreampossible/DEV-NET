#!/usr/bin/env python3
"""One opt-in 32 MiB USB download and offline entry of delayed carrier readings."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import fcntl
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SPEED = runpy.run_path(str(HERE / "smartwan-speed-test.py"))
TRIAL = HERE.parent / "Reports/SMARTWAN-DASHBOARD/usb-usage-20261205/carrier-test.json"
SIZE = 32 * 1024**2
PLAN = ("One HTTPS download of 32 MiB (33,554,432 file bytes) over the OnePlus USB tether. "
        "Interface traffic will also include acknowledgments, protocol overhead and other activity.")
UNITS = {"B": 1, "MB": 10**6, "GB": 10**9, "MiB": 2**20, "GiB": 2**30}
PROBE = """
set -eu
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
usb=/sys/class/net/usb0
idx=$(cat "$usb/ifindex")
[ "$(cat "$usb/device/../idVendor")" = 22d9 ]
[ "$(cat "$usb/device/../product")" = 'OnePlus 15' ]
grep -q '^# smartwan-uplinks auto [0-9]* 1 1$' /etc/nftables.d/42-wilko-uplinks.nft
[ "$(ubus call wilko.speed status | jsonfilter -e '@.running')" = false ]
if [ -d /sys/class/net/phy0-ap0 ]; then
    stations=$(iw dev phy0-ap0 station dump)
    for mac in $(awk 'tolower($4)=="oneplus-15" {print tolower($2)}' /tmp/dhcp.leases); do
        if echo "$stations" | awk -v mac="$mac" '$1=="Station" && tolower($2)==mac {seen=1} END{exit !seen}'; then
            echo 'Turn off OnePlus Wi-Fi before the cellular test' >&2
            exit 1
        fi
    done
fi
cat /proc/sys/kernel/random/boot_id
echo "$idx"
awk '$1=="usb0:" {print $2,$10;found++} END{exit !(found==1)}' /proc/net/dev
[ "$(cat "$usb/ifindex")" = "$idx" ]
date -u +%Y-%m-%dT%H:%M:%SZ
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(record):
    tmp = TRIAL.with_suffix(".new")
    with tmp.open("w") as output:
        json.dump(record, output, indent=2)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    tmp.replace(TRIAL)


def reading():
    print("Use both counters for this line in the same billing cycle. Enter the numbers exactly "
          "as displayed, including trailing zeros. Press Enter for an unavailable reading.")
    result = {"entered": now(), "as_of": input("Carrier’s last-updated time and timezone (if shown): ").strip()}
    for bucket in ("regular", "hotspot"):
        raw = input(f"{bucket.title()} reading (e.g. 2.540 GB used, 200 MB remaining): ").split()
        if not raw:
            result[bucket] = None
            continue
        if len(raw) != 3 or raw[1] not in UNITS or raw[2] not in ("used", "remaining"):
            raise ValueError("Enter a number, B/MB/GB/MiB/GiB, then used/remaining.")
        value = Decimal(raw[0])
        if not value.is_finite() or value < 0 or "e" in raw[0].lower():
            raise ValueError("Use a nonnegative decimal number as displayed.")
        result[bucket] = raw
    return result


def snapshot(ssh):
    boot, index, counters, stamp = SPEED["remote"](ssh, PROBE).splitlines()
    rx, tx = map(int, counters.split())
    return dict(boot=boot, ifindex=int(index), rx=rx, tx=tx, utc=stamp)


def delta(record):
    a, b = record["before"], record["after"]
    if a["boot"] != b["boot"] or a["ifindex"] != b["ifindex"]:
        raise ValueError("USB instance or router boot changed")
    rx, tx = b["rx"] - a["rx"], b["tx"] - a["tx"]
    if rx < record["payload"] or tx < 0:
        raise ValueError("Counter reset or incomplete interface accounting")
    return {"download": rx, "upload": tx, "total": rx + tx}


def download(ssh, record):
    addresses = {key: line.split(" inet ")[1].split("/")[0] for key, line in
                 zip(("home", "usb"), SPEED["check_state"](ssh).splitlines(), strict=True)}
    transport = SPEED["TRANSPORT"]["TRANSPORT"]
    src, dev = transport["wired_source"](), transport["WIRED"]
    host = SPEED["HOST"]
    ip = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    # Select one natural Automatic connection with both its mark and translated
    # source verified. Only the selected connection receives any HTTP request.
    for _ in range(12):
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.settimeout(20)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, dev.encode() + b"\0")
            sock.bind((src, 0))
            sock.connect((ip, 443))
            port = sock.getsockname()[1]
            if SPEED["classify"](ssh, ip, src, [port], addresses).get(port) != "usb":
                continue
            with closing(HTTPConnection(host, 443, timeout=20)) as conn:
                conn.sock = SPEED["CTX"].wrap_socket(sock, server_hostname=host)
                conn.auto_open = False
                conn.request("GET", "/backend/garbage.php?ckSize=32",
                             headers={"Accept-Encoding": "identity", "Connection": "close"})
                with conn.getresponse() as response:
                    if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
                        raise ValueError("Unexpected HTTP response")
                    if response.length is not None and response.length != SIZE:
                        raise ValueError("Unexpected file size")
                    while record["payload"] < SIZE:
                        data = response.read(min(SIZE - record["payload"], 64 * 1024))
                        if not data:
                            raise ValueError("Download stopped early")
                        record["payload"] += len(data)
                    if response.read(1):
                        raise ValueError("Server sent an oversized response")
            return
    raise ValueError("Could not verify a USB connection under Automatic")


def precision(field):
    value, units, _ = field
    return Decimal(10)**Decimal(value).as_tuple().exponent * UNITS[units]


def compare(record, after, settled):
    if not settled or "delta" not in record or record.get("error") or record["payload"] != SIZE:
        return "Inconclusive"
    # With heavy competing traffic even a settled bucket rise can be unrelated.
    # Reserve 20% for both directions of protocol overhead and idle chatter.
    if not SIZE <= record["delta"]["total"] <= SIZE * 1.2:
        return "Inconclusive"
    candidates = []
    unchanged = []
    for key in ("regular", "hotspot"):
        a, b = record["carrier_before"][key], after[key]
        if not a or not b or a[2] != b[2]:
            return "Inconclusive"
        av, bv = Decimal(a[0]), Decimal(b[0])
        change = bv * UNITS[b[1]] - av * UNITS[a[1]]
        if a[2] == "remaining":
            change = -change
        # Allow one display increment for rounding across the pair. If a
        # whole test can disappear into the rounding, neither bucket is known.
        step = max(precision(a), precision(b))
        if 2 * step >= SIZE:
            return "Inconclusive"
        if change > step and SIZE - step <= change <= record["delta"]["total"] + step:
            candidates.append(key)
        if change == 0:
            unchanged.append(key)
    if len(candidates) == 1 and len(unchanged) == 1:
        return f"Readings support the {candidates[0]} allowance"
    return "Inconclusive"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=("plan", "run", "reading"), default="plan")
    action = parser.parse_args().action
    print(PLAN)
    if action == "plan":
        print("First compare carrier history for 2026-12-05 10:33:17–10:34:06 PST (752 MiB USB payload).")
        return
    os.umask(0o077)
    TRIAL.parent.mkdir(parents=True, exist_ok=True)
    with TRIAL.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == "reading":
            record = json.loads(TRIAL.read_text())
            after = reading()
            settled = input("Does the carrier confirm this period is fully posted, both allowances are distinct, "
                            "and the baseline and end cover only this test with no other material use "
                            "or cycle change? [yes/no] ").strip().lower() == "yes"
            verdict = compare(record, after, settled)
            record["followups"].append(dict(reading=after, settled=settled, verdict=verdict))
            save(record)
            print(verdict, "·", TRIAL)
            return
        if TRIAL.exists():
            raise ValueError("One trial already recorded. Use 'reading' to append a carrier update.")
        print("Use a quiet interval. Turn off phone Wi-Fi, keep mobile data and USB tethering on, "
              "and pause other cellular usage. Wait for earlier usage to settle.")
        baseline = reading()
        if any(not baseline[k] or 2 * precision(baseline[k]) >= SIZE for k in ("regular", "hotspot")):
            print("Inconclusive. These baseline readings cannot distinguish a 32 MiB change. No download started.")
            return
        if input("To authorize this single download now, type RUN 32 MiB: ").strip() != "RUN 32 MiB":
            print("Cancelled before download.")
            return
        record = dict(carrier_before=baseline, payload=0, followups=[], authorized=now())
        with TemporaryDirectory() as tmp:
            ssh = SPEED["TRANSPORT"]["pinned_ssh"](Path(tmp))
            record["before"] = snapshot(ssh)
            save(record)  # Claim the one attempt before the first external connection.
            try:
                download(ssh, record)
            except (Exception, KeyboardInterrupt) as exc:
                record["error"] = str(exc) or type(exc).__name__
            finally:
                try:
                    record["after"] = snapshot(ssh)
                    record["delta"] = delta(record)
                except Exception as exc:
                    record["counter_error"] = str(exc)
                save(record)
            print(json.dumps({k: record.get(k) for k in ("before","after","payload","delta","error","counter_error")}, indent=2))
            print("Inconclusive pending settled carrier readings. Use the reading command after the carrier updates.", TRIAL)
            if "error" in record or "counter_error" in record:
                raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, InvalidOperation, EOFError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
