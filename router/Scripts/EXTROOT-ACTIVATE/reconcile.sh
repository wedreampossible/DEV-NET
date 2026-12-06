#!/bin/sh
# Proposed target entry. The release manifest must first be authenticated by
# the operator. All persistent internal operations use the merged /etc view.
set -eu
umask 077
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin UCI_BIN=/sbin/uci
[ "$#" = 1 ] && [ "$1" = --reconcile ] || { echo 'Expected --reconcile' >&2; exit 2; }
release=/tmp/wilko-r009-release
[ "$(id -u)" = 0 ] && [ "$(readlink -f "$release")" = "$release" ] &&
    [ "$(readlink -f "$0")" = "$release/reconcile.sh" ] || exit 1
cd -P "$release"
# The owner authenticates the complete manifest hash out of band before
# execution. Check its scope, object types and ownership before sourcing code.
listing=$(ls -ldn .) || exit 1
printf '%s\n' "$listing" | awk '$1=="drwx------" && $3==0 && $4==0 {ok=1}
    END{exit !(NR==1 && ok)}' || { echo 'HOLD guard: private owner/mode release' >&2; exit 1; }
for file in * .[!.]* ..?*; do
    [ -e "$file" ] || [ -L "$file" ] || continue
    case "$file" in
        SHA256SUMS|extroot-links.uc|fsops|guards.sh|mounts.awk|policy.sh|prepublish.sh|reconcile-lib.sh|reconcile.sh) ;;
        *) echo 'HOLD: unexpected release member' >&2; exit 1 ;;
    esac
    [ -f "$file" ] && [ ! -L "$file" ] || exit 1
    listing=$(ls -ldn "$file") || exit 1
    printf '%s\n' "$listing" | awk 'substr($1,1,1)=="-" && substr($1,6,1)!="w" &&
        substr($1,9,1)!="w" && $2==1 && $3==0 && $4==0 {ok=1}
        END{exit !(NR==1 && ok)}' || { echo 'HOLD: unsafe release file' >&2; exit 1; }
done
awk 'BEGIN {
    n=split("extroot-links.uc fsops guards.sh mounts.awk policy.sh prepublish.sh reconcile-lib.sh reconcile.sh",names," ")
    for(i=1;i<=n;i++) allow[names[i]]=1
} {
    h=substr($0,1,64); name=substr($0,67)
    if(length(h)!=64 || h~/[^0-9a-f]/ || substr($0,65,2)!="  " || !(name in allow) || seen[name]++) bad=1
} END {exit !(!bad && NR==n)}' SHA256SUMS || { echo 'HOLD: incomplete release manifest' >&2; exit 1; }
sha256sum -c SHA256SUMS || exit 1
# ROUND-006 approval independently pins the original link/device verifier.
printf '%s  extroot-links.uc\n' e67984670a18290dbf1963389edf4b549c485690ca7f74b2d91cf683a0a373df |
    sha256sum -c - || { echo 'HOLD: reviewed link verifier digest' >&2; exit 1; }
. "$release/guards.sh"
. "$release/reconcile-lib.sh"
g_pretmp
# An interrupted operation retains the lock, snapshots and evidence. Never
# reuse it, blindly unmount a path or recursively remove a staging directory.
mkdir -m 700 "$R009_WORK" || r009_stop 'existing work/lock; inspect before any retry'
mkdir -m 700 "$R009_MOUNT" "$R009_WORK/originals"
R009_PHASE=baseline
R009_MODE=none
export R009_PHASE R009_MODE
r009_exit() {
    local rc=$?
    trap - EXIT HUP INT TERM
    if [ "$rc" != 0 ]; then
        echo "HOLD: at $R009_PHASE (last requested mount state $R009_MODE); inspect actual mounts and both policies, retain all records; no automatic cleanup, retry or reboot" >&2
    fi
    exit "$rc"
}
trap r009_exit EXIT
trap 'exit 1' HUP INT TERM
g_init "$R009_WORK" "$R009_MOUNT"
printf 'BOOT %s\n' "$G_BOOT"
dmesg > "$R009_WORK/kernel.before"
[ -s "$R009_WORK/kernel.before" ] || r009_stop 'empty kernel log'
r009_layout /overlay
g_private "/$R009_R"
for name in $R009_NAMES; do
    r009_do r009_is_file "/$R009_R/$name"
    r009_do cp "/$R009_R/$name" "$R009_WORK/originals/$name"
