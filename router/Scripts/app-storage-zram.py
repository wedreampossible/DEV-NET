#!/usr/bin/env python3
"""Run the application benchmark over wired SSH and write the measured Desktop report."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import runpy
import shutil
import socket
from statistics import median
import subprocess
import sys
import tempfile


SCRIPTS = Path(__file__).resolve().parent
REPORTS = SCRIPTS.parent / "Reports"
REPORT = REPORTS / "APP-STORAGE-ZRAM.md"
TRANSPORT = runpy.run_path(str(SCRIPTS / "ROUND-011" / "inspect-p2.py"))
MODES = ("off", "on")
ROWS = 196608


def forward_route(source):
    iface = TRANSPORT["WIRED"]
    rows = json.loads(subprocess.check_output(
        ["ip", "-j", "-4", "route", "get", "1.1.1.1", "oif", iface], text=True))
    if len(rows) != 1 or (rows[0].get("dev"), rows[0].get("gateway"), rows[0].get("prefsrc")) != (
            iface, TRANSPORT["ROUTER"], source):
        raise ValueError("Ethernet forwarding path through the router unavailable")


def collect(folder, log):
    if socket.gethostname() != "wilko-pc":
        raise ValueError("Expected wilko-pc")
    source = TRANSPORT["wired_source"]()
    forward_route(source)
    print(f"Ethernet {TRANSPORT['WIRED']} source {source}, forwarding through {TRANSPORT['ROUTER']}",
          file=log, flush=True)
    ssh_dir = Path.home() / ".ssh"
    with tempfile.NamedTemporaryFile(mode="w") as key, tempfile.TemporaryFile(mode="w+") as payload:
        key.write(TRANSPORT["pinned_key"](ssh_dir / "known_hosts"))
        key.flush()
        ssh = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(ssh_dir / "wilko-openwrt")]
        for opt in (f"UserKnownHostsFile={key.name}", "GlobalKnownHostsFile=/dev/null",
                    "HostKeyAlgorithms=ssh-ed25519", "StrictHostKeyChecking=yes", "UpdateHostKeys=no",
                    "IdentityAgent=none", "BatchMode=yes", "IdentitiesOnly=yes", "ForwardAgent=no",
                    "ClearAllForwardings=yes", "PreferredAuthentications=publickey", "ConnectTimeout=6",
                    "ServerAliveInterval=10", "ServerAliveCountMax=6"):
            ssh += ["-o", opt]
        payload.write("phase() {\n" + (SCRIPTS / "extroot-common.sh").read_text() + "\n" +
                      (SCRIPTS / "app-zram-device.sh").read_text() + "\n}\nphase\n")
        payload.seek(0)
        ping = output = None
        runs = {}
        samples = defaultdict(list)
        spaces = {}
        final = ended = False
        boot = None
        active = None
        probe_error = None
        try:
            with subprocess.Popen([*ssh, "root@" + TRANSPORT["ROUTER"], "sh -s"], stdin=payload,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace") as conn:
                for line in conn.stdout:
                    print(line, end="", file=log, flush=True)
                    f = line.split()
                    if not f:
                        continue
                    if f[0] == "BOOT":
                        boot = f[1]
                    elif f[0] == "SPACE":
                        spaces[f[1]] = list(map(int, f[2:]))
                    elif f[0] == "BEGIN":
                        mode, rep = f[1:]
                        if mode not in MODES or rep not in "1 2 3 4 5".split() or active is not None:
                            raise ValueError("Unexpected trial start")
                        active = (mode, rep)
                        try:
                            forward_route(source)
                            output = (folder / f"ping-{mode}-{rep}.log").open("x")
                            ping = subprocess.Popen(
                                ["ping", "-4", "-n", "-I", TRANSPORT["WIRED"], "-i", "0.2", "-c", "20",
                                 "-w", "7", "1.1.1.1"], stdout=output, stderr=subprocess.STDOUT,
                                env={**os.environ, "LC_ALL": "C"})
                        except (OSError, ValueError, subprocess.SubprocessError) as error:
                            probe_error = str(error)
                            print(f"Forwarding probe unavailable: {error}", file=log, flush=True)
                    elif f[0] == "S":
                        samples[(f[1], f[2])].append(tuple(map(int, f[3:])))
                    elif f[0] == "END":
                        if tuple(f[1:3]) != active or active in runs:
                            raise ValueError("Unexpected application trial boundary")
                        # Keep draining the remote run through restoration if a latency probe fails.
                        complete = ping is not None and ping.poll() is not None
                        if ping is not None:
                            if not complete:
                                ping.terminate()
                            ping.wait()
                        if output is not None:
                            output.close()
                        output = ping = None
                        batches, elapsed, pages, writes = f[3:]
                        runs[active] = (int(batches), int(elapsed),
                                        None if pages == "unavailable" else int(pages), int(writes), complete)
                        active = None
                    elif line.startswith("FINAL writable p2"):
                        final = True
                    elif line.strip() == "REMOTE_EXIT 0":
                        ended = True
                rc = conn.wait()
                print(f"SSH exit {rc}", file=log, flush=True)
        finally:
            if ping is not None:
                if ping.poll() is None:
                    ping.terminate()
                ping.wait()
            if output is not None:
                output.close()
        if rc or not final or not ended or not boot:
            raise ValueError("Incomplete benchmark or final readback; see transcript")
        if probe_error:
            raise ValueError(f"Router restored; forwarding measurements incomplete: {probe_error}")
    return boot, spaces, runs, samples


def summarize(folder, runs, samples):
    result = {}
    for mode in MODES:
        rates, mem, logical, allocated, rtts = [], [], [], [], []
        sent = received = block_writes = 0
        page_counts = []
        for rep in map(str, range(1, 6)):
            batches, centiseconds, pages, writes, complete = runs[(mode, rep)]
            data = samples[(mode, rep)]
            if (batches < 1 or centiseconds < 850 or writes < 0 or
                    (pages is not None and pages < 0) or len(data) < 3):
                raise ValueError("Incomplete router measurements")
            rates.append(2 * ROWS * batches * 100 / centiseconds)
            mem.append(median(row[0] for row in data) / 1024)
            logical.extend(row[1] / 1048576 for row in data)
            allocated.extend(row[2] / 1048576 for row in data)
            page_counts.append(pages)
            block_writes += writes
            pinglog = (folder / f"ping-{mode}-{rep}.log").read_text()
            summary = re.search(r"(\d+) packets transmitted, (\d+) received", pinglog)
            replies = [float(v) for v in re.findall(r"icmp_seq=\d+[^\n]*?time[=<]([\d.]+) ms", pinglog)]
            if not complete or not summary or int(summary[1]) != 20 or int(summary[2]) != len(replies):
                raise ValueError("Forwarding probe was incomplete or outside workload window")
            sent += int(summary[1])
            received += len(replies)
            rtts += replies
        result[mode] = dict(rates=rates, rate=median(rates), mem=median(mem), logical=max(logical),
                            physical=max(allocated), pages=None if None in page_counts else sum(page_counts),
                            block_writes=block_writes, sent=sent, received=received,
                            p95=sorted(rtts)[math.ceil(.95 * len(rtts)) - 1] if rtts else None,
                            loss=100 * (sent - received) / sent)
    return result


def table_row(label, a, b, unit="", precision=2, delta_unit=None, missing="Unavailable"):
    if a is None or b is None:
        cells = [missing if value is None else f"{value:,.{precision}f}{unit}" for value in (a, b)]
        return f"| {label} | {cells[0]} | {cells[1]} | — | — |"
    percent = f"{(b-a)/a*100:+.2f}%" if a else "Undefined from zero"
    return (f"| {label} | {a:,.{precision}f}{unit} | {b:,.{precision}f}{unit} | "
            f"{b-a:+,.{precision}f}{unit if delta_unit is None else delta_unit} | {percent} |")


def render(folder, boot, spaces, result):
    a, b = (result[m] for m in MODES)
    p2 = spaces["/overlay"]
    p3 = spaces.get("/mnt/nas")
    nas_result = "The verified 204.3 GiB p3 partition was unmounted throughout the benchmark."
    if p3 is not None:
        nas_result = (f"P3 was mounted at `/mnt/nas` with {p3[2]:,} KiB "
                      f"({p3[2]/1048576:.2f} GiB) available.")
    internal_log = (REPORTS / "EXTROOT-RECOVERY/internal-fallback-ready.log").read_text()
    baseline = int(re.search(r"^/dev/ubi0_2\s+\d+\s+\d+\s+(\d+)\s+\d+%\s+/overlay$", internal_log, re.M)[1])
    differences = [
        table_row("Application throughput, median records/s", a["rate"], b["rate"], precision=0),
        table_row("Time per two concurrent sorts, median batch average", 2*ROWS/a["rate"], 2*ROWS/b["rate"], " s", precision=3),
        table_row("Available RAM, median under load", a["mem"], b["mem"], " MiB"),
        table_row("Peak logical data in ZRAM", a["logical"], b["logical"], " MiB"),
        table_row("Peak physical RAM allocated by ZRAM", a["physical"], b["physical"], " MiB"),
        table_row("System pages swapped out during timed runs", a["pages"], b["pages"], precision=0),
        table_row("ZRAM device writes completed during timed runs", a["block_writes"], b["block_writes"], precision=0),
        table_row("Wired forwarding p95", a["p95"], b["p95"], " ms", missing="No replies"),
        table_row("Wired forwarding packet loss", a["loss"], b["loss"], "%", delta_unit=" pp"),
    ]
    overlap = min(a["rates"]) <= max(b["rates"]) and min(b["rates"]) <= max(a["rates"])
    variation = ("The observed throughput ranges overlap. The timing difference is within run-to-run variation."
                 if overlap else "The throughput ranges are separated in this run. The fixed test order leaves order effects possible.")
    traffic = (f"The ZRAM block device completed {b['block_writes']:,} writes during the timed ZRAM runs. "
               "The memory and device counters include background processes.")
    if a["pages"] is None or b["pages"] is None:
        traffic += " The kernel pswpout page count was unavailable for at least one condition."
    rel = folder.relative_to(REPORTS)
    report = f"""# Application storage and ZRAM

