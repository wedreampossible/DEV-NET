#!/usr/bin/env python3
"""Apply the reviewed tether TTL include to the confirmed router over wired SSH."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import runpy
import sys

here = Path(__file__).resolve().parent
transport = runpy.run_path(str(here / 'smb-deploy-wired.py'))
payload = (here / 'SmartWAN/tether-ttl.nft').read_bytes()
install = r"""
set -eu
umask 077
test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800
test -f /usr/libexec/wilko-smartwan/confirmed
awk '$3=="179:2" && $5=="/overlay" && $6~/^rw,/ && $(NF-2)=="ext4" {ok++} END{exit !(ok==1)}' /proc/self/mountinfo
test "$(cat /sys/class/net/usb0/device/../product)" = 'OnePlus 15'
test "$(cat /sys/class/net/usb0/device/../idVendor)" = 22d9
grep -q '^BEGIN balanced ' /var/run/wilko-balance/current
exec 9>/var/lock/wilko-tether-ttl.lock
flock -x 9
target=/etc/nftables.d/41-wilko-tether-ttl.nft
chain=wilko_tether_ttl
test ! -L "$target"
stage=$(mktemp /etc/nftables.d/.tether-ttl.XXXXXX)
work=$(mktemp -d /tmp/tether-ttl.XXXXXX)
disk=0
live=0
committed=0
cleanup() {
    if [ "$committed" = 0 ]; then
        if [ "$disk" = 1 ] && [ -f "$target" ] && cmp -s "$target" "$stage"; then rm -f "$target"; fi
        if [ "$live" = 1 ]; then
            nft -f - <<'NFT' || :
flush chain inet fw4 wilko_tether_ttl
delete chain inet fw4 wilko_tether_ttl
NFT
        fi
    fi
    rm -f "$stage"
    rm -rf "$work"
}
trap cleanup EXIT
cat > "$stage"
echo 'PAYLOAD_SHA  '"$stage" | sha256sum -cs -
chmod 0644 "$stage"
{ echo 'table inet fw4 {'; cat "$stage"; echo '}'; } > "$work/live.nft"
# Refuse unowned or partly installed state. Repeating a completed install is safe.
if [ -e "$target" ] || nft list chain inet fw4 "$chain" > /dev/null 2>&1; then
    cmp -s "$target" "$stage" || exit 2
    actual=$(nft -sny list chain inet fw4 "$chain")
    [ "$(printf '%s\n' "$actual" | grep -c 'oifname')" = 1 ]
    printf '%s\n' "$actual" | grep -Fq 'oifname "usb0" meta nfproto 2 counter ip ttl set 64'
    fw4 check
    echo 'Existing tether TTL installation verified.'
    exit
fi
nft -c -f "$work/live.nft"
# Hard-link publication refuses an occupied path and publishes the complete file.
ln "$stage" "$target"
disk=1
fw4 check
fw4 print > "$work/compiled.nft"
grep -Fq '/etc/nftables.d/*.nft' "$work/compiled.nft"
# Activate only this new chain without reloading routes or other firewall rules.
nft -f "$work/live.nft"
live=1
nft -ny list chain inet fw4 "$chain" > "$work/active"
grep -Fq 'oifname "usb0" meta nfproto 2 counter packets ' "$work/active"
grep -Fq 'ip ttl set 64' "$work/active"
cmp -s "$target" "$stage"
committed=1
cat "$work/active"
sha256sum "$target"
echo 'Persistent fw4 configuration validated and tether-only rule active.'
"""
def main():
    with TemporaryDirectory() as tmp:
        ssh = transport['pinned_ssh'](Path(tmp))
        script = install.replace('PAYLOAD_SHA',sha256(payload).hexdigest())
        result = transport['run_step'](ssh,script,payload)
        sys.stdout.buffer.write(result.stdout)
        return result.returncode

if __name__ == '__main__':
    sys.exit(main())
