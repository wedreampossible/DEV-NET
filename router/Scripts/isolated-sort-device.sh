# Stream with extroot-common.sh inside a single shell function over strict wired SSH.
set -eu
set -o pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 077
board=$(ubus call system board)
for pair in board_name=glinet,gl-axt1800 release.version=25.12.6 release.target=qualcommax/ipq60xx; do
    [ "$(printf '%s\n' "$board" | jsonfilter -e "@.${pair%%=*}")" = "${pair#*=}" ] || die 'board or release mismatch'
done
boot=$(cat /proc/sys/kernel/random/boot_id)
[ "$boot" = 1432d449-b865-45df-ac86-ec71db339ddc ] || die 'boot changed'
check_root
check_card
require_mount /overlay ext4 /dev/mmcblk0p2
require_mount /tmp tmpfs tmpfs
mounts=$(cat /proc/self/mountinfo)
swap_ok() {
    awk 'NR==2 && $1=="/dev/zram0" && $3==262140 {ok=1} END{exit !(ok && NR==2)}' /proc/swaps &&
        [ "$(cat /sys/block/zram0/disksize)" = 268435456 ]
}
available() { awk '$1=="MemAvailable:" {print $2}' /proc/meminfo; }
ticks() { awk '{printf "%.0f\n", $1*100}' /proc/uptime; }
writes() { awk 'NF>=11{print $5}' /sys/block/zram0/stat; }
swap_ok || die 'expected only 256 MiB of ZRAM swap'
[ "$(available)" -gt 180224 ] || die 'initial reserve below 176 MiB'
rootcg=/sys/fs/cgroup
[ -f "$rootcg/cgroup.controllers" ] && [ "$(id -u)" = 0 ] || die 'cgroup v2 required'
orig=$(cat "$rootcg/cgroup.subtree_control")
scratch=/tmp/wilko-isolated-sort
group=$rootcg/wilko-isolated-sort
[ ! -e "$group" ] || die 'test group already in use'
mkdir -m 700 "$scratch" || die 'test scratch already in use'
cd "$scratch"
export TMPDIR=$scratch
added=no owned=no mon= pid1= pid2=
cleanup() {
    rc=$?
    trap - EXIT HUP TERM INT
    set +e
    if [ -n "$mon" ]; then kill "$mon" 2>/dev/null; wait "$mon" 2>/dev/null; fi
    if [ "$owned" = yes ]; then
        echo 1 > "$group/cgroup.kill" || rc=1
        for worker_pid in "$pid1" "$pid2"; do
            if [ -n "$worker_pid" ]; then wait "$worker_pid"; fi
        done
        rmdir "$group" || rc=1
    fi
    if [ "$added" = yes ]; then echo -memory > "$rootcg/cgroup.subtree_control" || rc=1; fi
    rm -f input hash.1 hash.2 result.1 result.2 timeout lowram group.1 group.2
    cd /; rmdir "$scratch" || rc=1
    echo "FINAL_CONTROLLERS [$(cat "$rootcg/cgroup.subtree_control")]"
    cat /proc/swaps
    awk '$5=="/" || $5=="/overlay" || $3=="179:3" {print "FINAL_MOUNT", $0}' /proc/self/mountinfo
    df -Pk /overlay
    if ! swap_ok || [ "$(cat "$rootcg/cgroup.subtree_control")" != "$orig" ] ||
        [ -e "$group" ] || [ -e "$scratch" ] || [ "$(cat /proc/self/mountinfo)" != "$mounts" ] ||
        [ "$(cat /proc/sys/kernel/random/boot_id)" != "$boot" ]; then rc=1; fi
    echo "FINAL_EXIT $rc"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP TERM INT
echo "BOOT $boot INITIAL_CONTROLLERS [$orig] coordinator $(cat /proc/self/cgroup)"
case " $orig " in *' memory '*) ;; *) echo +memory > "$rootcg/cgroup.subtree_control"; added=yes;; esac
awk 'BEGIN{for(i=0;i<196608;i++) printf "GET asset/%05d response=%03d\n", (i*8191)%32768,200+i%4}' > input
printf '%s  input\n' 9a19a6debde525d030e3b528c804b9b33b31a88a7e45eafeb308440d51ee5e85 | sha256sum -c -
expected=e66c438eddf329e43a27026bbc2904e9a1057698fa3ff57be534f70db65b5a9c
# Only the shell that execs sort joins the group. The hash reader, timer and
# result recorder survive a group-local OOM and can verify a partial output.
worker() (
    id=$1
    start=$(ticks)
    rc=0
    sh -c '
        set -eu
        ulimit -v 49152
        [ "$(ulimit -v)" = 49152 ]
        echo "$$" > "$1/cgroup.procs"
        IFS= read -r cg < /proc/self/cgroup
        [ "$cg" = "0::/wilko-isolated-sort" ]
        echo "$cg" > "group.$2"
        exec busybox sort input
    ' sh "$group" "$id" | sha256sum > "hash.$id" || rc=$?
    end=$(ticks)
    read -r digest rest < "hash.$id"
    printf '%s %s %s %s\n' "$id" "$rc" "$((end-start))" "$digest" > "result.$id"
)
measure() {
    budget=$1 mode=$2 rep=$3
    swap_ok && [ "$(available)" -gt 131072 ] || die 'insufficient reserve or swap changed'
    mkdir "$group"; owned=yes
    for knob in memory.max memory.swap.max memory.current memory.peak memory.swap.peak memory.events.local cgroup.kill; do
        [ -f "$group/$knob" ] || die "missing workload control $knob"
    done
    limit=$((budget*1048576)); smax=0
    if [ "$mode" = on ]; then smax=$((48*1048576)); fi
    echo "$limit" > "$group/memory.max"
    echo "$smax" > "$group/memory.swap.max"
    [ "$(cat "$group/memory.max")" = "$limit" ] && [ "$(cat "$group/memory.swap.max")" = "$smax" ] &&
        [ "$(cat "$group/memory.oom.group")" = 0 ] || die 'limit readback failed'
    rm -f group.1 group.2 result.1 result.2 timeout lowram
    cat input > /dev/null
    before=$(writes)
    echo "LIMIT $budget $mode $rep $limit $smax"
    tick0=$(ticks)
    echo "BEGIN $budget $mode $rep"
    worker 1 & pid1=$!
    worker 2 & pid2=$!
    (
        while :; do
            free=$(available)
            mm=$(awk '{print $1,$3}' /sys/block/zram0/mm_stat)
            echo "SAMPLE $budget $mode $rep $free $mm"
            if [ "$free" -lt 81920 ]; then touch lowram; echo 1 > "$group/cgroup.kill"; exit; fi
            if [ "$(($(ticks)-tick0))" -ge 3000 ]; then touch timeout; echo 1 > "$group/cgroup.kill"; exit; fi
            sleep 1
        done
    ) & mon=$!
    wait "$pid1"; pid1=
    wait "$pid2"; pid2=
    elapsed=$(($(ticks)-tick0))
    echo "DONE $budget $mode $rep $elapsed"
    kill "$mon" 2>/dev/null || :; wait "$mon" 2>/dev/null || :; mon=
    [ ! -f lowram ] || die '80 MiB router reserve crossed'
    timedout=0; if [ -f timeout ]; then timedout=1; fi
    for id in 1 2; do
        [ "$(cat "group.$id")" = '0::/wilko-isolated-sort' ] || die 'worker isolation failed'
        read -r n rc dur digest < "result.$id"
        [ "$rc" != 0 ] || [ "$digest" = "$expected" ] || die 'incorrect completed output'
        echo "JOB $budget $mode $rep $n $rc $dur $digest"
    done
    oom=$(awk '$1=="oom_kill"{print $2}' "$group/memory.events.local")
    echo "METRICS $budget $mode $rep $(cat "$group/memory.peak") $(cat "$group/memory.swap.peak") $oom $(($(writes)-before)) $timedout"
    [ -z "$(cat "$group/cgroup.procs")" ] || die 'unexpected remaining processes'
    rmdir "$group"; owned=no
}
# Five paired repetitions per budget. Alternate the order of both conditions.
for rep in 1 2 3 4 5; do
    if [ $((rep % 2)) = 1 ]; then modes="off on"; budgets="48 16"; else modes="on off"; budgets="16 48"; fi
    for budget in $budgets; do for mode in $modes; do measure "$budget" "$mode" "$rep"; done; done
done
