# Streamed as a complete shell function over the pinned wired SSH connection.
set -eu
set -o pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
board=$(ubus call system board)
for pair in board_name=glinet,gl-axt1800 release.version=25.12.6 release.target=qualcommax/ipq60xx; do
    [ "$(printf '%s\n' "$board" | jsonfilter -e "@.${pair%%=*}")" = "${pair#*=}" ] || die 'unexpected board or release'
done
check_root
check_card
require_mount /overlay ext4 /dev/mmcblk0p2
require_mount /tmp tmpfs tmpfs
mounts=$(cat /proc/self/mountinfo)
nas_state=$(printf '%s\n' "$mounts" | awk '
    $3=="179:3" || $5=="/mnt/nas" || index($5,"/mnt/nas/")==1 {
        n++; if ($3!="179:3" || $5!="/mnt/nas" || $4!="/") bad=1
    }
    END {if (bad || n>1) exit 1; print n ? "mounted" : "unmounted"}') || die 'unexpected NAS mount topology'
if [ "$nas_state" = mounted ]; then require_mount /mnt/nas ext4 /dev/mmcblk0p3; fi
echo "NAS $nas_state"
printf '%s\n' "$mounts" | awk '
    $5=="/" || $5=="/overlay" || $5=="/mnt/nas" {
        if ($NF !~ /(^|,)rw(,|$)/ || ($5=="/overlay" && $3!="179:2") ||
            ($5=="/mnt/nas" && $3!="179:3")) bad=1
    }
    $5=="/usr" || $5=="/usr/sbin" || $5=="/usr/sbin/tree" ||
        $5=="/overlay/upper" || $5=="/overlay/upper/usr" ||
        $5=="/overlay/upper/usr/sbin" || $5=="/overlay/upper/usr/sbin/tree" {bad=1}
    END {exit bad}' || die 'unexpected root or application mount topology'
boot=$(cat /proc/sys/kernel/random/boot_id)
case "$(command -v tree)" in /usr/sbin/tree) ;; *) die 'unexpected tree installation';; esac
tree --version
apk --network=no --logfile=no info -W /usr/sbin/tree
tree_hash=f073f5a9f53e9f544ff43f0b8dd571f9e7397bdbe172cfed1280c87178592c3a
for path in /usr/sbin/tree /overlay/upper/usr/sbin/tree; do
    printf '%s  %s\n' "$tree_hash" "$path" | sha256sum -c -
done
ucode -e 'import * as fs from "fs"; let s=fs.lstat("/overlay/upper/usr/sbin/tree");
    if (s?.type!="file" || s.dev.major!=179 || s.dev.minor!=2) die("tree backing mismatch");'
