#!/usr/bin/env python3
"""Install the media hub from the tested ARM64 bundle over pinned wired SSH."""
import argparse
import hashlib
import io
import ipaddress
import json
from pathlib import Path
import re
import runpy
import subprocess as sp
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
TRANSPORT = runpy.run_path(str(HERE / "smb-deploy-wired.py"))
WEB = "/www/luci-static/resources/"
DEST = {
    "panel.html": WEB + "wilko-dashboard/panel.html",
    "panel.css": WEB + "wilko-dashboard/panel.css",
    "smartwan.js": WEB + "view/wilko/smartwan.js",
    "traffic/traffic.js": WEB + "wilko/traffic.js",
    "index.html": "/www/smartwan/index.html",
    "media/media.js": WEB + "wilko/media.js",
    "media/qr.js": WEB + "wilko/qr.js",
    "media/qr-LICENSE.txt": WEB + "wilko-dashboard/qr-LICENSE.txt",
    "media/acl.json": "/usr/share/rpcd/acl.d/devnet-media.json",
    "media/publish-apk.sh": "/usr/libexec/devnet-publish-apk",
    "media/service": "/etc/init.d/devnet-media",
    "media/launcher": "/usr/libexec/rpcd/devnet.files",
    "media/cgi": "/www/cgi-bin/devnet-media",
    "bin/devnet-media": "/usr/libexec/devnet-media",
}
BASE = {
    "panel.html": "c031f84a5d978d4c70ad9661c5be6cb4919d8a65b13429eb280a849993bc61e7",
    "panel.css": "76e6ddc2bbe518c1f6c45570898f41989d33f95739058228ed0cd21a5878bd19",
    "smartwan.js": "9f28d8dacdbbc9e84a418ecf9be3ca9a6d6e98a28ee1b57abe4786aee79e7e36",
    "traffic/traffic.js": "5b87559685f09a53cab95eacf617c88a7a54d732f2eda1547ff1fc42f3064ea3",
    "index.html": "b2870d879b2dd4d208862cfed29db74b9084fd98b967ac34c963a3beacf48246",
}
# Earlier deployed GUI predates the optional USB usage meter.
BEFORE_USB_METER = {
    "panel.html": "5390866f13d98353f103f9fe13f0857a1b12068f9007184b7ff5cb56e864a760",
    "panel.css": "46947b146e242bd48fb185f5f7e58c72c7417f1e2d3c1620875b39a0f5b7779b",
    "smartwan.js": "856906b359d448967963a862017c11d171a99737c6058764f903428bd1b5e280",
}
INSTALL = r"""
set -eu
umask 077
test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800
/usr/libexec/wilko-smb-guard storage
exec 7>/var/lock/wilko-dashboard-install.lock; flock -x 7
d=$(mktemp -d /tmp/devnet-media-install.XXXXXX)
cd "$d"
trap 'rm -rf "$d"' EXIT
cat >pkg.tar
echo 'BUNDLE  pkg.tar' | sha256sum -cs -
tar xf pkg.tar
sha256sum -cs payload.sha
mkdir backups
svc=/etc/init.d/devnet-media
cfg=/etc/devnet-media
traffic=/www/luci-static/resources/wilko/traffic.js
ledger=/usr/share/devnet-traffic/installed.sha256
test -f "$ledger"
cp "$ledger" backups/traffic-manifest
previous=0; was_on=0; was_enabled=0
if [ -e "$svc" ]; then previous=1; if "$svc" running; then was_on=1; fi; if "$svc" enabled; then was_enabled=1; fi; fi
if [ -e "$cfg" ]; then test -d "$cfg" && test ! -L "$cfg"; fi
while read -r key dest mode old earlier; do
    test ! -L "$dest"
    if [ -e "$dest" ]; then
        test -f "$dest"
        actual=$(sha256sum "$dest" | cut -d' ' -f1)
        if ! cmp -s "$key" "$dest" && [ "$old" != "$actual" ] && [ "$earlier" != "$actual" ]; then
            grep -Fqx "$actual  $dest" "$cfg/release.sha256" || { echo "Unrecognized live file: $dest" >&2; exit 1; }
        fi
        cp -p "$dest" "backups/$key"
    fi
done <targets
newsum=$(sha256sum "$traffic" | cut -d' ' -f1)
grep -Fqx "$newsum  $traffic" "$ledger"
if [ -f "$cfg/endpoints.json" ]; then cp -p "$cfg/endpoints.json" backups/endpoints; fi
if [ -f "$cfg/release.sha256" ]; then cp -p "$cfg/release.sha256" backups/release; fi
publish(){
    tmp=$(mktemp "${2%/*}/.media.XXXXXX"); cp "$1" "$tmp"; chmod "$3" "$tmp"; mv -f "$tmp" "$2"
}
gate=
restore(){
    rc=$?; trap - EXIT HUP INT TERM
    if [ "$rc" != 0 ]; then
        if [ -x "$svc" ]; then "$svc" stop || :; "$svc" disable || :; fi
        while read -r key dest mode old earlier; do
            if [ -f "backups/$key" ]; then publish "backups/$key" "$dest" "$mode"; elif cmp -s "$key" "$dest"; then rm -f "$dest"; fi
        done <targets
        publish backups/traffic-manifest "$ledger" 0644
        if [ -f backups/endpoints ]; then publish backups/endpoints "$cfg/endpoints.json" 0644; else rm -f "$cfg/endpoints.json"; fi
        if [ -f backups/release ]; then publish backups/release "$cfg/release.sha256" 0600; else rm -f "$cfg/release.sha256"; fi
        if [ "$previous" = 1 ]; then [ "$was_enabled" = 0 ] || "$svc" enable; [ "$was_on" = 0 ] || "$svc" start; fi
        /etc/init.d/rpcd reload || :
    fi
    if [ -n "$gate" ]; then rm -f "$gate/guest.sock" "$gate/nearby.sock"; rmdir "$gate"; fi
    rm -rf "$d";exit "$rc"
}
# Leave established uploads, playback and downloads on the old worker until
# its public and LAN sockets are idle. Fence new connects before the final
# check, then let the new worker create fresh sockets at the normal paths.
if [ "$was_on" = 1 ]; then
    sockdir=/var/run/devnet-media
    connected() {
        awk -v a="$sockdir/guest.sock" -v b="$sockdir/nearby.sock" '($8==a || $8==b) && $6!="01" {busy=1} END{exit !busy}' /proc/net/unix
    }
    if connected; then echo 'Media connections are in use; retry when idle.' >&2; exit 75; fi
    gate=$(mktemp -d "$sockdir/.upgrade.XXXXXX")
    unfence() {
        rc=$?; trap - EXIT HUP INT TERM
        for scope in guest nearby; do
            if [ -S "$gate/$scope.sock" ]; then mv "$gate/$scope.sock" "$sockdir/$scope.sock"; fi
        done
        rmdir "$gate"; rm -rf "$d"; exit "$rc"
    }
    trap unfence EXIT; trap 'exit 1' HUP INT TERM
    for scope in guest nearby; do test -S "$sockdir/$scope.sock"; mv "$sockdir/$scope.sock" "$gate/$scope.sock"; done
    if connected; then echo 'Media connection arrived; retry when idle.' >&2; exit 75; fi
fi
trap restore EXIT; trap 'exit 1' HUP INT TERM
mkdir -p "$cfg/passes"; chown root:wilko-smb "$cfg" "$cfg/passes"; chmod 0750 "$cfg" "$cfg/passes"
while read -r key dest mode old earlier; do publish "$key" "$dest" "$mode"; done <targets
# All pass records stay root-writable. Only the guest worker's group can read them.
publish endpoints "$cfg/endpoints.json" 0644
awk -v dest="$traffic" -v sum="$(sha256sum "$traffic" | cut -d' ' -f1)" '$2==dest {print sum "  " dest;next}{print}' backups/traffic-manifest >traffic-new
publish traffic-new "$ledger" 0644
publish release "$cfg/release.sha256" 0600
rm -f /tmp/luci-indexcache.*.json
/etc/init.d/rpcd reload
"$svc" enable
"$svc" restart
for i in $(seq 1 16); do
    if [ -S /var/run/devnet-media/guest.sock ] && [ -S /var/run/devnet-media/nearby.sock ] && ubus -t 3 call devnet.files state | jsonfilter -e @.ok | grep -Fxq true; then break; fi
    sleep 1
done
"$svc" running; "$svc" enabled
test -S /var/run/devnet-media/guest.sock && test -S /var/run/devnet-media/nearby.sock
ubus call devnet.files browse '{"library":"WILKO","folder":"","skip":0}' | jsonfilter -e @.ok | grep -Fxq true
sha256sum -cs "$cfg/release.sha256"
echo 'Media hub installed; Files RPC and sockets verified.'
"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enable-funnel", action="store_true", help="publish only the guest Unix socket on HTTPS port 10000")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        ssh = TRANSPORT["pinned_ssh"](Path(tmp))
        def remote(cmd, data=None):
            return sp.check_output(ssh + ['set -eu; test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800; ' + cmd], input=data)
        node = json.loads(remote("tailscale status --json"))["Self"]
        dns = node["DNSName"].rstrip(".")
        if not re.fullmatch(r"[A-Za-z0-9.-]+\.ts\.net", dns):
            raise ValueError("Missing router tailnet DNS name")
        ts = next(str(ipaddress.IPv4Address(x)) for x in node["TailscaleIPs"] if ":" not in x)
        lan = ipaddress.IPv4Interface(remote("ip -4 -o addr show dev br-lan scope global | awk 'NR==1{print $4}'").decode().strip()).ip
        files = {}; targets = []; released = []
        with tarfile.open(HERE.parent / "build/devnet-router-arm64.tar.gz") as bundle:
            for i, (name, dest) in enumerate(DEST.items()):
                src = "media/launcher" if name == "media/cgi" else name
                member = src if src.startswith("bin/") else "Scripts/Dashboard/" + src
                blob = bundle.extractfile(member).read()
                if not src.startswith("bin/") and blob != (HERE / "Dashboard" / src).read_bytes():
                    raise ValueError("Rebuild the bundle before deploying " + name)
                key = "asset-" + str(i); files[key] = blob
                mode = "0755" if src in ("media/publish-apk.sh", "media/service", "media/launcher", "bin/devnet-media") else "0644"
                targets.append(f"{key} {dest} {mode} {BASE.get(name, '-')} {BEFORE_USB_METER.get(name, '-')}\n")
                released.append(hashlib.sha256(blob).hexdigest() + "  " + dest + "\n")
        files["targets"] = "".join(targets).encode()
        files["release"] = "".join(released).encode()
        files["endpoints"] = json.dumps({"Local":f"https://{lan}:9443/", "LocalAdmin":f"https://{lan}/smartwan/", "Public":f"https://{dns}:10000/", "Admin":f"https://{ts}:8443/smartwan/"}).encode()
        files["payload.sha"] = "".join(hashlib.sha256(v).hexdigest()+"  "+k+"\n" for k,v in files.items()).encode()
        packet = io.BytesIO()
        with tarfile.open(fileobj=packet, mode="w") as t:
            for k,v in files.items():
                entry=tarfile.TarInfo(k);entry.mode=0o600;entry.size=len(v);t.addfile(entry, io.BytesIO(v))
        data=packet.getvalue()
        print(remote(INSTALL.replace("BUNDLE",hashlib.sha256(data).hexdigest()),data).decode().strip())
        if args.enable_funnel:
            status=json.loads(remote("tailscale funnel status --json"))
            dest="unix:/var/run/devnet-media/guest.sock"
            owner=dns+":10000"
            if status.get("TCP",{}).get("10000") and status.get("Web",{}).get(owner,{}).get("Handlers",{}).get("/",{}).get("Proxy")!=dest:
                raise ValueError("Port 10000 already has another handler")
            print(remote("tailscale funnel --bg --https=10000 "+dest).decode().strip())

if __name__=="__main__":
    main()
