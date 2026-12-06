#!/usr/bin/env python3
"""Check the hosted OnePlus policy. Open inbound VPN only on explicit activation."""
import argparse
import ipaddress
import json
from pathlib import Path
import runpy
import tempfile


PHONE = "100.118.6.33"
ROUTER = "100.110.245.99"
SMB = runpy.run_path(str(Path(__file__).with_name("smb-deploy-wired.py")))
MEDIA = runpy.run_path(str(Path(__file__).with_name("smb-media.py")))
FILTER = r"""
tailscale debug netmap | ucode -e 'import * as fs from "fs";
    let n=json(fs.readfile("/dev/stdin"));
    if (type(n.PacketFilter)!="array") exit(1);
    printf("FILTER %J\n",n.PacketFilter);'
"""
STATUS = r"""
tailscale status --json | ucode -e 'import * as fs from "fs";
    let s=json(fs.readfile("/dev/stdin")), peers=[], laptop=null;
    let raw=fs.readfile("/etc/wilko-smb/dashboard-laptop.json"), pc=raw ? json(raw) : null;
    for(let k in s.Peer || {}) {
        let p=s.Peer[k];
        if(pc && pc.id===p.ID && p.HostName=="wilko-pc" && lc(p.OS)=="linux" && index(p.TailscaleIPs,pc.ip)>=0)
            laptop={ip:pc.ip,smb:pc.smb===true};
        if(p.TailscaleIPs[0]=="100.118.6.33") push(peers,[p.HostName,lc(p.OS)]);
    }
    if(s.BackendState!="Running" || s.Self.HostName!="wilko-smartwan" ||
       length(peers)!=1 || peers[0][0]!="OnePlus 15" || peers[0][1]!="android") exit(1);
    printf("SELF %J\nLAPTOP %J\n",s.TailscaleIPs,laptop);'
"""


def check_filter(rules, addresses, laptop=None):
    """Require the exact phone SMB grant and allow its optional dashboard grant."""
    own = [ipaddress.ip_address(a) for a in addresses]
    if ipaddress.ip_address(ROUTER) not in own:
        raise ValueError("Router address differs from enrollment")
    allowed = False
    for rule in rules:
        for cap in rule.get("Caps") or []:
            # An application capability is outside this SMB-only deployment.
            if any(ip in ipaddress.ip_network(cap["Dst"]) for ip in own):
                raise ValueError("Hosted policy includes an application grant for the router")
        for dst in rule.get("Dsts") or []:
            network = ipaddress.ip_network(dst["Net"])
            if not any(ip in network for ip in own):
                continue
            sources = {ipaddress.ip_network(src) for src in rule["Srcs"]}
            permitted = {ipaddress.ip_network(PHONE)}
            if laptop and (dst["Ports"] == {"First": 8443, "Last": 8443} or laptop["smb"] is True):
                permitted.add(ipaddress.ip_network(laptop["ip"]))
            if (network != ipaddress.ip_network(ROUTER)
                    or not sources or not sources <= permitted or rule.get("SrcCaps")
                    or set(rule["IPProto"]) != {6} or dst["Ports"] not in ({"First": 445, "Last": 445}, {"First": 8443, "Last": 8443})):
                raise ValueError("Hosted policy still allows a broader source, destination, protocol or port")
            allowed |= dst["Ports"]["First"] == 445 and ipaddress.ip_network(PHONE) in sources
    if not allowed:
        raise ValueError("Hosted policy does not yet include the phone's SMB grant")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activate", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        ssh = SMB["pinned_ssh"](Path(tmp))

        def remote(body):
            result = SMB["run_step"](ssh, SMB["GUARDS"] + "\n" + MEDIA["STATE"] + "\n" + body)
            result.check_returncode()
            return result.stdout.decode().splitlines()

        def verify():
            lines = remote(STATUS + FILTER)
            values = {key: json.loads(line[len(key) + 1:])
                      for line in lines for key in ("SELF", "FILTER", "LAPTOP") if line.startswith(key + " ")}
            check_filter(values["FILTER"], values["SELF"], values.get("LAPTOP"))

        verify()
        print("PASS effective hosted policy includes phone SMB and permits only enrolled dashboard sources", flush=True)
        if args.activate:
            # Check both enforcement layers while shields are still up.
            remote(r"""
/usr/libexec/wilko-smb-guard pin
test "$(uci -q get firewall.wilkots.input)" = REJECT
test "$(uci -q get firewall.wilkots.forward)" = REJECT
nft -n list chain inet fw4 input | grep -Fq 'iifname "tailscale0" jump input_wilkots'
nft -n list chain inet fw4 input_wilkots | grep -F 'ip saddr 100.118.6.33 ip daddr 100.110.245.99 tcp dport 445' | grep -Fq accept
test -f /etc/wilko-smb/phone-input.nft
pidof ksmbd.mountd >/dev/null
tailscale debug prefs | ucode -e 'import * as fs from "fs";let p=json(fs.readfile("/dev/stdin"));if(p.RunSSH || p.NetfilterMode!=0 || length(p.AdvertiseRoutes || [])) exit(1);'
""")
            try:
                remote("tailscale set --shields-up=false")
                verify()
                remote("""tailscale debug prefs | ucode -e 'import * as fs from "fs";let p=json(fs.readfile("/dev/stdin"));if(p.ShieldsUp!=false) exit(1);'""")
            except BaseException:
                remote("tailscale set --shields-up=true")
                raise
            print("PASS phone SMB enabled for cellular testing")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError) as error:
        raise SystemExit(str(error))