**Application storage.** On boot `{boot}`, writable ext4 p2 supplied the running root upper; the installed `/usr/sbin/tree` ran and matched the authenticated copy on device 179:2. Final p2 free space was **{p2[2]:,} KiB ({p2[2]/1048576:.3f} GiB)**. The internal-flash boot had **{baseline:,} KiB** available. The gain in available application storage was **{p2[2]-baseline:,} KiB ({(p2[2]-baseline)/1048576:.3f} GiB)**, or **{p2[2]/baseline:.2f}×** the original amount ({(p2[2]/baseline-1)*100:+,.1f}%). [Internal-flash baseline](EXTROOT-RECOVERY/internal-fallback-ready.log) · [Current wired readback]({rel}/router.log)

**Separate NAS volume.** {nas_result} Root capacity counts p2 alone.

| Application benchmark | ZRAM off | 256 MiB ZRAM on | Absolute change | Relative change |
|---|---:|---:|---:|---:|
{chr(10).join(differences)}

**Interpretation.** Median available memory changed by {b['mem']-a['mem']:+.2f} MiB. Throughput ranged from {min(a['rates']):,.0f} to {max(a['rates']):,.0f} records/s with swap off, and from {min(b['rates']):,.0f} to {max(b['rates']):,.0f} with ZRAM. {variation} {traffic} The latency measure includes the router's upstream path. Replies were {a['received']}/{a['sent']} off and {b['received']}/{b['sent']} on. [Per-run rates and probe totals]({rel}/metrics.json)

