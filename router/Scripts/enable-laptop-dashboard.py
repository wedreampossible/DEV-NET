#!/usr/bin/env python3
"""Add dashboard HTTPS for this enrolled laptop over the pinned wired connection."""
from hashlib import sha256
from ipaddress import ip_address, ip_network
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
TRANSPORT = runpy.run_path(str(HERE / "smb-deploy-wired.py"))
PHONE = "100.118.6.33"
ROUTER = "100.110.245.99"


def identity():
    status = json.loads(subprocess.check_output(["tailscale", "status", "--json"]))
    node = status["Self"]
    if status["BackendState"] != "Running" or node["HostName"] != "wilko-pc" or node["OS"] != "linux":
        raise ValueError("Expected connected wilko-pc on Linux")
    addresses = [str(ip) for addr in node["TailscaleIPs"] if (ip := ip_address(addr)) in ip_network("100.64.0.0/10")]
    if len(addresses) != 1 or addresses[0] in (PHONE, ROUTER) or not node["ID"]:
        raise ValueError("Invalid laptop enrollment")
    return {"ip": addresses[0], "id": node["ID"]}


def add_laptop_rule(source, pc_ip, smb=False, dashboard=True):
    lines = source.splitlines(keepends=True)
    markers = ['iifname != "tailscale0" ip saddr ']
    if dashboard:
        markers.extend(['ct original proto-dst 8443', 'tcp dport 8443 counter dnat'])
    if smb:
        markers.append('tcp dport 445 counter return')
    for marker in markers:
        matching = [i for i,line in enumerate(lines) if marker in line and PHONE in line]
        if matching:
            if len(matching) != 1:
                raise ValueError("Ambiguous base rule")
            i = matching[0]
            lines.insert(i+1, lines[i].replace(PHONE, pc_ip))
    return "".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-smb", action="store_true", help="Also allow this laptop to access WILKO over SMB")
    args = parser.parse_args()
    pc = identity()
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        ssh = TRANSPORT["pinned_ssh"](stage)
        readback = TRANSPORT["run_step"](ssh, 'set -eu; test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800; if [ -f /etc/wilko-smb/dashboard-laptop.json ]; then cat /etc/wilko-smb/dashboard-laptop.json; fi')
        readback.check_returncode()
        previous = json.loads(readback.stdout or b"{}")
        if previous and (previous.get("id"), previous.get("ip")) != (pc["id"], pc["ip"]):
            raise ValueError("Router enrollment differs from this laptop")
        if args.with_smb or previous.get("smb") is True:
            pc["smb"] = True
        sources = {"validator": HERE/"Dashboard/check-phone.uc"}
        guest_file = "/etc/wilko-smb/studio-phone.json"
        enrollment = TRANSPORT["run_step"](ssh, f"set -eu\nif [ -e {guest_file} ]; then cat {guest_file}; fi")
        enrollment.check_returncode()
        guest_ip = None
        if enrollment.stdout:
            guest = json.loads(enrollment.stdout)
            ip = ip_address(guest["ip"])
            if ip not in ip_network("100.64.0.0/10") or str(ip) in (PHONE, ROUTER, pc["ip"]):
                raise ValueError("Invalid STUDIO enrollment address")
            guest_ip = str(ip)
            sources["studio.json"] = stage/"studio.json"
            sources["studio.json"].write_bytes(enrollment.stdout)
        for name,path in (("guard", HERE/"SMB/phone-input.nft"), ("web", HERE/"SmartWAN/phone-dashboard.nft")):
            sources[name] = stage/name
            base = path.read_text()
            if name == "guard":
                if guest_ip:
                    base = add_laptop_rule(base, guest_ip, smb=True, dashboard=False)
                sources["base-guard"] = stage/"base-guard"
                sources["base-guard"].write_text(base)
                sources["dashboard-only"] = stage/"dashboard-only"
                sources["dashboard-only"].write_text(add_laptop_rule(base, pc["ip"]))
            sources[name].write_text(add_laptop_rule(base, pc["ip"], pc.get("smb",False)))
        sources["pc.json"] = stage/"pc.json"
        sources["pc.json"].write_text(json.dumps(pc)+"\n")
        bundle = TRANSPORT["PLAN"]["SUPPORT"]["bundle"](sources)
        script = TRANSPORT["GUARDS"] + r"""
work=$(mktemp -d /tmp/wilko-pc-dashboard.XXXXXX)
trap 'rm -rf "$work"' EXIT
cd "$work"
cat > payload.tar
echo 'HASH  payload.tar' | sha256sum -cs -
tar xf payload.tar
sha256sum -cs SHA256SUMS
(
""".replace("HASH",sha256(bundle).hexdigest()) + (HERE/"Dashboard/enable-laptop-https.sh").read_text() + "\n)\n"
        result = TRANSPORT["run_step"](ssh, script, bundle)
        sys.stdout.buffer.write(result.stdout)
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
