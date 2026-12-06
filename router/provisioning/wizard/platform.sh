# Immutable hardware selector for Slate AX.
platform_check() {
    [ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ] || die "This firmware requires a GL-AXT1800."
}
select_card() {
    disk=; cid=
    for entry in /sys/class/block/mmcblk*; do
        [ -f "$entry/device/type" ] && [ "$(cat "$entry/device/type")" = SD ] || continue
        [ ! -f "$entry/partition" ] || continue
        [ -z "$disk" ] || die "More than one SD card detected."
        disk=/dev/${entry##*/}; cid=$(cat "$entry/device/cid")
    done
    [ -n "$disk" ] || return 1
    partition1=${disk}p1; partition2=${disk}p2
}
internal_boot() {
    awk '$5=="/overlay" && $(NF-2)=="ubifs" && $(NF-1) ~ /ubi/ {ok=1} END {exit !ok}' /proc/self/mountinfo
}
