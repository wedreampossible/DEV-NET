#!/bin/sh
# Default: verify a separately approved card-absent internal boot.
# Restoration writes only the internal boot policy and needs explicit approval.
# Use --restore-staged-fstab with the card present and fully unmounted, after
# staging has stopped and while the internal UBIFS still backs /overlay.
set -eu
. "$(dirname "$0")/extroot-common.sh"
mode=${1:---check}
[ "$#" -le 1 ] || die "Pass one recovery mode"
case "$mode" in
    --check|--restore-fstab|--restore-staged-fstab) ;;
    *) die "Expected --check, --restore-fstab or --restore-staged-fstab";;
esac
check_recovery_mounts() {
    check_router
    check_internal
    if [ "$mode" = --restore-staged-fstab ]; then
        check_card
        check_card_unmounted
    else
        [ ! -e /sys/class/block/mmcblk0 ] && [ ! -e /dev/mmcblk0 ] || die "Card still present"
    fi
    check_clean_uci
}
check_recovery_mounts
[ -d "$ROLLBACK" ] && [ ! -L "$ROLLBACK" ] || die "Internal rollback record unavailable"
if [ "$mode" = --check ]; then
    sha256sum -cs "$ROLLBACK/network.sha256" || die "Internal fallback network configuration drift"
    note "Card absent, internal UBIFS active, network files match baseline"
    note "Record wired SSH, LuCI and routed client reachability. Reinsert card only while powered off."
    exit 0
fi
# Only replace the exact active staged file or accept the already-restored state.
# Existing config backups are copied atomically within /etc/config.
backup="$ROLLBACK/fstab.before"
absent="$ROLLBACK/fstab.absent"
live=/etc/config/fstab
if [ -L "$absent" ]; then die "Invalid absent-file marker"; fi
if [ -e "$absent" ]; then
    [ -f "$absent" ] && [ ! -L "$absent" ] && [ ! -s "$absent" ] &&
        [ ! -e "$backup" ] && [ ! -L "$backup" ] || die "Invalid absent-file marker"
    if [ ! -e "$live" ]; then note "Original absent-file state already restored"; exit 0; fi
else
    [ -f "$backup" ] && [ ! -L "$backup" ] || die "Missing fstab backup"
    saved=$(sha256sum "$backup")
    [ "${saved%% *}" = "$(cat "$ROLLBACK/fstab.before.sha256")" ] || die "Backup digest mismatch"
    if cmp -s "$backup" "$live"; then note "Original fstab already restored"; exit 0; fi
fi
[ -f "$ROLLBACK/fstab.staged.sha256" ] && [ ! -L "$ROLLBACK/fstab.staged.sha256" ] ||
    die "Missing staged digest; inspect the internal policy before recovery"
expected=$(cat "$ROLLBACK/fstab.staged.sha256")
check_staged_live() {
    check_recovery_mounts
    [ -f "$live" ] || die "Staged fstab unavailable"
    current=$(sha256sum "$live")
    [ "${current%% *}" = "$expected" ] || die "Internal fstab has changed since staging"
}
check_staged_live
if [ -e "$absent" ]; then
    rm "$live"
else
    temp=$(mktemp /etc/config/.fstab.rollback.XXXXXX)
    trap 'rm -f "$temp"' EXIT
    rsync -aAX --numeric-ids "$backup" "$temp"
    cmp -s "$backup" "$temp" || die "Backup copy mismatch"
    check_staged_live
    mv -f "$temp" "$live"
fi
sync
if [ -e "$absent" ]; then
    [ ! -e "$live" ] && [ ! -L "$live" ] || die "Internal fstab absence check failed"
else
    cmp -s "$backup" "$live" || die "Restored fstab readback failed"
fi
check_passive_fstab
note "Restored pre-stage internal fstab. Recovery record retained."
