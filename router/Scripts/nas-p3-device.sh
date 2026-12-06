# Runs in BusyBox ash with the project's read-only identity helpers.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
nas=/mnt/nas
device=/dev/mmcblk0p3
nas_uuid=8f5a6e7f-30cb-45cb-a3fe-a4be34ddeb82
active_fstab=405a10dc0e1f3f950fb693748185ed3123e2fe871c12a546a400f1e4703d8d85
board=$(ubus call system board)
for pair in board_name=glinet,gl-axt1800 release.version=25.12.6 release.target=qualcommax/ipq60xx release.revision=r33311-981c978eff; do
    [ "$(printf '%s\n' "$board" | jsonfilter -e "@.${pair%%=*}")" = "${pair#*=}" ] || die 'board or release mismatch'
done
[ "$(uname -rm)" = '6.12.112 aarch64' ] || die 'kernel mismatch'
boot=$(cat /proc/sys/kernel/random/boot_id)
note "GL-AXT1800 boot $boot"

root_and_swap() {
    [ "$(cat /proc/sys/kernel/random/boot_id)" = "$boot" ] || die 'boot changed'
    check_root
    require_mount /overlay ext4 /dev/mmcblk0p2
    require_mount /rwm ubifs /dev/ubi0_2
    awk '$5=="/overlay" && $3=="179:2" && $4=="/" && $NF~/(^|,)rw(,|$)/ {ok++}
        $5=="/" && $NF~/(^|,)rw(,|$)/ {root++}
        END {exit !(ok==1 && root==1)}' /proc/self/mountinfo || die 'writable p2 root'
    awk 'NR==1 && $1=="Filename" {header=1} NR==2 && $1=="/dev/zram0" && $2=="partition" && $3>0 {z=1}
        END {exit !(header && z && NR==2)}' /proc/swaps || die 'expected only zram0 swap'
    [ "$(cat /sys/class/block/zram0/disksize)" = 268435456 ] || die 'unexpected ZRAM size'
}
p3_node() {
    local row
    row=$(ls -ldn "$device") || return 1
    printf '%s\n' "$row" | awk -v dev="$device" 'NR==1 && substr($1,1,1)=="b" &&
        $5=="179," && $6=="3" && $NF==dev {ok=1} END{exit !(NR==1 && ok)}'
}

# The target's ucode fs module supplies directory identity and metadata.
directory_identity() {
    ucode -e 'import * as fs from "fs";
        let s = fs.lstat(".");
        if (s?.type != "directory" || s.inode <= 0 || s.dev.major == null ||
            s.dev.minor == null || s.mode == null || s.mtime == null || s.ctime == null ||
            s.size == null || s.uid == null || s.gid == null) die("Cannot identify directory");
        printf("%d:%d:%d:%d:%d:%d:%o:%d:%d\n", s.dev.major, s.dev.minor,
               s.inode, s.size, s.mtime, s.ctime, s.mode & 4095, s.uid, s.gid);'
}

p3_identity() {
    local card path
    card=$(readlink -f /sys/class/block/mmcblk0)
    path=$(readlink -f /sys/class/block/mmcblk0p3)
    [ "$path" = "$card/mmcblk0p3" ] && [ "$(cat "$path/partition")" = 3 ] &&
        [ "$(cat "$path/dev")" = 179:3 ] && [ "$(cat "$path/size")" = 428437504 ] &&
        [ -b "$device" ] && [ ! -L "$device" ] && p3_node &&
        [ "$(read_hex "$device" 1128 16)" = 8f5a6e7f30cb45cba3fea4be34ddeb82 ] || die 'p3 identity changed'
}

