# Shared target functions. BusyBox ash supports local variables.
R009_RELEASE=/tmp/wilko-r009-release
R009_WORK=/tmp/wilko-r009-work
R009_MOUNT=$R009_WORK/p2
R009_INTERNAL=/overlay
R009_EXTERNAL=$R009_MOUNT/upper
R009_R=etc/wilko-extroot-rollback
R009_B=6d9616febd7dfa8361aa5d7370441050f32877b3d17426e9cedac8f39f3ca3a4
R009_NAMES='fstab.before fstab.before.sha256 fstab.staged.sha256 network.sha256'

r009_stop() { echo "HOLD: $*" >&2; exit 1; }

r009_digest() {
    local result
    result=$(sha256sum "$1") || r009_stop "cannot hash $1"
    printf '%s\n' "${result%% *}"
}

# Validate the mount epoch immediately before invoking the named operation.
# fsops also checks file identities and uses directory descriptors for rename.
r009_do() {
    g_paths "$R009_MODE"
    "$@"
}

r009_scan() (
    local side=$1 out=$2 root
    shift 2
    case "$side" in
        I) root=$R009_INTERNAL ;;
        E) [ "$R009_MODE" != none ] || r009_stop 'external store is unmounted'
           root=$R009_MOUNT ;;
        *) r009_stop 'invalid scan side' ;;
    esac
    g_paths "$R009_MODE"
    cd -P "$root" || r009_stop 'cannot enter inventory root'
    g_paths "$R009_MODE"
    rm -f "$out"
    r009_do "$R009_RELEASE/fsops" tree "$root" "$out" "$@"
)

r009_is_file() {
    local info
    [ -f "$1" ] && [ ! -L "$1" ] || r009_stop "not a regular file at $1"
    info=$(ls -ldn "$1") || r009_stop "cannot inspect $1"
    printf '%s\n' "$info" | awk 'NR==1 && substr($1,1,1)=="-" && $2==1 {ok=1}
        END {exit !(ok && NR==1)}' || r009_stop "linked rollback file at $1"
}

