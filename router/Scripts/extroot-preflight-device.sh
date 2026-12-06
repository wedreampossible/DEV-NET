# Read-only body streamed by collect-extroot-preflight.py with the reviewed guards.
topology() {
    awk -v dir="$work" -v mp="$mount_point" '
        $5==dir || (index($5,dir "/")==1 && $5!=mp) {exit 1}' /proc/self/mountinfo || return 1
    awk -v state="$1" -v mp="$mount_point" "$mount_parser" /proc/self/mountinfo
}

check_epoch() {
    [ "$(g_boot)" = "$boot" ] || g_die 'boot ID changed'
    [ "$(topology "$1")" = "$base $2" ] || g_die 'mount topology changed'
    g_board
    g_card "$1"
    g_effective
}

check_records() {
    local tree=$1 record file
    record=$tree/etc/wilko-extroot-rollback
    for file in "$tree/etc" "$tree/etc/config" "$record"; do
        [ -d "$file" ] && [ ! -L "$file" ] || g_die 'policy directory type'
    done
    g_private "$record"
    for file in "$tree/etc/config/fstab" "$record/fstab.before" "$record/fstab.before.sha256" \
        "$record/fstab.staged.sha256" "$record/network.sha256"; do
        [ -f "$file" ] && [ ! -L "$file" ] || g_die 'policy or rollback record type'
    done
    printf '%s  %s\n' "$passive" "$tree/etc/config/fstab" | sha256sum -c - || g_die 'fstab differs from ROUND-006'
    cmp -s "$tree/etc/config/fstab" "$record/fstab.before" || g_die 'backup differs from fstab'
    for file in "$record/fstab.before.sha256" "$record/fstab.staged.sha256"; do
        cmp -s "$work/passive" "$file" || g_die 'rollback checksum differs'
    done
    cmp -s "$work/network" "$record/network.sha256" || g_die 'network checksums differ'
}

finish() {
    rc=$?
    trap - EXIT HUP INT TERM
    set +e
    if [ "$(topology none)" != "$base -" ]; then
        observed=$(topology ro) && [ "${observed% *}" = "$base" ] && [ "$mount_requested" = yes ] &&
            { [ -z "$mount_id" ] || [ "${observed##* }" = "$mount_id" ]; } &&
            umount "$mount_point" || {
                echo "HOLD: inspect actual mounts at $mount_point" >&2
                exit 1
            }
    fi
    [ "$(topology none)" = "$base -" ] || { echo 'HOLD: final mount topology' >&2; exit 1; }
    # Only remove this invocation's named files after proving p2 is unmounted.
    rm -f "$work/links.uc" "$work/network" "$work/passive" "$work/changes" "$work/kernel.before" "$work/kernel.after" || rc=1
    if [ -d "$mount_point" ]; then rmdir "$mount_point" || rc=1; fi
    rmdir "$work" || rc=1
    if [ "$rc" = 0 ]; then
        check_epoch none -
        echo 'PASS: inspected p2 read-only, verified passive policy and rollback records, card unmounted'
    fi
    echo "Remote exit $rc"
    exit "$rc"
}

G_RECOVERY= G_CARD=
g_board
boot=$(g_boot)
echo "GL-AXT1800 boot $boot"
[ "$boot" = 2ac792d7-8867-4522-8032-1ee795b4d81c ] || g_die 'boot differs from ROUND-006'
[ "$(id -u)" = 0 ] && [ "$(readlink -f /tmp)" = /tmp ] || g_die 'unexpected environment'
[ ! -e /tmp/wilko-r009-work ] && [ ! -L /tmp/wilko-r009-work ] || g_die 'reconciliation work area exists'
# Verify /tmp is tmpfs and the card is idle before creating scratch files.
work=/tmp/wilko-preflight-unused
mount_point=$work/p2
initial=$(topology none) || g_die 'initial mount topology'
base=${initial% *}
check_epoch none -
g_packages
echo 'Internal rootfs_data, three expected partitions, UUIDs, and inactive swap verified'
work=$(mktemp -d /tmp/wilko-preflight-XXXXXX) || g_die 'private tmpfs directory'
mount_point=$work/p2
mount_requested=no
mount_id=
trap finish EXIT
trap 'exit 1' HUP INT TERM
g_private "$work"
mkdir -m 700 "$mount_point"
printf '%s' "$link_verifier" > "$work/links.uc"
printf '%s  %s\n' e67984670a18290dbf1963389edf4b549c485690ca7f74b2d91cf683a0a373df "$work/links.uc" | sha256sum -c -
passive=6d9616febd7dfa8361aa5d7370441050f32877b3d17426e9cedac8f39f3ca3a4
printf '%s\n' "$passive" > "$work/passive"
sha256sum /etc/config/network /etc/config/wireless /etc/config/firewall /etc/config/dhcp > "$work/network"
check_records ''
dmesg > "$work/kernel.before"
check_epoch none -
e2fsck -fn /dev/mmcblk0p2 || g_die 'p2 failed offline read-only check'
check_epoch none -
mount_requested=yes
mount -t ext4 -o ro,noload /dev/mmcblk0p2 "$mount_point" || g_die 'read-only p2 mount'
observed=$(topology ro) || g_die 'p2 mount options or identity'
mount_id=${observed##* }
check_epoch ro "$mount_id"
[ -d "$mount_point/upper" ] && [ ! -L "$mount_point/upper" ] || g_die 'p2 upper directory'
check_records "$mount_point/upper"
stamp=$(ucode "$work/links.uc" stamp /overlay)
whiteouts=$(ucode "$work/links.uc" inspect /overlay)
[ "$whiteouts" = 'Linked 0:0 whiteout groups=1 paths=20' ] || g_die 'unexpected whiteout group'
echo "$whiteouts"
rsync -naAXxci --numeric-ids --delete --exclude=/lost+found --exclude='/work/*' \
    --out-format='%i %n' /overlay/ "$mount_point/" > "$work/changes"
cat "$work/changes"
awk '$0!=".d..t...... upper/etc/config/" || NR>1 {exit 1}' "$work/changes" || g_die 'p2 copy differs from baseline'
ucode "$work/links.uc" verify /overlay "$mount_point" || g_die 'link or device topology differs'
after=$(ucode "$work/links.uc" stamp /overlay) || g_die 'final source stamp'
[ "$stamp" = "$after" ] || g_die 'internal files changed during inspection'
check_epoch ro "$mount_id"
umount "$mount_point" || g_die 'p2 unmount'
mount_requested=no
check_epoch none -
dmesg > "$work/kernel.after"
awk 'FILENAME==ARGV[1] {old[++n]=$0; next}
    {++m; if (m<=n && old[m]!=$0) bad=1; msg=tolower($0)
     if (m>n && msg~/(mmc|sdhci|ext4|ubifs|overlayfs|extroot|buffer i\/o|i\/o error)/ &&
         msg~/(error|fail|timeout|timed out|corrupt|abort)/) bad=1}
    END {exit !(n>0 && m>=n && !bad)}' "$work/kernel.before" "$work/kernel.after" || g_die 'kernel log changed or storage error'
