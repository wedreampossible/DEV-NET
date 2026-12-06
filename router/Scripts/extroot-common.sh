# Shared router-side guards for the proposed GL-AXT1800 migration.
# Callers run with set -eu. All probes are read-only.
TARGET=/dev/mmcblk0p2
TARGET_UUID=3907d375-a57b-4b1c-9eaa-b600c1f13d85
ROLLBACK=/etc/wilko-extroot-rollback
export LC_ALL=C
umask 077

die() { printf 'STOP %s\n' "$*" >&2; exit 1; }
note() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"; }

check_router() {
    [ "$(id -u)" = 0 ] || die "Run on the router as root"
    board=$(ubus call system board) || die "Board query failed"
    for pair in board_name=glinet,gl-axt1800 release.version=25.12.6 \
        release.revision=r33311-981c978eff release.target=qualcommax/ipq60xx; do
        value=$(printf '%s\n' "$board" | jsonfilter -e "@.${pair%%=*}")
        [ "$value" = "${pair#*=}" ] || die "Unexpected ${pair%%=*}"
    done
    [ "$(uname -rm)" = "6.12.112 aarch64" ] || die "Unexpected kernel or architecture"
    [ "$(cat /sys/class/ubi/ubi0_2/name)" = rootfs_data ] || die "Internal UBI volume mismatch"
    # Check other attached storage, including active loop disks. MTD and the
    # squashfs ubiblock device are normal parts of this router's firmware.
    for sysdev in /sys/class/block/*; do
        case "${sysdev##*/}" in
            loop*) [ ! -e "$sysdev/loop/backing_file" ] || die "Attached loop disk";;
            mmcblk0|mmcblk0p[123]|mtdblock[0-9]*|ubiblock0_1) ;;
            *) die "Unexpected block device ${sysdev##*/}";;
        esac
    done
    awk 'NR>1 {bad=1} END {exit (NR!=1 || bad)}' /proc/swaps || die "Unexpected swap state"
    if [ -f /etc/fstab ]; then
        awk '!/^[[:space:]]*(#|$)/ {exit 1}' /etc/fstab || die "Traditional fstab is populated"
    fi
    note "GL-AXT1800, exact release, UBI identity and inactive swap confirmed"
}

# mountinfo includes the filesystem root, device number, type and source.
# Match one whole-filesystem, writable mount at the specified target.
require_mount() {
    awk -v path="$1" -v type="$2" -v src="$3" '
        $5==path {
            n++
            for (i=7;i<=NF;i++) if ($i=="-")
                if ($(i+1)==type && $(i+2)==src && $4=="/" && $6~/(^|,)rw(,|$)/) ok++
        }
        END {exit !(n==1 && ok==1)}' /proc/self/mountinfo || die "Unexpected mount at $1"
}

check_root() {
    require_mount / overlay overlayfs:/overlay
    awk '$5=="/" && $NF~/(^|,)upperdir=\/overlay\/upper(,|$)/ &&
         $NF~/(^|,)workdir=\/overlay\/work(,|$)/ {ok=1} END {exit !ok}' /proc/self/mountinfo ||
        die "Unexpected root overlay directories"
}

check_internal() {
    check_root
    require_mount /overlay ubifs /dev/ubi0_2
    awk '$5 ~ /^\/overlay\// {exit 1}' /proc/self/mountinfo || die "Nested internal overlay mount"
}

# Verify raw signatures independently of block-mount, including before install.
read_hex() { hexdump -v -s "$2" -n "$3" -e '1/1 "%02x"' "$1"; }
check_card() {
    for p in 1 2 3; do
        part=/dev/mmcblk0p$p
        case $p in
            1) sectors=4194304; uuid=04e65c1843da46c391c38e09e1344fc8; off=1036;;
            2) sectors=67108864; uuid=3907d375a57b4b1c9eaab600c1f13d85; off=1128;;
            3) sectors=428437504; uuid=8f5a6e7f30cb45cba3fea4be34ddeb82; off=1128;;
        esac
        [ -b "$part" ] && [ "$(cat "/sys/class/block/mmcblk0p$p/size")" = "$sectors" ] ||
            die "Partition geometry mismatch on $part"
        [ "$(read_hex "$part" "$off" 16)" = "$uuid" ] || die "UUID mismatch on $part"
        if [ "$p" = 1 ]; then
            [ "$(read_hex "$part" 4086 10)" = 53574150535041434532 ] || die "Swap signature mismatch"
        else
            [ "$(read_hex "$part" 1080 2)" = 53ef ] || die "EXT signature mismatch"
            flags=$(read_hex "$part" 1120 1)
            [ "${#flags}" = 2 ] && [ "$((0x$flags & 64))" -ne 0 ] || die "EXT4 extents missing"
        fi
    done
    note "Matched p1, p2 and p3 geometry, signatures and UUIDs"
}

check_partition_unmounted() {
    devno=$(cat "/sys/class/block/mmcblk0p$1/dev")
    awk -v d="$devno" '$3==d {exit 1}' /proc/self/mountinfo || die "p$1 already mounted"
}

check_card_unmounted() {
    for partition in 1 2 3; do check_partition_unmounted "$partition"; done
}

check_clean_uci() {
    [ ! -s /tmp/.uci/fstab ] || die "Pending fstab edits"
    [ ! -L /etc/config/fstab ] || die "Unexpected fstab symlink"
    if [ -f /etc/config/fstab ]; then
        pending=$(uci -q changes fstab) || die "Cannot check pending fstab edits"
        [ -z "$pending" ] || die "Pending fstab edits"
    fi
}

check_passive_fstab() {
    check_clean_uci
    [ -e /etc/config/fstab ] || return 0
    [ -f /etc/config/fstab ] || die "Unexpected fstab type"
    cfg=$(uci -q show fstab) || die "Cannot parse fstab"
    sections=$(printf '%s\n' "$cfg" | awk -F= '$1~/^fstab\.[^.]+$/ {print $1}')
    for section in $sections; do
        case "$(uci get "$section")" in
            global)
                for opt in anon_mount anon_swap; do
                    value=$(uci -q get "$section.$opt" || :)
                    case "$value" in ''|0) ;; *) die "Anonymous mount or swap enabled";; esac
                done;;
            mount|swap)
                [ "$(uci -q get "$section.enabled")" = 0 ] || die "Active or ambiguous fstab entry";;
            *) die "Unknown fstab section";;
        esac
    done
}
