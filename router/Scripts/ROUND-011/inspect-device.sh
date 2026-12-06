# Executed by the workstation launcher with only the reviewed read-only guards.
set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
readonly expected_boot=1b7ce9ae-7898-4e77-b188-505c0a51fa80
readonly work=/tmp/wilko-r011-inspection
readonly mp=$work/view/p2
readonly passive=6d9616febd7dfa8361aa5d7370441050f32877b3d17426e9cedac8f39f3ca3a4
readonly net_record=5f86498c7d03dc63c1d9cc080aabdc6fd448abd05bf9ec0922c7244cfbec5502
G_RECOVERY= G_CARD= base= owner= mount_id= kernel_before=

same_boot() {
    [ "$(g_boot)" = "$expected_boot" ] || g_die 'boot differs from ROUND-010'
}

# Parse one snapshot and also fingerprint every original mountinfo line.
# Only the new, validated p2 line may differ while the card is mounted.
topology() {
    local rows map rest hash
    rows=$(cat /proc/self/mountinfo) || return 1
    map=$(printf '%s\n' "$rows" | awk -v mp="$mp" -v state="$1" "$mount_parser") || return 1
    rest=$(printf '%s\n' "$rows" | awk -v work="$work" -v mp="$mp" '
        $5 == work || (index($5,work "/") == 1 && $5 != mp) {exit 1}
        $5 != mp {print}') || return 1
    hash=$(printf '%s\n' "$rest" | sha256sum) || return 1
    printf '%s %s\n' "${hash%% *}" "$map"
}

check_map() {
    same_boot
    [ "$(topology "$1")" = "$base $2" ] || g_die "mount identity or topology changed ($1)"
}

check_card() {
    g_card "$1"
    # g_card forms this identity from the resolved parent, CID and three starts.
    case "$G_CARD" in
        *:2048:4196352:71305216) ;;
        *) g_die 'partition start differs from ROUND-010' ;;
    esac
}

epoch() {
    check_map "$1" "$2"
    if [ -n "$owner" ]; then own_work; fi
    g_board
    check_card "$1"
    g_effective
    check_map "$1" "$2"
}

work_identity() {
    ucode -e 'import * as fs from "fs";
        let s = fs.lstat("/tmp/wilko-r011-inspection");
        if (s?.type != "directory" || s.inode <= 0 ||
            s.dev.major == null || s.dev.minor == null) die("Cannot identify private directory");
        printf("%d:%d:%d\n", s.dev.major, s.dev.minor, s.inode);'
}

own_work() {
    g_private "$work"
    [ -n "$owner" ] && [ "$(work_identity)" = "$owner" ] || g_die 'tmpfs work identity changed'
}