printf 'BOOT %s\nTREE /usr/sbin/tree physical=179:2\n' "$boot"
awk '$5=="/" || $5=="/overlay" || $5=="/mnt/nas"{print "MOUNT", $0}' /proc/self/mountinfo
capacity() {
    set -- /overlay
    if [ "$nas_state" = mounted ]; then set -- "$@" /mnt/nas; fi
    df -Pk "$@" | awk -v expected="$#" '$NF=="/overlay" || $NF=="/mnt/nas" {
        print "SPACE", $NF,$2,$3,$4; n++} END{exit !(n==expected)}'
}
capacity
on() {
    awk 'NR==2 && $1=="/dev/zram0" && $3==262140 {ok=1} END {exit !(NR==2 && ok)}' /proc/swaps &&
        [ "$(cat /sys/block/zram0/disksize)" = 268435456 ]
}
off() { awk 'NR==1 && $1=="Filename" {ok=1} END{exit !(NR==1 && ok)}' /proc/swaps; }
available() {
    awk '$1=="MemAvailable:" && $2~/^[0-9]+$/ && $3=="kB" {print $2; n++}
         END{exit !(n==1)}' /proc/meminfo
}
pages_out() {
    local count
    if count=$(awk '$1=="pswpout" && $2~/^[0-9]+$/ {print $2; n++}
                    END{exit !(n==1)}' /proc/vmstat 2>/dev/null); then
        printf '%s\n' "$count"
    else
        echo unavailable
    fi
}
zram_writes() {
    if [ "$1" = off ]; then echo 0; return; fi
    awk 'NF>=11 && $5~/^[0-9]+$/ {print $5; ok=1} END{exit !(NR==1 && ok)}' /sys/block/zram0/stat
}
zram_memory() {
    awk 'NF>=3 && $1~/^[0-9]+$/ && $2~/^[0-9]+$/ && $3~/^[0-9]+$/ {print $1, $3; ok=1}
         END{exit !(NR==1 && ok)}' /sys/block/zram0/mm_stat
}
ticks() {
    awk '$1~/^[0-9]+\.[0-9]+$/ {printf "%.0f\n", $1*100; ok=1} END{exit !(NR==1 && ok)}' /proc/uptime
}
on || die 'initial 256 MiB ZRAM-only swap required'
[ "$(uci -q get system.@system[0].zram_size_mb)" = 256 ] || die 'startup size differs'
[ -x /etc/init.d/zram ] && [ -x /etc/rc.d/S15zram ] || die 'ZRAM service unavailable'
scratch=/tmp/wilko-app-zram
mkdir -m 700 "$scratch" || die 'workspace already in use'
cd "$scratch"
export TMPDIR=$scratch
monitor_pid= watch_pid= restore=no job1= job2=
ensure_on() {
    if on; then return 0; fi
    off || return 1
    /etc/init.d/zram start && on
}
cleanup() {
    rc=$?
    trap - EXIT HUP TERM INT
    set +e
    for pid in "$monitor_pid" "$job1" "$job2"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; fi
    done
    if [ "$restore" = yes ]; then ensure_on || rc=1; fi
    if [ -n "$watch_pid" ] && on; then kill "$watch_pid" 2>/dev/null; wait "$watch_pid" 2>/dev/null; fi
    cat /proc/swaps
    if on && [ "$(cat /proc/self/mountinfo)" = "$mounts" ] && [ "$(cat /proc/sys/kernel/random/boot_id)" = "$boot" ]; then
        echo 'FINAL writable p2, same mounts and boot, only 256 MiB zram0'
        capacity || rc=1
    else
        echo 'HOLD: final state could not be verified' >&2
        rc=1
    fi
    rm -f input one two
    cd /; rmdir "$scratch" || rc=1
    echo "REMOTE_EXIT $rc"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP TERM INT
[ "$(available)" -gt 155648 ] || die 'insufficient initial RAM for test'
awk 'BEGIN{for(i=0;i<196608;i++) printf "GET asset/%05d response=%03d\n", (i*8191)%32768,200+i%4}' > input
printf '%s  input\n' 9a19a6debde525d030e3b528c804b9b33b31a88a7e45eafeb308440d51ee5e85 | sha256sum -c -
expected=e66c438eddf329e43a27026bbc2904e9a1057698fa3ff57be534f70db65b5a9c
worker() (
    ulimit -v 49152
    [ "$(ulimit -v)" = 49152 ] || die '48 MiB worker address-space limit did not take effect'
    busybox sort input | sha256sum > "$1"
)
pair() {
    worker one & job1=$!
    worker two & job2=$!
    wait "$job1"; job1=
    wait "$job2"; job2=
    read -r h1 rest < one; read -r h2 rest < two
    [ "$h1" = "$expected" ] && [ "$h2" = "$expected" ] || die 'incorrect application result'
}
owner=$$
sample() {
    local mem sizes
    mem=$(available) || return 1
    sizes="0 0"
    if [ "$1" = on ]; then
        sizes=$(zram_memory) || return 1
    fi
    printf 'S %s %s %s %s\n' "$1" "$2" "$mem" "$sizes"
    if [ "$mem" -lt 81920 ]; then
        echo 'HOLD: available RAM below 80 MiB' >&2
        return 1
    fi
}
measure() {
    mode=$1
    "$mode" || die 'unexpected swap state'
    cat input > /dev/null
    pair  # Identical cache warm-up and full result verification in each condition.
    for rep in 1 2 3 4 5; do
        "$mode" || die 'swap state drift'
        [ "$(available)" -gt 131072 ] || die 'inadequate RAM before replicate'
        printf 'BEGIN %s %s\n' "$mode" "$rep"
        prior=$(pages_out)
        writes_before=$(zram_writes "$mode") || die 'ZRAM block counters unreadable'
        (while :; do
            sample "$mode" "$rep" && sleep 1 || { kill -TERM "$owner"; exit 1; }
        done) & monitor_pid=$!
        batches=0
        start=$(ticks)
        last_tick=$start
        while :; do
            pair
            batches=$((batches+1))
            now=$(ticks) || die 'unreadable monotonic clock'
            [ "$now" -gt "$last_tick" ] || die 'monotonic clock did not advance'
            last_tick=$now
            elapsed=$((now-start))
            [ "$elapsed" -lt 850 ] || break
        done
        kill "$monitor_pid" 2>/dev/null || :
        wait "$monitor_pid" 2>/dev/null || :
        monitor_pid=
        after=$(pages_out)
        delta=unavailable
        if [ "$prior" != unavailable ] && [ "$after" != unavailable ] && [ "$after" -ge "$prior" ]; then
            delta=$((after-prior))
        fi
        writes_after=$(zram_writes "$mode") || die 'final ZRAM block counter unreadable'
        [ "$writes_after" -ge "$writes_before" ] || die 'ZRAM block counter reset during replicate'
        "$mode" || die 'swap state changed during replicate'
        printf 'END %s %s %s %s %s %s\n' "$mode" "$rep" "$batches" "$elapsed" "$delta" "$((writes_after-writes_before))"
    done
}
# Validate the installed workload, shell limits and telemetry before touching swap.
first_tick=$(ticks) || die 'uptime clock unavailable'
sample on preflight || die 'RAM or ZRAM memory telemetry unavailable or unsafe'
before_writes=$(zram_writes on) || die 'ZRAM block counters unreadable'
sleep 1 || die 'one-second sampler delay failed'
sleep_tick=$(ticks) || die 'uptime clock unreadable after sampler delay'
[ "$((sleep_tick-first_tick))" -ge 90 ] || die 'sampler delay or timing counter failed'
pair
next_tick=$(ticks) || die 'uptime clock unavailable after warm-up'
[ "$next_tick" -gt "$sleep_tick" ] || die 'timing counter did not advance during warm-up'
sample on preflight || die 'RAM or ZRAM memory telemetry unavailable or unsafe after warm-up'
after_writes=$(zram_writes on) || die 'ZRAM block counters unreadable after warm-up'
[ "$after_writes" -ge "$before_writes" ] || die 'ZRAM block counter regressed'
echo "Preflight passed: clock_cs=$first_tick,$sleep_tick,$next_tick pswpout=$(pages_out) zram_writes=$before_writes,$after_writes"
reserve=180224  # 2 x 48 MiB worker ceilings plus 80 MiB for the running router.
on || die 'swap topology changed during preflight'
# The warm-up workers have exited. Allow their transient memory to settle,
# then re-read both current swap use and available RAM at the original threshold.
attempt=0
while :; do
    on || die 'swap topology changed before admission'
    used=$(awk 'NR==2 && $1=="/dev/zram0" && $4~/^[0-9]+$/ {print $4; ok=1}
                END{exit !(NR==2 && ok)}' /proc/swaps) || die 'swap usage unavailable'
    mem=$(available)
    echo "Admission available_KiB=$mem swap_used_KiB=$used reserve_KiB=$reserve"
    [ "$mem" -le "$((used+reserve))" ] || break
    [ "$attempt" -lt 15 ] || die 'cannot safely page in ZRAM and retain workload reserve'
    attempt=$((attempt+1))
    sleep 2
done
restore=yes
# Independent time limit reinstates swap if the controller is killed in the off phase.
(trap '' HUP; sleep 100; if ! on; then ensure_on; fi) </dev/null >/dev/null 2>&1 & watch_pid=$!
/etc/init.d/zram stop
off || die 'ZRAM stop failed'
measure off
ensure_on || die 'ZRAM restoration failed'
kill "$watch_pid" 2>/dev/null || :; wait "$watch_pid" 2>/dev/null || :; watch_pid=
measure on
on || die 'final ZRAM check'