# Compare all bytes against private pre-run copies. Preserve the original lines
# with their newline; sha256sum -c must never receive paths from an unknown file.
r009_records() (
    local root=$1 policy=$2 staged=$3 archived=$4 dir name count=0 f expected
    # Hold the directory through the grouped reads. Rechecking after chdir
    # ties relative reads to the verified mount even if the name is detached.
    g_paths "$R009_MODE"
    cd -P "${root:-/}" || r009_stop 'cannot enter verified store'
    g_paths "$R009_MODE"
    root=.
    dir=$root/$R009_R
    for f in "$root/etc" "$root/etc/config" "$dir"; do
        [ -d "$f" ] && [ ! -L "$f" ] || r009_stop "unexpected directory $f"
    done
    g_private "$dir"
    for f in "$dir"/* "$dir"/.[!.]* "$dir"/..?*; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        case "${f##*/}" in
            fstab.before|fstab.before.sha256|fstab.staged.sha256|network.sha256) ;;
            round-006) [ "$archived" = yes ] || r009_stop 'prior archive exists' ;;
            *) r009_stop 'unexpected rollback record or temporary' ;;
        esac
        count=$((count + 1))
    done
    expected=4
    [ "$archived" = no ] || expected=5
    [ "$count" = "$expected" ] || r009_stop 'incomplete rollback records'
    for f in "$root/etc/config"/.r009-* "$root/etc/config"/.wilko-fstab.* "$root/etc/config"/.fstab.*; do
        [ ! -e "$f" ] && [ ! -L "$f" ] || r009_stop 'unexplained config temporary'
    done
    for name in $R009_NAMES; do
        r009_is_file "$dir/$name"
        if [ "$name" = fstab.staged.sha256 ]; then
            cmp -s "$dir/$name" "$staged" || r009_stop 'canonical staged checksum disagrees'
        else
            cmp -s "$dir/$name" "$R009_WORK/originals/$name" || r009_stop "changed $name"
        fi
    done
    r009_is_file "$root/etc/config/fstab"
    cmp -s "$root/etc/config/fstab" "$policy" || r009_stop 'unexpected policy bytes'
    if [ "$archived" = yes ]; then
        g_private "$dir/round-006"
        count=0
        for f in "$dir/round-006"/* "$dir/round-006"/.[!.]* "$dir/round-006"/..?*; do
            [ -e "$f" ] || [ -L "$f" ] || continue
            count=$((count + 1))
        done
        [ "$count" = 4 ] || r009_stop 'archive membership'
        for name in $R009_NAMES; do
            r009_is_file "$dir/round-006/$name"
            cmp -s "$dir/round-006/$name" "$R009_WORK/originals/$name" ||
                r009_stop "archive original mismatch at $name"
        done
    fi
)

r009_network() {
    local f
    g_paths "$R009_MODE"
    for f in network wireless firewall dhcp; do
        [ -f "/etc/config/$f" ] && [ ! -L "/etc/config/$f" ] || r009_stop "network input type: $f"
    done
    sha256sum /etc/config/network /etc/config/wireless /etc/config/firewall /etc/config/dhcp > "$R009_WORK/network.now"
    cmp -s "$R009_WORK/originals/network.sha256" "$R009_WORK/network.now" ||
        r009_stop 'live network checksums or manifest paths differ'
}

r009_logcheck() {
    dmesg > "$R009_WORK/kernel.now" || r009_stop 'kernel log read failed'
    awk 'FILENAME==ARGV[1] {hist[++n]=$0;next} {
        ++m
        if(m<=n && $0!=hist[m]) bad=1
        s=tolower($0)
        if(m>n && s~/(mmc|sdhci|ext4|ubifs|overlayfs|extroot|blk_update_request|buffer i\/o|i\/o error)/ &&
            s~/(error|fail|timeout|timed out|corrupt|abort|i\/o error)/) bad=1
    } END {exit !(n>0 && m>=n && !bad)}' "$R009_WORK/kernel.before" "$R009_WORK/kernel.now" ||
        r009_stop 'new storage error or kernel log continuity lost'
}

r009_space() {
    local where=$1
    r009_do df -Pk "$where" > "$R009_WORK/space"
    awk 'END{exit !($4 ~ /^[0-9]+$/ && $4>=1024)}' "$R009_WORK/space" ||
        r009_stop "less than 1 MiB free at $where"
}

r009_gate() {
    g_check "$R009_MODE"
    r009_network
    r009_logcheck
    r009_space "$R009_WORK"
    r009_space /overlay
    if [ "$R009_MODE" != none ]; then r009_space "$R009_MOUNT"; fi
}

r009_merged() {
    local name root=/overlay/upper dir
    r009_do "$R009_RELEASE/fsops" same /etc/config/fstab "$root/etc/config/fstab"
    for name in $R009_NAMES; do
        r009_do "$R009_RELEASE/fsops" same "/$R009_R/$name" "$root/$R009_R/$name"
    done
    if [ "$1" = yes ]; then
        for name in $R009_NAMES; do
            dir="$R009_R/round-006"
            r009_do "$R009_RELEASE/fsops" same "/$dir/$name" "$root/$dir/$name"
        done
    fi
}

r009_archived_metadata() {
    local root=$1 name
    for name in $R009_NAMES; do
        r009_do "$R009_RELEASE/fsops" same "$root/$R009_R/$name" "$root/$R009_R/round-006/$name"
    done
}

r009_layout() (
    local target=$1 root=. dir work scratch contents
    g_paths "$R009_MODE"
    cd -P "$target" || r009_stop 'cannot enter overlay store'
    g_paths "$R009_MODE"
    for dir in "$root/upper" "$root/work"; do
        [ -d "$dir" ] && [ ! -L "$dir" ] || r009_stop 'unexpected overlay layout'
    done
    work=$(ls -A "$root/work") || r009_stop 'cannot enumerate work area'
    if [ "$target" = /overlay ]; then
        [ ! -e "$root/lost+found" ] && [ ! -L "$root/lost+found" ] &&
        [ "$work" = work ] && [ -d "$root/work/work" ] &&
        [ ! -L "$root/work/work" ] || r009_stop 'unexpected internal work directory'
        scratch=$(ls -A "$root/work/work") || r009_stop 'cannot inspect internal work scratch'
        [ -z "$scratch" ] || r009_stop 'internal work directory occupied'
    else
        [ -z "$work" ] && [ -d "$root/lost+found" ] && [ ! -L "$root/lost+found" ] ||
            r009_stop 'unexpected external work or lost+found directory'
        contents=$(ls -A "$root/lost+found") || r009_stop 'cannot inspect lost+found'
        [ -z "$contents" ] || r009_stop 'populated lost+found'
    fi
)

r009_stable() {
    local side
    for side in I E; do
        if [ "$side" = E ] && [ "$R009_MODE" = none ]; then continue; fi
        r009_scan "$side" "$R009_WORK/$side.check"
        "$R009_RELEASE/fsops" stable "$R009_WORK/$side.last" "$R009_WORK/$side.check"
    done
}

# Keep both streams under private tmpfs and record even a failing verifier's
# actual exit status before returning control to the transaction.
r009_capture_check() {
    local phase=$1 name=$2 prefix rc=0
    shift 2
    prefix=$R009_WORK/$phase.$name
    g_paths ro
    "$@" > "$prefix.out" 2> "$prefix.err" || rc=$?
    printf 'CHECK %s %s status=%s\n' "$phase" "$name" "$rc"
    cat "$prefix.out"
    cat "$prefix.err" >&2
    if [ "$rc" != 0 ]; then
        case "$name" in
            rsync) r009_stop 'whole-tree rsync command failed' ;;
            links-verify) r009_stop 'link topology verification failed' ;;
            *) r009_stop "$name failed" ;;
        esac
    fi
    [ ! -s "$prefix.err" ] || r009_stop "$name produced unexpected diagnostics"
    g_paths ro
}

r009_reviewed_checks() {
    local phase=$1 links=$R009_RELEASE/extroot-links.uc prefix fstab_fields passive_size candidate_size
    [ "$R009_MODE" = ro ] && [ "$R009_PHASE" = "$phase" ] ||
        r009_stop 'whole-tree checks require the expected read-only phase'
    case "$phase" in timestamps|baseline|E4) ;; *) r009_stop 'invalid whole-tree verification phase' ;; esac
    prefix=$R009_WORK/$phase
    r009_capture_check "$phase" links-stamp-before /usr/bin/ucode "$links" stamp /overlay
    awk 'length($0)==64 && $0 !~ /[^0-9a-f]/ {ok=1} END {exit !(NR==1 && ok)}' \
        "$prefix.links-stamp-before.out" || r009_stop 'invalid reviewed source stamp'
    r009_capture_check "$phase" links-inspect /usr/bin/ucode "$links" inspect /overlay
    printf '%s\n' 'Linked 0:0 whiteout groups=1 paths=20' > "$R009_WORK/expected-whiteouts"
    cmp -s "$R009_WORK/expected-whiteouts" "$prefix.links-inspect.out" ||
        r009_stop 'unexpected reviewed whiteout inventory'

    # --delete in a dry run reports extra destination paths. Keep the two
    # intentionally different files inside this whole-tree comparison.
    r009_capture_check "$phase" rsync /usr/bin/rsync -naAXxci --numeric-ids --delete \
        --exclude=/lost+found --exclude='/work/*' --out-format='%i %n' /overlay/ "$R009_MOUNT/"
    # The validated B and N files determine exactly which checksum and size
    # fields may differ. Owner, mode, time, ACL and xattr flags are forbidden.
    fstab_fields='>fc........'
    passive_size=$(wc -c < "$R009_PASSIVE") || r009_stop 'cannot measure original policy'
    candidate_size=$(wc -c < "$R009_CANDIDATE") || r009_stop 'cannot measure checked candidate'
    if [ "$passive_size" -ne "$candidate_size" ]; then fstab_fields='>fcs.......'; fi
    awk -v phase="$phase" -v fstab="$fstab_fields" '
        phase=="timestamps" && $0==".d..t...... upper/etc/" {if (etc_dir++) bad=1; next}
        phase=="timestamps" && $0==".f..t...... upper/etc/board.json" {if (board++) bad=1; next}
        $0==".d..t...... upper/etc/config/" {if (config_parent++) bad=1; next}
        phase=="E4" && $0==".d..t...... upper/etc/wilko-extroot-rollback/" {if (rollback_parent++) bad=1; next}
        phase=="E4" && $0==(fstab " upper/etc/config/fstab") {policy++; next}
        phase=="E4" && $0==">fc........ upper/etc/wilko-extroot-rollback/fstab.staged.sha256" {digest++; next}
        {bad=1}
        END {exit (bad || (phase=="E4" && (policy!=1 || digest!=1)))}' "$prefix.rsync.out" ||
        r009_stop 'unapproved or missing rsync item'

    r009_capture_check "$phase" links-verify /usr/bin/ucode "$links" verify /overlay "$R009_MOUNT"
    [ ! -s "$prefix.links-verify.out" ] || r009_stop 'unexpected link verification output'
    r009_capture_check "$phase" links-stamp-after /usr/bin/ucode "$links" stamp /overlay
    cmp -s "$prefix.links-stamp-before.out" "$prefix.links-stamp-after.out" ||
        r009_stop 'reviewed source stamp changed'
    printf 'CHECK %s complete\n' "$phase"
}