# Report a single whole-device mount or the word absent. Reject aliases and submounts.
mount_state() {
    awk -v mp="$1" 'function opt(s,x){return index("," s ",","," x ",")!=0}
        $5==mp || $3=="179:3" || / - [^ ]+ \/dev\/mmcblk0p3 / {
            n++; for(k=7;k<=NF && $k!="-";k++);
            if ($5!=mp || $3!="179:3" || $4!="/" || $(k+1)!="ext4" || $(k+2)!="/dev/mmcblk0p3") bad=1
            if (opt($6,"rw") && opt($(k+3),"rw")) mode="rw";
            else if(opt($6,"ro") && opt($(k+3),"ro")) mode=(opt($(k+3),"noload") || opt($(k+3),"norecovery"))?"ro-noload":"ro";
            else bad=1;
            id=$1
        }
        index($5,mp "/")==1 {bad=1}
        END {if(bad || n>1) exit 1; if(n) print mode, id; else print "absent"}' /proc/self/mountinfo
}
snapshot_policy() {
    local base dir file
    for base in /etc /overlay/upper/etc /rwm/upper/etc; do
        printf '%s  %s\n' "$active_fstab" "$base/config/fstab" | sha256sum -c - >/dev/null || return 1
        sha256sum "$base/config/fstab" || return 1
        for dir in "$base/wilko-extroot-rollback" "$base/wilko-extroot-rollback/round-006"; do
            for file in fstab.before fstab.before.sha256 fstab.staged.sha256 network.sha256; do
                [ -f "$dir/$file" ] && [ ! -L "$dir/$file" ] || return 1
                sha256sum "$dir/$file" || return 1
            done
        done
    done
}
bare_directory() (
    cd -P "$nas" || exit 1
    for entry in ./* ./.[!.]* ./..?*; do
        if [ -e "$entry" ] || [ -L "$entry" ]; then exit 1; fi
    done
    directory_identity
)
summary() (
    cd -P "$1" || exit 1
    dirs=0 files=0 links=0 other=0 recovery=absent
    for entry in ./* ./.[!.]* ./..?*; do
        if [ -L "$entry" ]; then links=$((links+1))
        elif [ -d "$entry" ]; then
            if [ "$entry" = ./lost+found ]; then recovery=present; else dirs=$((dirs+1)); fi
        elif [ -f "$entry" ]; then files=$((files+1))
        elif [ -e "$entry" ]; then other=$((other+1)); fi
    done
    printf 'Top-level entries: directories=%s regular=%s symlinks=%s other=%s lost+found=%s (separate)\n' \
        "$dirs" "$files" "$links" "$other" "$recovery"
    meta=$(directory_identity) || exit 1
    printf '%s\n' "$meta" | awk -F: '{printf "NAS root mode=%s uid=%s gid=%s\n",$7,$8,$9}'
    df -Pk .
)
guarded_probe() (
    # Pin cwd before admitting a relative NAS operation. A normal unmount cannot
    # detach it while in use. A bare directory returns the specific refusal code 42.
    cd -P "$nas" || exit 1
    state=$(mount_state "$nas") || exit 1
    [ "$state" != absent ] || exit 42
    [ "$state" = "rw $1" ] || exit 1
    case "$(directory_identity)" in 179:3:*) ;; *) exit 1;; esac
    p3_identity
    probe=$(mktemp -d ./.wilko-p3-check-XXXXXX) || exit 1
    rmdir "$probe" || exit 1
)
fs_errors() {
    # Stop on media I/O faults or filesystem error/recovery failures. Routine
    # journal and mount announcements may also contain the word "EXT4".
    awk '{s=tolower($0); if(s~/(mmcblk0|mmc[0-9]+:|sdhci)/ &&
        s~/(i\/o error|buffer i\/o|ext4-fs (error|warning)|journal.*abort|corrupt|timed out|timeout|uncorrectable|error -[0-9]|needs recovery|recovery failed)/) bad=1}
        END{exit bad}' "$1"
}
rw_mount() {
    root_and_swap
    p3_identity
    [ "$(mount_state "$nas")" = absent ] && [ "$(bare_directory)" = "$bare" ] || die 'covered or changed bare directory'
    dmesg > "$scratch/kernel"
    fs_errors "$scratch/kernel" || die 'storage error in kernel ring'
    mount -t ext4 -o rw,nodev,nosuid "$device" "$nas" || die 'p3 read/write mount'
    mounted=$(mount_state "$nas") || die 'p3 final mount topology'
    case "$mounted" in 'rw '*) rw_id=${mounted#* };; *) die 'p3 is not writable';; esac
}

root_and_swap
check_card
p3_identity
inventory=$(block info)
printf '%s\n' "$inventory" | awk -v key="UUID=\"$nas_uuid\"" '$1=="/dev/mmcblk0p3:" || index($0,key) {
    n++; if ($1!="/dev/mmcblk0p3:" || !index($0,key) || !index($0,"TYPE=\"ext4\"")) bad=1
} END {exit !(n==1 && !bad)}' || die 'p3 ext4 UUID missing or ambiguous'
printf 'Verified p3 UUID %s, ext4, 428437504 sectors of 512 bytes\n' "$nas_uuid"
[ "$(cat /sys/class/block/mmcblk0/queue/logical_block_size)" = 512 ] || die 'unexpected card sector size'
policy_before=$(snapshot_policy) || die 'Extroot policy or rollback records unavailable'
pending=$(uci -q changes fstab) || die 'fstab readback'
[ -z "$pending" ] || die 'uncommitted fstab changes'
require_mount /tmp tmpfs tmpfs
scratch=/tmp/wilko-nas-p3-phase
mkdir -m 700 "$scratch" || die 'NAS phase already active or unfinished'
owned_ro= restore=no bare=
finish() {
    rc=$?
    trap - EXIT HUP INT TERM
    if [ -n "$owned_ro" ] && [ "$(mount_state "$nas")" = "$owned_ro" ]; then
        umount "$nas" || rc=1
    fi
    if [ "$restore" = yes ] && [ "$(mount_state "$nas")" = absent ]; then
        # Restore an idle p3 after the absence exercise only if its identity,
        # underlay, running root and kernel health continue to pass.
        (rw_mount) || rc=1
    fi
    rm -f "$scratch/kernel" "$scratch/fsck"
    rmdir "$scratch" || rc=1
    if [ "$rc" -ne 0 ]; then echo 'HOLD: inspect the actual p3 mount before resuming'; fi
    exit "$rc"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
dmesg > "$scratch/kernel"
fs_errors "$scratch/kernel" || die 'existing storage errors require review'
existing=$(awk '$3=="179:3"{print $5}' /proc/self/mountinfo)
if [ -n "$existing" ]; then
    # Inspect an existing volume in place. The earlier disabled generic fstab
    # location is not the project's NAS mountpoint.
    case "$existing" in /mnt/*|/srv/*) ;; *) die 'unexpected existing p3 location';; esac
    case "$existing" in *[!A-Za-z0-9_./-]*|*/../*|*/./*) die 'ambiguous mount path';; esac
    initial=$(mount_state "$existing") || die 'ambiguous existing p3 mount'
    [ "$(readlink -f "$existing")" = "$existing" ] || die 'redirected existing p3 mount'
    note "Existing p3 mount $existing ($initial)"
    summary "$existing"
    [ "$(mount_state "$existing")" = "$initial" ] || die 'existing mount changed'
    umount "$existing" || die 'existing p3 busy, normal unmount refused'
else
    note 'Initial p3 state unmounted'
fi
parent=${nas%/*}
[ -d "$parent" ] && [ "$(readlink -f "$parent")" = "$parent" ] || die 'NAS parent directory'
[ "$(mount_state "$nas")" = absent ] || die 'foreign or nested mount at target'
[ ! -L "$nas" ] || die 'NAS mountpoint is a symlink'
if [ ! -e "$nas" ]; then mkdir -m 0750 "$nas"; fi
[ -d "$nas" ] && [ "$(readlink -f "$nas")" = "$nas" ] || die 'NAS mountpoint identity'
bare=$(bare_directory) || die 'NAS mountpoint contains underlying entries'
note 'Underlying directory verified empty, including hidden entries'
root_and_swap
p3_identity
[ "$(mount_state "$nas")" = absent ] || die 'p3 became mounted before filesystem check'
if e2fsck -fn "$device" > "$scratch/fsck" 2>&1; then
    note 'Offline e2fsck -fn exited 0'
else
    code=$?; die "p3 read-only filesystem check exited $code"
fi
[ "$(read_hex "$device" 1082 2)" = 0100 ] || die 'p3 filesystem not clean'
flags=$(read_hex "$device" 1120 1)
[ $((0x$flags & 4)) -eq 0 ] || die 'p3 requires journal recovery'
p3_identity
[ "$(mount_state "$nas")" = absent ] && [ "$(bare_directory)" = "$bare" ] || die 'pre-mount state changed'
mount -t ext4 -o ro,noload,nodev,nosuid "$device" "$nas" || die 'read-only inspection mount'
owned_ro=$(mount_state "$nas") || die 'read-only mount identity'
case "$owned_ro" in 'ro-noload '*) ;; *) die 'read-only mount flags';; esac
note 'P3 inspection confirmed read-only with journal replay disabled'
summary "$nas"
[ "$(mount_state "$nas")" = "$owned_ro" ] || die 'read-only mount changed'
umount "$nas" || die 'read-only mount busy'
owned_ro=
rw_mount
guarded_probe "$rw_id" || die 'first guarded NAS operation'
note 'Present test PASS: temporary directory created and removed on verified p3'
[ "$(mount_state "$nas")" = "rw $rw_id" ] || die 'p3 mount ID changed'
restore=yes
umount "$nas" || die 'p3 is busy'
root_and_swap
[ "$(mount_state "$nas")" = absent ] && [ "$(bare_directory)" = "$bare" ] || die 'unexpected underlay before negative test'
refusal=0
guarded_probe "$rw_id" || refusal=$?
[ "$refusal" = 42 ] || die "missing-volume guard returned $refusal"
[ "$(bare_directory)" = "$bare" ] || die 'underlying directory changed'
note 'Absent test PASS: guard refused before creation, bare directory empty and metadata unchanged'
rw_mount
restore=no
guarded_probe "$rw_id" || die 'final guarded NAS operation'
root_and_swap
p3_identity
[ "$(mount_state "$nas")" = "rw $rw_id" ] || die 'final p3 mount changed'
[ "$(snapshot_policy)" = "$policy_before" ] || die 'Extroot policy or rollback records changed'
dmesg > "$scratch/kernel"
fs_errors "$scratch/kernel" || die 'storage error after exercise'
note 'Present test after remount PASS; fstab and rollback digests match baseline'
awk -v mp="$nas" '$5==mp{print "Final mountinfo", $0}' /proc/self/mountinfo
printf 'Final device %s UUID %s mountpoint %s\n' "$device" "$nas_uuid" "$nas"
df -Pk "$nas"
cat /proc/swaps
note 'Runtime mount, reviewed fstab retains disabled p3 entry'
echo 'PASS NAS-P3'
