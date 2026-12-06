#!/bin/sh
# Streamed over SSH. Reads only existing kernel interfaces, mount views and records.
set -eu
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
board=$(ubus call system board)
for expected in board_name=glinet,gl-axt1800 release.version=25.12.6 \
    release.target=qualcommax/ipq60xx release.revision=r33311-981c978eff; do
    field=${expected%%=*}
    actual=$(printf '%s\n' "$board" | jsonfilter -e "@.$field")
    [ "$actual" = "${expected#*=}" ] || { echo "Unexpected $field" >&2; exit 1; }
done
[ "$(uname -rm)" = '6.12.112 aarch64' ] || exit 1
boot=$(cat /proc/sys/kernel/random/boot_id)
printf 'BOARD glinet,gl-axt1800\nBOOT %s\n' "$boot"
date -u
cat /proc/uptime
awk '$1=="btime"' /proc/stat
mounts=$(cat /proc/self/mountinfo)
printf '\nMOUNTS (root, overlay, rwm, rom, MMC and UBI)\n'
printf '%s\n' "$mounts" | awk '$5=="/" || $5=="/overlay" || $5=="/rom" || $5=="/rwm" ||
    $3~/^179:/ || / - (ubifs|ext4|overlay) / || /\/dev\/mmcblk/'
printf '\nSWAP\n'
cat /proc/swaps
printf '\nUBI\n'
ls -ldn /dev/ubi0_2 || :
for attr in name dev; do cat "/sys/class/ubi/ubi0_2/$attr" || :; done
printf '\nCARD IDENTITIES\n'
for n in 1 2 3; do
    part=mmcblk0p$n
    sys=/sys/class/block/$part
    if [ ! -b "/dev/$part" ] || [ -L "/dev/$part" ]; then echo "$part unavailable"; continue; fi
    printf '%s sysfs=%s dev=%s sectors=%s start=%s\n' "$part" "$(readlink -f "$sys")" \
        "$(cat "$sys/dev")" "$(cat "$sys/size")" "$(cat "$sys/start")"
    block info "/dev/$part" || echo "$part block probe unavailable"
    offset=1128
    if [ "$n" = 1 ]; then offset=1036; fi
    printf 'UUID header (hex) '
    hexdump -v -s "$offset" -n 16 -e '1/1 "%02x"' "/dev/$part" || echo 'unavailable'
    echo
done
printf '\nCAPACITY KiB, mounted filesystems only\n'
printf '%s\n' "$mounts" | awk '$5=="/" || $5=="/overlay" || $5=="/rwm" || $5=="/rom" ||
    $3~/^179:/ || / - ubifs / {if (!seen[$5]++) print $5}' |
while IFS= read -r escaped; do
    target=$(printf '%b' "$escaped")
    df -Pk "$target" || echo "capacity unavailable for $escaped"
done