Two concurrent BusyBox sort processes each ordered the same 196,608 deterministic local request records. Every output matched a fixed SHA256. Both conditions used a tmpfs input, a full warm-up, identical worker limits and five timed intervals of at least 8.5 seconds. Throughput is the median across intervals; available RAM is the median of the per-interval medians. ZRAM peaks are sampled device-wide values. Each interval included twenty Ethernet-bound probes through the router. Forwarding p95 is nearest-rank over received probes; packet loss uses all transmitted probes. The router confirmed the same boot and mounts and 256 MiB ZRAM as the sole final swap. [Transcript]({rel}/router.log) · [Earlier synthetic trial](ZRAM-TRIAL.md)
"""
    return report


def main():
    if len(sys.argv) != 1:
        sys.exit("Run without arguments.")
    os.umask(0o077)
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=REPORTS / "APP-STORAGE-ZRAM"))
    print(f"Private evidence: {folder}", flush=True)
    previous = REPORT.read_bytes() if REPORT.exists() else None
    with (folder / "router.log").open("x") as log:
        print(datetime.now(timezone.utc).isoformat(), file=log, flush=True)
        try:
            boot, spaces, runs, samples = collect(folder, log)
            result = summarize(folder, runs, samples)
            (folder / "metrics.json").write_text(json.dumps(result, indent=2) + "\n")
            output = render(folder, boot, spaces, result)
            if previous is not None:
                if REPORT.read_bytes() != previous:
                    raise ValueError("Shared report changed during collection")
                archive = REPORTS / "History" / ("app-zram-before-" + folder.name)
                archive.mkdir()
                shutil.copy2(REPORT, archive / REPORT.name)
            draft = folder / "report.tmp"
            draft.write_text(output)
            os.replace(draft, REPORT)
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
            print(f"HOLD {error}", file=log)
            sys.exit(f"HOLD {error}")
    print(f"Measured report: {REPORT}")


if __name__ == "__main__":
    main()