done
printf '%s\n' "$R009_B" > "$R009_WORK/passive.line"
R009_PASSIVE=$R009_WORK/originals/fstab.before
R009_CANDIDATE=$R009_WORK/candidate
[ "$(r009_digest "$R009_PASSIVE")" = "$R009_B" ] &&
    cmp -s "$R009_WORK/originals/fstab.before.sha256" "$R009_WORK/passive.line" &&
    cmp -s "$R009_WORK/originals/fstab.staged.sha256" "$R009_WORK/passive.line" ||
    r009_stop 'ROUND-006 original digest mismatch'
# Pin the historical rollback network-list bytes as well as its live comparison.
[ "$(r009_digest "$R009_WORK/originals/network.sha256")" = 5f86498c7d03dc63c1d9cc080aabdc6fd448abd05bf9ec0922c7244cfbec5502 ] ||
    r009_stop 'ROUND-010 network record digest'
r009_records '' "$R009_PASSIVE" "$R009_WORK/passive.line" no
r009_merged no
r009_gate
r009_do sh "$release/policy.sh" build /etc/config/fstab "$R009_CANDIDATE"
R009_N=$(r009_digest "$R009_CANDIDATE")
sh "$release/policy.sh" verify "$R009_CANDIDATE"
[ "$R009_N" != "$R009_B" ] && [ "$(r009_digest "$R009_CANDIDATE")" = "$R009_N" ] ||
    r009_stop 'serialized policy unchanged or unstable'
export R009_N
printf '%s\n' "$R009_N" > "$R009_WORK/active.line"
printf 'POLICY SHA256 original=%s candidate=%s\n' "$R009_B" "$R009_N"

view() {
    local phase=$1 ia=no ea=no ih=$R009_PASSIVE eh=$R009_PASSIVE
    local id=$R009_WORK/passive.line ed=$R009_WORK/passive.line
    case "$phase" in
        baseline) ;;
        I1) ia=yes ;;
        E1) ia=yes; ea=yes ;;
        E2) ia=yes; ea=yes; ed=$R009_WORK/active.line ;;
        E3|E4) ia=yes; ea=yes; ed=$R009_WORK/active.line; eh=$R009_CANDIDATE ;;
        I2) ia=yes; ea=yes; id=$R009_WORK/active.line; ed=$id; eh=$R009_CANDIDATE ;;
        I3) ia=yes; ea=yes; id=$R009_WORK/active.line; ed=$id; ih=$R009_CANDIDATE; eh=$ih ;;
        *) r009_stop 'unknown view' ;;
    esac
    r009_records '' "$ih" "$id" "$ia"
    r009_merged "$ia"
    if [ "$R009_MODE" != none ]; then r009_records "$R009_EXTERNAL" "$eh" "$ed" "$ea"; fi
    "$release/fsops" compare "$R009_WORK/I.last" "$R009_WORK/E.last" "$phase"
}
publish() {
    local phase=$1 side other root dir
    R009_PHASE=$phase
    echo "BEGIN $phase"
    r009_gate
    r009_stable
    case "$phase" in
        I*) side=I; other=E; root= ;;
        E*) side=E; other=I; root=$R009_EXTERNAL ;;
    esac
    dir=$root/$R009_R
    case "$phase" in
        I1|E1) r009_do "$release/fsops" archive "$dir" "$release/prepublish.sh" ;;
        I2|E2) r009_do "$release/fsops" replace "$dir/fstab.staged.sha256" "$R009_WORK/active.line" "$release/prepublish.sh" ;;
        I3|E3) r009_do "$release/fsops" replace "$root/etc/config/fstab" "$R009_CANDIDATE" "$release/prepublish.sh" ;;
        *) r009_stop 'unsupported publication' ;;
    esac
    g_paths "$R009_MODE"
    r009_scan "$side" "$R009_WORK/$side.next"
    "$release/fsops" transition "$R009_WORK/$side.last" "$R009_WORK/$side.next" "$phase"
    if [ "$other" = I ] || [ "$R009_MODE" != none ]; then
        r009_scan "$other" "$R009_WORK/$other.check"
        "$release/fsops" stable "$R009_WORK/$other.last" "$R009_WORK/$other.check"
    fi
    mv "$R009_WORK/$side.next" "$R009_WORK/$side.last"
    view "$phase"
    case "$phase" in
        I1|E1) r009_archived_metadata "$root" ;;
        I3|E3) r009_do sh "$release/policy.sh" verify "$root/etc/config/fstab" ;;
    esac
    r009_stable
    echo "DONE $phase"
}
reopen_external() {
    # A new mount has a new kernel mount ID. The card, filesystem root, file
    # identities, hashes and metadata must still match the previous inventory.
    r009_layout "$R009_MOUNT"
    r009_scan E "$R009_WORK/E.reopen"
    "$release/fsops" reopen "$R009_WORK/E.last" "$R009_WORK/E.reopen"
    mv "$R009_WORK/E.reopen" "$R009_WORK/E.last"
    r009_stable
}

