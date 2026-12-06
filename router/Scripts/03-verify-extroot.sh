#!/bin/sh
# Read-only router-side acceptance after an approved card-present boot.
set -eu
. "$(dirname "$0")/extroot-common.sh"
[ "$#" = 0 ] || die "Expected no arguments"
check_router
check_card
check_root
require_mount /overlay ext4 "$TARGET"
check_partition_unmounted 1
check_partition_unmounted 3
devno=$(cat /sys/class/block/mmcblk0p2/dev)
awk -v d="$devno" '$3==d {n++; if ($5!="/overlay") bad=1} END{exit !(n==1 && !bad)}' \
    /proc/self/mountinfo || die "Unexpected p2 mount topology"
capacity=$(df -Pk / | awk 'END {print $2}')
[ "$capacity" -ge 30000000 ] && [ "$capacity" -le 33554432 ] || die "Unexpected root capacity in KiB"
note "External UUID $TARGET_UUID backs /overlay. Root capacity is $capacity KiB"
# A mount at /rwm depends on block's UBIFS support on this build.
# Report a failure to the operator if the configured mount did not materialize.
require_mount /rwm ubifs /dev/ubi0_2
check_clean_uci
# Use the record retained on the internal UBIFS as the independent baseline.
internal_record="/rwm/upper$ROLLBACK"
for record in network.sha256 fstab.staged.sha256; do
    cmp -s "$internal_record/$record" "$ROLLBACK/$record" || die "Rollback record differs across overlays"
done
sha256sum -cs "$internal_record/network.sha256" || die "Network/DHCP/firewall/wireless configuration drift"
expected=$(cat "$internal_record/fstab.staged.sha256")
for path in /etc/config/fstab /rwm/upper/etc/config/fstab; do
    [ -f "$path" ] && [ ! -L "$path" ] || die "Expected regular fstab file missing"
    sum=$(sha256sum "$path")
    [ "${sum%% *}" = "$expected" ] || die "Staged fstab mismatch"
done
ip -4 -o addr show dev br-lan | awk '$4=="192.168.1.1/24" {ok=1} END{exit !ok}' ||
    die "Expected wired management address missing"
ip -4 route get 1.1.1.1 | awk '$0~/via 192\.168\.0\.1 dev phy0-sta0 / {ok=1} END{exit !ok}' ||
    die "Wi-Fi uplink route mismatch"
[ "$(cat /proc/sys/net/ipv4/ip_forward)" = 1 ] || die "IPv4 forwarding disabled"
ping -c 2 -W 3 1.1.1.1 >/dev/null || die "Router IPv4 reachability failed"
nslookup openwrt.org >/dev/null 2>&1 || die "Router DNS resolution failed"
apk --network=no --logfile=no info -e block-mount rsync >/dev/null || die "APK database check failed"
[ -x /www/cgi-bin/luci ] || die "LuCI endpoint missing"
messages=$(dmesg) || die "Cannot read kernel ring"
case "$messages" in *mmcblk0*) ;; *) die "Boot-time MMC messages unavailable";; esac
# Report severity without copying kernel messages or device identifiers.
if printf '%s\n' "$messages" | awk '
    {line=tolower($0)}
    line~/(mmc|sdhci|ext4|ubifs|overlayfs|extroot|blk_update_request|buffer i\/o)/ &&
    line~/(error|fail|timeout|timed out|corrupt|abort|i\/o error)/ {bad=1}
    END{exit !bad}'; then
    die "Storage diagnostic in kernel ring requires operator review"
fi
note "Router-side checks passed. Record workstation LuCI access and LAN-client forwarding separately."
