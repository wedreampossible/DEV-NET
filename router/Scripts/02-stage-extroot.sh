#!/bin/sh
# PROPOSED. Run on the router from a private directory alongside extroot-common.sh.
# Requires an exclusive maintenance window. Capture stdout/stderr on wilko-pc.
set -eu
umask 077
. "$(dirname "$0")/extroot-common.sh"
[ "$#" -eq 1 ] && [ "$1" = --stage ] || die "Usage: sh 02-stage-extroot.sh --stage"

check_router
check_internal
check_card
check_card_unmounted
check_passive_fstab

for tool in block rsync uci ucode ln e2fsck cmp sha256sum mktemp; do
    command -v "$tool" >/dev/null || die "Missing $tool"
done
links=$(dirname "$0")/extroot-links.uc
[ -r "$links" ] || die "Missing link topology helper"
ucode "$links" inspect /overlay
[ "$(cat /sys/class/ubi/ubi0_2/name)" = rootfs_data ] || die "Unexpected internal UBI name"
# The release's single-device form rejects some UBI character majors. The
# full probe follows the same enumeration path as block mount and extroot.
probed=$(block info) || die "Storage enumeration failed"
printf '%s\n' "$probed" | awk -v dev="$TARGET:" -v uuid="$TARGET_UUID" '
    $1=="/dev/ubi0_2:" && / TYPE="ubifs"/ {internal++}
    index($0, "UUID=\"" uuid "\"") {matches++; if ($1==dev && / TYPE="ext4"/) target++}
    END {exit !(internal==1 && matches==1 && target==1)}' ||
    die "block-mount must resolve both the internal UBIFS and the unique p2 EXT4 UUID"
unset probed
for dir in /overlay/upper /overlay/upper/etc /overlay/upper/etc/config /overlay/work /etc/config; do
    [ -d "$dir" ] && [ ! -L "$dir" ] || die "Unexpected directory layout at $dir"
done
[ ! -e /rwm ] || { [ -d /rwm ] && [ -z "$(ls -A /rwm)" ]; } || die "/rwm is occupied"
[ ! -L /rwm ] || die "Unexpected /rwm symlink"
awk '$2=="/rwm" || index($2,"/overlay/")==1 {bad=1} END {exit bad}' /proc/mounts ||
    die "Nested or conflicting internal mount"
# A live workdir can contain overlayfs indexes that reference the original upper.
# This device uses only the kernel's empty work/work scratch directory.
check_workdir() {
    [ ! -e /overlay/lost+found ] && [ ! -L /overlay/lost+found ] ||
        die "Source contains the reserved lost+found path"
    [ "$(ls -A /overlay/work)" = work ] && [ -d /overlay/work/work ] &&
        [ ! -L /overlay/work/work ] && [ -z "$(ls -A /overlay/work/work)" ] ||
        die "Active overlay workdir needs offline migration"
    for feature in index metacopy nfs_export; do
        [ "$(cat "/sys/module/overlay/parameters/$feature")" = N ] ||
            die "Unexpected OverlayFS feature: $feature"
    done
}
check_workdir

rollback=/etc/wilko-extroot-rollback
[ ! -e "$rollback" ] && [ ! -L "$rollback" ] || die "Prior stage record exists; inspect before retry"
[ ! -L /etc/config/fstab ] || die "Unexpected fstab symlink"
backing_fstab=/overlay/upper/etc/config/fstab
[ -f /etc/config/fstab ] && [ -f "$backing_fstab" ] && [ ! -L "$backing_fstab" ] ||
    die "Phase 01 upper fstab is missing or has an unexpected type"