plain_file() { [ -f "$1" ] && [ "$(readlink -f "$1")" = "$1" ]; }
digest() { local v; v=$(sha256sum "$1") || return 1; printf '%s\n' "${v%% *}"; }
policy() {
    local file=$1 parsed
    if ! plain_file "$file"; then echo "Missing or redirected: $file"; return; fi
    echo "Policy $file SHA256 $(digest "$file")"
    parsed=$(uci -s -N export "$file") || { echo "Unable to parse $file"; return; }
    # Print only storage policy fields. Full mount options can contain credentials.
    printf '%s\n' "$parsed" | awk '$1=="config" || ($1=="option" && $2~/^(enabled|uuid|device|target|anon_mount|anon_swap|auto_mount|auto_swap|check_fs|delay_root|fstype)$/)'
}
records() {
    local tree=$1 dir f stored actual active baseline before network
    policy "$tree/etc/config/fstab"
    for dir in "$tree/etc/wilko-extroot-rollback" "$tree/etc/wilko-extroot-rollback/round-006"; do
        if [ ! -d "$dir" ] || [ "$(readlink -f "$dir")" != "$dir" ]; then
            echo "Absent or redirected directory $dir"; continue
        fi
        ls -land "$dir"
        ls -lan "$dir"
        for f in fstab.before fstab.before.sha256 fstab.staged.sha256 network.sha256; do
            if plain_file "$dir/$f"; then sha256sum "$dir/$f"; else echo "Missing or redirected $dir/$f"; fi
        done
        for f in fstab.before.sha256 fstab.staged.sha256; do
            if plain_file "$dir/$f"; then
                stored=$(awk 'NR==1 && length($0)==64 && $0 !~ /[^0-9a-f]/ {v=$0}
                    END {if(NR!=1 || !v) exit 1; print v}' "$dir/$f") || stored=malformed
                echo "Recorded $dir/$f $stored"
            fi
        done
        if plain_file "$dir/network.sha256" && [ -n "$network_now" ]; then
            # Only fixed, local configuration files are hashed. Never execute paths from a record.
            network=$(digest "$dir/network.sha256") || network=unavailable
            if [ "$network" = "$network_now" ]; then echo 'Network record matches live configuration'
            else echo 'Network record differs from live configuration'; fi
        fi
    done
}
printf '\nEFFECTIVE POLICY AND ROLLBACK\n'
named=$(uci -s -N export fstab) && literal=$(uci -s -N export /etc/config/fstab) &&
    { if [ "$named" = "$literal" ]; then echo 'Named and serialized UCI agree'; else echo 'Named and serialized UCI differ'; fi
      printf '%s\n' "$named" | awk '$1=="config" || ($1=="option" && $2~/^(enabled|uuid|device|target|anon_mount|anon_swap|auto_mount|auto_swap|check_fs|delay_root|fstype)$/)'; } ||
    echo 'Effective or serialized UCI unavailable'
if changes=$(uci -q changes fstab); then
    if [ -n "$changes" ]; then echo 'Pending fstab changes present'; else echo 'No pending fstab changes'; fi
else echo 'Pending fstab changes unavailable'; fi
network_now=
if network_lines=$(sha256sum /etc/config/network /etc/config/wireless /etc/config/firewall /etc/config/dhcp); then
    network_now=$(printf '%s\n' "$network_lines" | sha256sum)
    network_now=${network_now%% *}
fi
records ''
# Inspect additional policy/rollback copies only through already-mounted whole filesystem roots.
printf '%s\n' "$mounts" | awk '$4=="/" && ($5=="/overlay" || $5=="/rwm" || $3=="179:2") {if(!seen[$5]++) print $5}' |
while IFS= read -r escaped; do
    target=$(printf '%b' "$escaped")
    records "$target/upper"
done
printf '\nBOOT AND STORAGE EVENTS\n'
filter_log() {
    awk 'NR==1 {print "First retained line: " substr($0,1,160)} {
        msg=tolower($0)
        if(msg~/(mmc|sdhci|ubi[0-9:]|ubifs|ext4|overlayfs|overlay |mount_root|extroot|rootfs_data|jffs2|nand|mtd|i\/o error|blk_update_request|buffer i\/o|uncorrectable|ecc error|read-only file system|watchdog.*(reset|reboot)|reset reason|recovery needed|journal recover)/) print
    } END {print "Retained lines: " NR}'
}
if ring=$(dmesg); then printf '%s\n' "$ring" | filter_log; else echo 'dmesg unavailable'; fi
if events=$(logread); then printf '%s\n' "$events" | filter_log; else echo 'logread unavailable'; fi
[ "$(cat /proc/sys/kernel/random/boot_id)" = "$boot" ] || { echo 'Boot changed during collection'; exit 1; }
[ "$(cat /proc/self/mountinfo)" = "$mounts" ] || { echo 'Mount table changed during collection'; exit 1; }
echo 'END same-boot state inspection'
