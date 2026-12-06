#!/usr/bin/env python3
"""Publish only the passive telemetry extension onto the existing SmartWAN view."""
import argparse
import hashlib
import io
import json
import runpy
import shlex
import socket
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "Dashboard/traffic"
transport = runpy.run_path(str(HERE / "smb-deploy-wired.py"))
view = "/www/luci-static/resources/view/wilko/smartwan.js"
anchor = "        bindAdminMenu();"
hook = next(line for line in (HERE/"Dashboard/smartwan.js").read_text().splitlines() if "L.require('wilko.traffic')" in line)
known_views = {
    "231ca4297aa388989744ca475e0f542a04da894b3effca9b516ff01d89427dc2",
    "f76319d63f6f01674714ce0719548c99ce91f234ca9a8c4d5ef4b77d3bbe95bf",
}
geo_digest = "3b6c222f70fcd76acfff2595e7b35753c0d8456457d3f45955a2a29a21304b05"
paths = {
    "locations.bin": "/usr/share/devnet-traffic/locations.bin",
    "devices.json": "/usr/share/devnet-traffic/devices.json",
    "dns-names.uc": "/usr/share/devnet-traffic/dns-names.uc",
    "dns-names.init": "/etc/init.d/devnet-dns-names",
    "recent.uc": "/usr/share/devnet-traffic/recent.uc",
    "recent.nft": "/usr/share/devnet-traffic/recent.nft",
    "recent.init": "/etc/init.d/devnet-recent",
    "devnet.traffic": "/usr/libexec/rpcd/devnet.traffic",
    "acl.json": "/usr/share/rpcd/acl.d/devnet-traffic.json",
    "traffic.css": "/www/luci-static/resources/wilko-dashboard/traffic.css",
    "traffic.js": "/www/luci-static/resources/wilko/traffic.js",
    "installed.sha256": "/usr/share/devnet-traffic/installed.sha256",
    "smartwan.js": view,
}
INSTALL = r"""
set -eu
umask 077
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
awk '$3=="179:2" && $5=="/overlay" && $6~/^rw,/ && $(NF-2)=="ext4" {ok=1} END{exit !ok}' /proc/self/mountinfo
exec 7>/var/lock/wilko-dashboard-install.lock
flock -x 7
work=$(mktemp -d /usr/share/.devnet-traffic.XXXXXX)
cd "$work"
mkdir before
touch written
ok=0
names=/etc/init.d/devnet-dns-names
was_running=0
was_enabled=0
[ ! -x "$names" ] || { "$names" running && was_running=1; "$names" enabled && was_enabled=1; :; }
service_changed=0
history=/etc/init.d/devnet-recent
history_running=0
history_enabled=0
[ ! -x "$history" ] || { "$history" running && history_running=1; "$history" enabled && history_enabled=1; :; }
history_changed=0
rollback() {
    if [ "$ok" = 0 ] && [ -s written ]; then
        if [ "$history_changed" = 1 ] && [ -x "$history" ]; then
            "$history" stop || :
            [ "$history_enabled" = 1 ] || "$history" disable || :
        fi
        if [ "$service_changed" = 1 ] && [ -x "$names" ]; then
            "$names" stop || :
            [ "$was_enabled" = 1 ] || "$names" disable || :
        fi
        while read -r key path; do
            if [ -f "$path" ] && cmp -s "$key" "$path"; then
                if [ -f "before/$key" ]; then cp -p "before/$key" "$path"; else rm -f "$path"; fi
            fi
        done < written
        if [ "$service_changed" = 1 ] && [ "$was_running" = 1 ]; then "$names" start || :; fi
        /etc/init.d/rpcd reload || :
        if [ "$history_changed" = 1 ] && [ "$history_running" = 1 ]; then "$history" start || :; fi
    fi
    rm -rf "$work"
}
trap rollback EXIT
sha256sum /etc/config/network /etc/config/firewall /etc/nftables.d/42-wilko-uplinks.nft > policy
tar xf -
sha256sum -cs SHA256SUMS
ucode -c -o check.uc devnet.traffic
ucode -c -o names.ucb dns-names.uc
sh -n dns-names.init
ucode -c -o recent.ucb recent.uc
sh -n recent.init
for option in flow_offloading flow_offloading_hw; do
    [ "$(uci -q get firewall.@defaults[0].$option || echo 0)" = 0 ] || { echo 'Forwarding offload is enabled' >&2; exit 1; }
done
if nft -t list table ip devnet_history > existing-table 2>/dev/null; then
    grep -Fq 'comment "DEV-NET TCP history v1"' existing-table || { echo 'Unmanaged accounting table' >&2; exit 1; }
else
    nft -c -f recent.nft
fi
ucode devnet.traffic list | jsonfilter -e '@.snapshot' | grep -q '{'
printf '%s  %s\n' ORIGINAL /www/luci-static/resources/view/wilko/smartwan.js | sha256sum -cs -
while read -r key path; do
    [ ! -L "$path" ]
    if [ -e "$path" ]; then
        [ -f "$path" ]
        cmp -s "$key" "$path" && continue
        if [ "$key" != smartwan.js ]; then
            old=/usr/share/devnet-traffic/installed.sha256
            [ -f "$old" ] && [ ! -L "$old" ] || { echo "Unmanaged file: $path" >&2; exit 1; }
            if [ "$key" != installed.sha256 ]; then
                sum=$(awk -v p="$path" '$2==p {print $1}' "$old")
                printf '%s  %s\n' "$sum" "$path" | sha256sum -cs -
            fi
        fi
        cp -p "$path" "before/$key"
    fi
done < targets
while read -r key path; do
    cmp -s "$key" "$path" && continue
    dir=${path%/*}
    if [ ! -d "$dir" ]; then mkdir "$dir"; chmod 0755 "$dir"; fi
    next=$(mktemp "$dir/.traffic-install.XXXXXX")
    cp "$key" "$next"
    case "$key" in devnet.traffic|dns-names.init|recent.init) chmod 0755 "$next";; locations.bin|devices.json) chmod 0600 "$next";; *) chmod 0644 "$next";; esac
    echo "$key $path" >> written
    mv -f "$next" "$path"
done < targets
if grep -q '^dns-names\.' written || [ "$was_running" = 0 ]; then
    service_changed=1
    if [ "$was_running" = 1 ]; then "$names" restart; else "$names" start; fi
fi
if [ -s written ]; then /etc/init.d/rpcd reload; fi
if grep -q '^recent\.' written || [ "$history_running" = 0 ]; then
    if [ "$history_running" = 1 ]; then
        flushed=0
        for i in $(seq 1 45); do
            if ubus call devnet.history groups > health && [ "$(jsonfilter -i health -e @.archive.pending)" = 0 ]; then
                flushed=1
                break
            fi
            sleep 1
        done
        [ "$flushed" = 1 ] || { echo 'History journal has pending writes' >&2; exit 1; }
    fi
    history_changed=1
    if [ "$history_running" = 1 ]; then "$history" restart; else "$history" start; fi
fi
ready=0
for i in 1 2 3 4 5 6 7 8; do
    if ubus call devnet.traffic snapshot > snap && [ "$(jsonfilter -i snap -e '@.accounting')" = true ] &&
       [ "$(jsonfilter -i snap -e '@.dnsAvailable')" = true ] &&
       ubus call devnet.history recent '{"ubus_rpc_session":"installer-schema-check"}' | jsonfilter -e '@.healthy' | grep -qx true &&
       ubus call devnet.history groups '{"ubus_rpc_session":"installer-schema-check"}' | jsonfilter -e '@.archive.state' | grep -qx Recording &&
       ubus call devnet.traffic locate '{"ip":"1.1.1.1"}' | jsonfilter -e '@.place' | grep -q .; then ready=1; break; fi
    sleep 1
done
[ "$ready" = 1 ]
while read -r key path; do cmp -s "$key" "$path"; done < targets
sha256sum -cs policy
if [ "$was_enabled" = 0 ]; then "$names" enable; fi
if [ "$history_enabled" = 0 ]; then "$history" enable; fi
ok=1
echo 'PASS installed bytes, live counters, offline geolocation and routing configuration digests'
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("locations", type=Path)
    args = parser.parse_args()
    geo = args.locations.read_bytes()
    if digest(geo) != geo_digest:
        raise ValueError("Expected the verified December 2026 DB-IP IPv4 index")
    with tempfile.TemporaryDirectory() as tmp:
        ssh = transport["pinned_ssh"](Path(tmp))
        def read(cmd):
            return subprocess.check_output(ssh + ['test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 && '+cmd])
        original = read("cat "+view)
        current = original.decode()
        base = current.replace(hook+"\n","")
        if digest(base.encode()) not in known_views or base.count(anchor) != 1:
            raise ValueError("Live view has a different base version")
        # Name the workstation only when the router sees its actual wired MAC.
        route = json.loads(subprocess.check_output(["ip","-j","route","get","192.168.1.1"]))[0]
        mac = (Path("/sys/class/net")/route["dev"]/"address").read_text().strip().lower()
        arp = read("cat /proc/net/arp").decode().splitlines()
        aliases = {mac: socket.gethostname()} if any(line.split()[0:1]==[route["prefsrc"]] and
                   len(line.split())==6 and line.split()[3].lower()==mac and line.split()[5]=="br-lan"
                   for line in arp) else {}
        files = {key:(SRC/key).read_bytes() for key in ("devnet.traffic","acl.json","traffic.css","traffic.js","dns-names.uc","dns-names.init","recent.uc","recent.nft","recent.init")}
        files.update({"locations.bin":geo,"devices.json":json.dumps(aliases).encode(),
                      "smartwan.js":base.replace(anchor,hook+"\n"+anchor).encode()})
        files["installed.sha256"]="".join(f"{digest(data)}  {paths[key]}\n" for key,data in files.items() if key!="smartwan.js").encode()
        files["targets"]="".join(f"{key} {path}\n" for key,path in paths.items()).encode()
        files["SHA256SUMS"]="".join(f"{digest(data)}  {name}\n" for name,data in files.items()).encode()
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer,mode="w") as tar:
            for name,data in files.items():
                entry=tarfile.TarInfo(name); entry.size=len(data); tar.addfile(entry,io.BytesIO(data))
        result=transport["run_step"](ssh, INSTALL.replace("ORIGINAL",shlex.quote(digest(original))),buffer.getvalue())
        sys.stdout.buffer.write(result.stdout)
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