# Fail before persistent writes if this rsync build cannot handle all requested
# options. The real transfer and comparison also check filesystem support.
tmp=$(mktemp -d /tmp/wilko-stage.XXXXXX)
mnt=$tmp/p2
mounting=0
publish_tmp=
cleanup() {
    rc=$?
    trap - EXIT HUP INT TERM
    if [ "$mounting" = 1 ] && awk -v p="$mnt" '$2==p {found=1} END {exit !found}' /proc/mounts; then
        expect_mounted either
        if ! umount "$mnt"; then
            note "ERROR: p2 remains mounted at $mnt; stop and inspect"
            exit 1
        fi
    fi
    [ -z "$publish_tmp" ] || rm -f "$publish_tmp"
    # Never recurse into the mountpoint, even if namespace or storage changed.
    rmdir "$mnt" 2>/dev/null || :
    rm -f "$tmp/differences" "$tmp/pairs" "$tmp/policy"
    rm -rf "$tmp/config" "$tmp/deltas" "$tmp/probe-src" "$tmp/probe-dst"
    rmdir "$tmp" || note "Temporary path needs inspection: $tmp"
    if [ "$rc" -ne 0 ]; then note "Stage failed. Keep card and rollback artifacts for review. Hold reboot."; fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
mkdir "$mnt" "$tmp/config" "$tmp/deltas" "$tmp/probe-src" "$tmp/probe-dst"
rsync -naAX --numeric-ids "$tmp/probe-src/" "$tmp/probe-dst/"
note "Testing p2 offline with e2fsck -fn"
e2fsck -fn "$TARGET" || die "p2 failed offline check"

expect_mounted() {
    devno=$(cat /sys/class/block/mmcblk0p2/dev)
    awk -v dev="$devno" -v src="$TARGET" -v p="$mnt" -v mode="$1" '
        index($5,p "/")==1 || ($3==dev && $5!=p) {bad=1}
        $5==p {
            n++
            for (i=7;i<=NF;i++) if ($i=="-" && $3==dev && $4=="/" &&
                $(i+1)=="ext4" && $(i+2)==src &&
                (mode=="either" || index("," $6 ",", "," mode ","))) ok++
        }
        END {exit !(n==1 && ok==1 && !bad)}' /proc/self/mountinfo ||
        die "Unexpected staging mount; hold reboot and inspect mountinfo"
}
expect_empty() {
    for entry in "$mnt"/* "$mnt"/.[!.]* "$mnt"/..?*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        if [ "$entry" = "$mnt/lost+found" ] && [ ! -L "$entry" ] && [ -d "$entry" ] &&
           [ -z "$(ls -A "$entry")" ]; then continue; fi
        die "p2 contains unexpected data. Review contents before migration"
    done
}
mount_p2() {
    check_card
    check_card_unmounted
    mounting=1
    mount -t ext4 -o "$1" "$TARGET" "$mnt"
    expect_mounted "$2"
}
unmount_p2() {
    expect_mounted either
    umount "$mnt"
    mounting=0
}
mount_p2 ro,noload ro
expect_empty
unmount_p2

# Work on a private UCI config until the target is synchronized and unmounted.
# Persist the old config and digests before making the new one boot-visible.
# Require the regular fstab visible at /etc to have the same attributes as its
# backing inode. A hidden backing-only attribute needs separate review.
rsync -naAXci --numeric-ids "$backing_fstab" /etc/config/fstab > "$tmp/differences"
[ ! -s "$tmp/differences" ] || die "Unexpected backing-only fstab metadata"
mkdir "$rollback"
rsync -aAX --numeric-ids /etc/config/fstab "$rollback/fstab.before"
cp -p /etc/config/fstab "$tmp/config/fstab"
prior=$(sha256sum "$rollback/fstab.before")
printf '%s\n' "${prior%% *}" > "$rollback/fstab.before.sha256"
sha256sum /etc/config/network /etc/config/wireless /etc/config/firewall /etc/config/dhcp > "$rollback/network.sha256"
cfg() { uci -c "$tmp/config" -P "$tmp/deltas" "$@"; }
for section in wilko_extroot wilko_rwm; do
    if cfg -q get "fstab.$section" >/dev/null; then die "Existing reserved section $section"; fi
done
if cfg -q get 'fstab.@global[1]' >/dev/null; then die "Multiple global fstab sections"; fi
if ! cfg -q get 'fstab.@global[0]' >/dev/null; then cfg add fstab global >/dev/null; fi
for key in anon_mount anon_swap auto_mount auto_swap; do cfg set "fstab.@global[0].$key=0"; done
cfg set 'fstab.@global[0].delay_root=5'
cfg set 'fstab.@global[0].check_fs=0'
cfg set fstab.wilko_extroot=mount
cfg set "fstab.wilko_extroot.uuid=$TARGET_UUID"
cfg set fstab.wilko_extroot.target=/overlay
cfg set fstab.wilko_extroot.enabled=1
cfg set fstab.wilko_rwm=mount
cfg set fstab.wilko_rwm.device=/dev/ubi0_2
cfg set fstab.wilko_rwm.target=/rwm
cfg set fstab.wilko_rwm.enabled=1
cfg commit fstab
[ "$(cfg get fstab.wilko_extroot.uuid)" = "$TARGET_UUID" ] || die "Candidate fstab verification failed"
# Give the new UCI bytes the verified original ownership, permissions and attrs.
rsync -aAX --numeric-ids "$rollback/fstab.before" "$tmp/policy"
cat "$tmp/config/fstab" > "$tmp/policy"
cmp "$tmp/config/fstab" "$tmp/policy"
new_digest=$(sha256sum "$tmp/policy")
printf '%s\n' "${new_digest%% *}" > "$rollback/fstab.staged.sha256"
sync

# Copy the backing tree, including .fs_state, device whiteouts, hard links,
# ACLs and trusted xattrs. Start with an empty kernel scratch workdir on p2.
# --delete is only ever used in dry-run verification to detect extra files.
copy_overlay() {
    rsync -aAXx --numeric-ids --exclude=/lost+found --exclude='/work/*' \
        "$@" /overlay/ "$mnt/"
}
verify_overlay() {
    copy_overlay -nci --delete "$@" > "$tmp/differences"
    [ ! -s "$tmp/differences" ] || die "Overlay checksum or metadata mismatch; hold reboot"
}
stamp_source() {
    ucode "$links" stamp /overlay
}
same_source() {
    current_stamp=$(stamp_source) || die "Source inventory failed"
    [ "$current_stamp" = "$source_stamp" ] || die "Live overlay changed; hold reboot"
}
source_stamp=$(stamp_source) || die "Initial source inventory failed"
[ "${#source_stamp}" -eq 64 ] || die "Invalid source stamp"
mount_p2 rw,noatime rw
expect_empty
note "Copying verified internal overlay to $TARGET ($TARGET_UUID)"
copy_overlay
verify_overlay
# -H misencodes the device number on linked whiteouts in this build. Copy
# independent objects first, then recover verified regular and whiteout links.
ucode "$links" plan /overlay "$mnt" > "$tmp/pairs"
expect_mounted rw
while IFS= read -r -d '' first; do
    IFS= read -r -d '' alias || die "Incomplete link repair plan"
    ln -fT "$mnt/$first" "$mnt/$alias"
    case "$alias" in */*) parent=${alias%/*};; *) parent=.;; esac
    touch -r "/overlay/$parent" "$mnt/$parent"
done < "$tmp/pairs"
ucode "$links" verify /overlay "$mnt"
verify_overlay
same_source
[ ! -L "$mnt/upper/etc/config/fstab" ] || die "Unexpected external fstab symlink"
external_candidate=$(mktemp "$mnt/upper/etc/config/.wilko-fstab.XXXXXX")
rsync -aAXc --numeric-ids "$tmp/policy" "$external_candidate"
mv -f "$external_candidate" "$mnt/upper/etc/config/fstab"
touch -r /overlay/upper/etc/config "$mnt/upper/etc/config"
sync
unmount_p2

# Reopen read-only to verify persistent bytes. The sole intentional difference
# is the externally staged fstab, compared separately against the UCI candidate.
mount_p2 ro,noload ro
verify_overlay --exclude=/upper/etc/config/fstab
ucode "$links" verify /overlay "$mnt"
cmp "$tmp/policy" "$mnt/upper/etc/config/fstab"
rsync -naAXci --numeric-ids "$tmp/policy" "$mnt/upper/etc/config/fstab" > "$tmp/differences"
[ ! -s "$tmp/differences" ] || die "External fstab metadata mismatch"
unmount_p2
check_internal
check_card
check_card_unmounted
check_passive_fstab
sha256sum -c "$rollback/network.sha256"
check_clean_uci
cmp /etc/config/fstab "$rollback/fstab.before" || die "Concurrent fstab modification"
check_router
check_workdir
same_source

# Single rename on internal storage is the activation point for the NEXT boot.
publish_tmp=$(mktemp /etc/config/.wilko-fstab.XXXXXX)
rsync -aAXc --numeric-ids "$tmp/policy" "$publish_tmp"
cmp "$publish_tmp" "$tmp/policy"
mv -f "$publish_tmp" /etc/config/fstab
publish_tmp=
sync
cmp "$tmp/policy" /etc/config/fstab || die "Published bytes differ; hold reboot"
rsync -naAXci --numeric-ids "$tmp/policy" /etc/config/fstab > "$tmp/differences"
[ ! -s "$tmp/differences" ] || die "Published fstab metadata mismatch"
[ "$(uci -q get fstab.wilko_extroot.uuid)" = "$TARGET_UUID" ] || die "Boot policy readback failed; invoke recovery review"
note "Staged and unmounted $TARGET; committed fstab SHA256 ${new_digest%% *}. Internal UBIFS is active. Separate reboot approval required."