records() {
    local tree=$1 record file names
    record=$tree/etc/wilko-extroot-rollback
    for file in "$tree/etc" "$tree/etc/config" "$record"; do
        [ -d "$file" ] && [ ! -L "$file" ] || g_die 'policy directory type'
    done
    g_private "$record"
    # Dot files, partial archives and other unexpected entries all invalidate reuse.
    names=$(ls -1A "$record") || g_die 'list originals'
    [ "$names" = 'fstab.before
fstab.before.sha256
fstab.staged.sha256
network.sha256' ] || g_die 'unexpected rollback directory entries'
    for file in "$tree/etc/config/fstab" "$record/fstab.before" "$record/fstab.before.sha256" \
                "$record/fstab.staged.sha256" "$record/network.sha256"; do
        [ -f "$file" ] && [ ! -L "$file" ] || g_die 'policy or rollback file type'
    done
    printf '%s  %s\n' "$passive" "$tree/etc/config/fstab" | sha256sum -c - || g_die 'passive fstab digest'
    cmp -s "$tree/etc/config/fstab" "$record/fstab.before" || g_die 'original fstab bytes'
    cmp -s "$work/passive" "$record/fstab.before.sha256" &&
        cmp -s "$work/passive" "$record/fstab.staged.sha256" || g_die 'original checksum bytes'
    cmp -s "$work/network" "$record/network.sha256" || g_die 'original network checksum list'
}

internal_records() {
    sha256sum /etc/config/network /etc/config/wireless /etc/config/firewall /etc/config/dhcp > "$work/network"
    printf '%s  %s\n' "$net_record" "$work/network" | sha256sum -c - || g_die 'ROUND-010 network digest'
    records ''
    records /overlay/upper
}

capture() {
    local step=$1 status=0
    shift
    "$@" > "$work/out" 2> "$work/err" || status=$?
    echo "Check $step exit $status"
    cat "$work/out" "$work/err"
    [ "$status" = 0 ] && [ ! -s "$work/err" ] || g_die "$step failed or emitted diagnostics"
}

compare_tree() {
    local links=$work/links.uc
    capture stamp-before ucode "$links" stamp /overlay
    awk 'length($0)==64 && $0 !~ /[^0-9a-f]/ {ok=1} END {exit !(NR==1 && ok)}' "$work/out" || g_die 'invalid source stamp'
    cp "$work/out" "$work/stamp"
    capture whiteouts ucode "$links" inspect /overlay
    printf '%s\n' 'Linked 0:0 whiteout groups=1 paths=20' | cmp -s - "$work/out" || g_die 'whiteout inventory'
    capture rsync rsync -naAXxci --numeric-ids --delete --exclude=/lost+found --exclude='/work/*' \
        --out-format='%i %n' /overlay/ "$mp/"
    awk '$0!=".d..t...... upper/etc/config/" || NR>1 {exit 1}' "$work/out" || g_die 'staged metadata or contents differ'
    capture links ucode "$links" verify /overlay "$mp"
    [ ! -s "$work/out" ] || g_die 'link verifier output'
    capture stamp-after ucode "$links" stamp /overlay
    cmp -s "$work/stamp" "$work/out" || g_die 'internal source changed'
}

kernel_check() {
    dmesg > "$work/kernel.after" || g_die 'cannot read kernel log'
    awk 'FILENAME==ARGV[1] {old[++n]=$0; next}
        {++m; if (m<=n && old[m]!=$0) bad=1; msg=tolower($0)
         if (m>n && msg~/(mmc|sdhci|ext4|ubifs|ubi[0-9]|nand|mtd|overlayfs|extroot|buffer i\/o|i\/o error|blk_update_request)/ &&
             msg~/(error|fail|timeout|timed out|corrupt|abort|read.only filesystem)/) bad=1}
        END {exit !(n>0 && m>=n && !bad)}' "$work/kernel.before" "$work/kernel.after" ||
        g_die 'new storage error or discontinuous kernel log'
}

finish() {
    # An unverified mount, a replacement ID or a changed boot is left alone.
    local log_status=0
    [ -n "$base" ] || return 0
    same_boot
    if [ -n "$mount_id" ]; then
        check_map ro "$mount_id"
        own_work
        check_card ro
        check_map ro "$mount_id"
        umount "$mp" || g_die 'verified p2 unmount failed'
        echo "Unmounted verified p2 mount $mount_id"
    fi
    check_map none -
    if [ "$1" = 0 ]; then epoch none -; fi
    if [ -n "$owner" ]; then
        own_work
        if [ -f "$work/kernel.before" ]; then (kernel_check) || log_status=1; fi
        rm -f "$work/kernel.before" "$work/kernel.after" "$work/network" "$work/passive" \
            "$work/links.uc" "$work/stamp" "$work/out" "$work/err"
        if [ -d "$mp" ]; then rmdir "$mp"; fi
        if [ -d "$work/view" ]; then rmdir "$work/view"; fi
        rmdir "$work"
    fi
    check_map none -
    echo "Final boot $expected_boot, original mount table verified"
    return "$log_status"
}

on_exit() {
    local status=$1 cleanup
    trap - EXIT
    trap '' HUP INT TERM
    set +e
    (set -eu; finish "$status")
    cleanup=$?
    if [ "$cleanup" != 0 ]; then
        echo "HOLD cleanup exit $cleanup; inspect actual state at $mp" >&2
        status=1
    fi
    if [ "$status" = 0 ]; then echo 'PASS ROUND-011 p2 inspection'; fi
    echo "Remote exit $status"
    exit "$status"
}
trap 'on_exit $?' EXIT
trap 'exit 1' HUP INT TERM

same_boot
g_board
echo "GL-AXT1800 boot $expected_boot"
[ "$(id -u)" = 0 ] && [ "$(readlink -f /tmp)" = /tmp ] || g_die 'environment'
[ ! -e /tmp/wilko-r009-work ] && [ ! -L /tmp/wilko-r009-work ] || g_die 'reconciliation work area exists'
initial=$(topology none) || g_die 'initial mount topology'
base=${initial% *}
kernel_before=$(dmesg) || g_die 'initial kernel log'
[ -n "$kernel_before" ] || g_die 'empty kernel log'
epoch none -
g_packages
mkdir -m 700 "$work" || g_die 'private work directory already occupied or unavailable'
owner=$(work_identity) || g_die 'cannot identify new private directory'
own_work
printf '%s\n' "$kernel_before" > "$work/kernel.before"
mkdir -m 700 "$work/view" "$mp"
printf '%s' "$link_verifier" > "$work/links.uc"
printf '%s  %s\n' e67984670a18290dbf1963389edf4b549c485690ca7f74b2d91cf683a0a373df "$work/links.uc" | sha256sum -c -
printf '%s\n' "$passive" > "$work/passive"
internal_records
epoch none -
fsck_rc=0
e2fsck -fn /dev/mmcblk0p2 || fsck_rc=$?
echo "Read-only fsck exit $fsck_rc"
[ "$fsck_rc" = 0 ] || g_die 'offline filesystem check'
epoch none -
kernel_check
check_map none -
own_work
g_private "$work/view"
g_private "$mp"
[ -z "$(ls -A "$mp")" ] || g_die 'occupied mountpoint'
mount -t ext4 -o ro,noload /dev/mmcblk0p2 "$mp" || g_die 'p2 read-only mount failed'
same_boot
observed=$(topology ro) || g_die 'p2 mount options or identity'
[ "${observed% *}" = "$base" ] || g_die 'mount table changed during mount'
mount_id=${observed##* }
echo "Verified p2 read-only mount $mount_id with journal replay disabled"
epoch ro "$mount_id"
capture p2-capacity df -Pk "$mp"
awk -v mp="$mp" 'NR==2 && $1=="/dev/mmcblk0p2" && NF==6 && $6==mp &&
    $2~/^[0-9]+$/ && $2+0>0 && $3~/^[0-9]+$/ && $4~/^[0-9]+$/ && $5~/^[0-9]+%$/ {ok=1}
    END {exit !(NR==2 && ok)}' "$work/out" || g_die 'invalid p2 capacity measurement'
check_map ro "$mount_id"
[ -d "$mp/upper" ] && [ ! -L "$mp/upper" ] || g_die 'external upper type'
records "$mp/upper"
compare_tree
internal_records
epoch ro "$mount_id"