r009_scan I "$R009_WORK/I.last"
g_mount ro
R009_MODE=ro
r009_layout "$R009_MOUNT"
r009_scan E "$R009_WORK/E.last"
# On this boot two names differed only in mtime. Check the complete dry run,
# links and source stability before granting the first writable p2 view.
R009_PHASE=timestamps
r009_gate
r009_records "$R009_EXTERNAL" "$R009_PASSIVE" "$R009_WORK/passive.line" no
r009_reviewed_checks timestamps
r009_stable
board_time=no
etc_time=no
while IFS= read -r item; do
    case "$item" in
        '.f..t...... upper/etc/board.json') board_time=yes ;;
        '.d..t...... upper/etc/') etc_time=yes ;;
    esac
done < "$R009_WORK/timestamps.rsync.out"
if [ "$board_time" = yes ] || [ "$etc_time" = yes ]; then
    g_umount ro
    R009_MODE=none
    g_mount rw
    R009_MODE=rw
    reopen_external
    r009_gate
    (
        cd -P "$R009_EXTERNAL/etc"
        [ "$PWD" = "$R009_EXTERNAL/etc" ] || r009_stop 'redirected external etc'
        [ "$(readlink -f /overlay/upper/etc)" = /overlay/upper/etc ] || r009_stop 'redirected internal etc'
        if [ "$board_time" = yes ]; then
            r009_is_file /overlay/upper/etc/board.json
            r009_is_file ./board.json
            cmp -s /overlay/upper/etc/board.json ./board.json || r009_stop 'board.json contents differ'
            r009_do touch -cmr /overlay/upper/etc/board.json ./board.json
        fi
        if [ "$etc_time" = yes ]; then
            r009_do touch -cmr /overlay/upper/etc .
        fi
    )
    r009_scan I "$R009_WORK/I.check"
    "$release/fsops" stable "$R009_WORK/I.last" "$R009_WORK/I.check"
    r009_scan E "$R009_WORK/E.corrected"
    "$release/fsops" compare "$R009_WORK/I.last" "$R009_WORK/E.corrected" baseline
    mv "$R009_WORK/E.corrected" "$R009_WORK/E.last"
    g_umount rw
    R009_MODE=none
    g_mount ro
    R009_MODE=ro
    reopen_external
    echo 'Reopened p2 after correcting the observed modification times'
fi
R009_PHASE=baseline
view baseline
r009_reviewed_checks baseline
r009_stable
echo 'DONE baseline'
publish I1
g_umount ro
R009_MODE=none
r009_gate
g_mount rw
R009_MODE=rw
reopen_external
view I1
publish E1
publish E2
publish E3
g_umount rw
R009_MODE=none
r009_gate
g_mount ro
R009_MODE=ro
R009_PHASE=E4
echo 'BEGIN E4'
reopen_external
view E4
r009_do sh "$release/policy.sh" verify "$R009_EXTERNAL/etc/config/fstab"
r009_reviewed_checks E4
r009_stable
g_umount ro
R009_MODE=none
r009_gate
echo 'DONE E4'
publish I2
publish I3
r009_gate
r009_stable
view I3
g_effective
printf 'COMPLETE boot=%s internal-policy=%s external-readback=%s internal=UBIFS p2=unmounted swap=off; hold reboot\n' "$G_BOOT" "$R009_N" "$R009_N"
