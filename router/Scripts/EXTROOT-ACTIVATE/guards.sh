# GL-AXT1800 authorization envelope. Source from the release entry point.
# All names in procfs, sysfs, devtmpfs and UCI are fixed production names.
g_die() { printf 'HOLD guard: %s\n' "$*" >&2; exit 1; }
g_map() {
    awk -v state="$1" -v mp=/tmp/wilko-r009-work/p2 \
        -f /tmp/wilko-r009-release/mounts.awk /proc/self/mountinfo ||
        g_die "mount topology ($1)"
}
g_boot() {
    local boot
    IFS= read -r boot < /proc/sys/kernel/random/boot_id || g_die 'boot ID unreadable'
    case "$boot" in ????????-????-????-????-????????????) ;; *) g_die 'boot ID shape';; esac
    case "$boot" in *[!a-f0-9-]*|00000000-0000-0000-0000-000000000000) g_die 'boot ID contents';; esac
    printf '%s\n' "$boot"
}
g_private() {
    local line
    [ -d "$1" ] && [ ! -L "$1" ] || g_die "private directory $1"
    line=$(ls -ldn "$1") || g_die 'directory ownership unavailable'
    printf '%s\n' "$line" | awk 'NR==1 && $1=="drwx------" && $3=="0" && $4=="0" {ok=1}
        END {exit !(NR==1 && ok)}' || g_die "private owner/mode $1"
}
g_pretmp() {
    [ "$(id -u)" = 0 ] || g_die 'root required'
    [ "$(readlink -f /tmp)" = /tmp ] || g_die 'redirected tmp'
    g_private /tmp/wilko-r009-release
    G_MAP=$(g_map none) || g_die 'bootstrap mount topology'
    G_BASE=${G_MAP% *}
    G_BOOT=$(g_boot) || g_die 'bootstrap boot ID'
    # Boot authenticated by the ROUND-010 baseline and both ROUND-011 live inspections.
    # Accepting a later boot requires review and a newly authenticated release.
    [ "$G_BOOT" = '1b7ce9ae-7898-4e77-b188-505c0a51fa80' ] ||
        g_die 'initial boot ID differs from verified ROUND-011'
    G_MID=-
    export G_BASE G_BOOT G_MID
}
g_paths() {
    local map
    case "$1" in none|ro|rw) ;; *) g_die 'unknown mount state';; esac
    [ "$(g_boot)" = "$G_BOOT" ] || g_die 'boot ID changed'
    map=$(g_map "$1") || g_die "mount identity ($1)"
    [ "${map% *}" = "$G_BASE" ] && [ "${map##* }" = "$G_MID" ] || g_die "mount ID changed ($1)"
    g_private /tmp/wilko-r009-work
    case "$1" in none) g_private /tmp/wilko-r009-work/p2 ;; esac
}
g_recovery_node() {
    local parent volume attr devno node=/dev/ubi0_2 line identity
    parent=$(readlink -f /sys/class/ubi/ubi0) || g_die 'UBI recovery volume path'
    case "$parent" in /sys/devices/*/ubi0) ;; *) g_die 'UBI recovery volume path';; esac
    volume=$(readlink -f /sys/class/ubi/ubi0_2) || g_die 'UBI recovery volume path'
    [ "$volume" = "$parent/ubi0_2" ] && [ -d "$volume" ] || g_die 'UBI recovery volume path'
    for attr in "$volume/name" "$volume/dev"; do
        [ -f "$attr" ] && [ ! -L "$attr" ] || g_die 'UBI recovery sysfs attribute'
    done
    awk '$0=="rootfs_data" {ok=1} END {exit !(NR==1 && ok)}' "$volume/name" ||
        g_die 'internal UBI volume name'
    devno=$(awk -F: '
        $0 ~ /^[1-9][0-9]*:(0|[1-9][0-9]*)$/ && $1<=4095 && $2<=1048575 {number=$0}
        END {if(NR!=1 || number=="") exit 1; print number}' "$volume/dev") ||
        g_die 'UBI recovery sysfs device number'
    [ ! -L "$node" ] && [ -c "$node" ] || g_die 'UBI recovery character device'
    line=$(ls -ldn "$node") || g_die 'UBI recovery character device'
    printf '%s\n' "$line" | awk -v pair="$devno" -v node="$node" '
        BEGIN {sub(/:/,",",pair)}
        substr($1,1,1)=="c" && ($5 $6)==pair && $NF==node {ok=1}
        END {exit !(NR==1 && ok)}' || g_die 'UBI recovery device number'
    identity="$volume:$devno"
    [ -z "$G_RECOVERY" ] || [ "$identity" = "$G_RECOVERY" ] || g_die 'UBI recovery identity changed'
    G_RECOVERY=$identity
    export G_RECOVERY
}
g_board() {
    local board pair value
    [ "$(uname -rm)" = '6.12.112 aarch64' ] || g_die 'kernel or architecture'
    board=$(ubus call system board) || g_die 'board query'
    for pair in board_name=glinet,gl-axt1800 release.version=25.12.6 \
        release.revision=r33311-981c978eff release.target=qualcommax/ipq60xx; do
        value=$(printf '%s\n' "$board" | jsonfilter -e "@.${pair%%=*}") || g_die 'board metadata'
        [ "$value" = "${pair#*=}" ] || g_die "board metadata ${pair%%=*}"
    done
    g_recovery_node
    awk 'NR==1 && $1=="Filename" && $2=="Type" && $3=="Size" && $4=="Used" && $5=="Priority" {ok=1}
        END {exit !(ok && NR==1)}' /proc/swaps || g_die 'active or unreadable swap'
    for value in index metacopy nfs_export; do
        [ "$(cat "/sys/module/overlay/parameters/$value")" = N ] || g_die "OverlayFS feature $value"
    done
}
g_node() {
    local line
    line=$(ls -ldn "/dev/$1") || g_die "missing device $1"
    printf '%s\n' "$line" | awk -v minor="$2" 'NR==1 && substr($1,1,1)=="b" &&
        $5=="179," && $6==minor && $NF ~ /^\/dev\/mmcblk0(p[123])?$/ {ok=1}
        END {exit !(NR==1 && ok)}' || g_die "block device number $1"
}
g_signature() { hexdump -v -s "$2" -n "$3" -e '1/1 "%02x"' "$1"; }
g_card() {
    local disk dev n p sp start end previous geom expect uuid off flags cid lines
    disk=$(readlink -f /sys/class/block/mmcblk0) || g_die 'card parent unavailable'
    case "$disk" in /sys/devices/*/block/mmcblk0) ;; *) g_die 'card parent path';; esac
    [ "$(cat "$disk/dev")" = '179:0' ] && [ "$(cat "$disk/size")" = 499744768 ] &&
        [ "$(cat "$disk/queue/logical_block_size")" = 512 ] || g_die 'card geometry'
    g_node mmcblk0 0
    cid=$(cat "$disk/device/cid") || g_die 'card identity unavailable'
    [ "${#cid}" -eq 32 ] || g_die 'card identity length'
    case "$cid" in *[!0-9a-f]*) g_die 'card identity encoding';; esac
    for dev in /sys/class/block/*; do
        case "${dev##*/}" in
            loop*) [ ! -e "$dev/loop/backing_file" ] || g_die 'active loop disk';;
            mmcblk0|mmcblk0p[123]|mtdblock[0-9]*|ubiblock0_1) ;;
            *) g_die 'unexpected storage device';;
        esac
    done
    previous=1
    geom="$disk:$cid"
    for n in 1 2 3; do
        p="mmcblk0p$n"; sp="/sys/class/block/$p"
        [ "$(readlink -f "$sp")" = "$disk/$p" ] && [ "$(cat "$sp/partition")" = "$n" ] &&
            [ "$(cat "$sp/dev")" = "179:$n" ] || g_die "partition parent or identity p$n"
        g_node "$p" "$n"
        case "$n" in
            1) expect=4194304;  uuid=04e65c1843da46c391c38e09e1344fc8; off=1036;;
            2) expect=67108864; uuid=3907d375a57b4b1c9eaab600c1f13d85; off=1128;;
            3) expect=428437504; uuid=8f5a6e7f30cb45cba3fea4be34ddeb82; off=1128;;
        esac
        start=$(cat "$sp/start") || g_die "partition start p$n"
        case "$start" in ''|0*|*[!0-9]*) g_die "partition start p$n";; esac
        [ "${#start}" -le 9 ] && [ "$start" -ge "$previous" ] &&
            [ "$(cat "$sp/size")" = "$expect" ] || g_die "partition geometry p$n"
        end=$((start+expect))
        [ "$end" -le 499744768 ] || g_die "partition overrun p$n"
        previous=$end; geom="$geom:$start"
        [ "$(g_signature "/dev/$p" "$off" 16)" = "$uuid" ] || g_die "partition UUID p$n"
        if [ "$n" = 1 ]; then
            [ "$(g_signature "/dev/$p" 4086 10)" = 53574150535041434532 ] || g_die 'swap signature'
        else
            [ "$(g_signature "/dev/$p" 1080 2)" = 53ef ] || g_die "ext signature p$n"
            flags=$(g_signature "/dev/$p" 1120 1) || g_die 'ext4 flags'
            case "$flags" in [0-9a-f][0-9a-f]) ;; *) g_die 'ext4 feature encoding';; esac
            [ $((0x$flags & 64)) -eq 64 ] || g_die "ext4 extents p$n"
            if [ "$n" = 2 ] && [ "$1" = none ]; then
                [ $((0x$flags & 4)) -eq 0 ] && [ "$(g_signature "/dev/$p" 1082 2)" = 0100 ] ||
                    g_die 'p2 requires journal replay or filesystem repair'
            fi
        fi
    done
    [ -z "$G_CARD" ] || [ "$geom" = "$G_CARD" ] || g_die 'card identity changed'
    case "$geom" in *:2048:4196352:71305216) ;; *) g_die "partition starts differ from ROUND-010";; esac
    G_CARD=$geom
    export G_CARD
    lines=$(block info) || g_die 'block enumeration'
    printf '%s\n' "$lines" | awk '
      BEGIN {
        uuid[1]="04e65c18-43da-46c3-91c3-8e09e1344fc8"; uuid[2]="3907d375-a57b-4b1c-9eaa-b600c1f13d85"
        uuid[3]="8f5a6e7f-30cb-45cb-a3fe-a4be34ddeb82"
      }
      {
        u=""; fs=""
        for(i=2;i<=NF;i++){
          if($i~/^UUID="/){ if(u!="") bad=1; u=substr($i,7,length($i)-7) }
          if($i~/^TYPE="/){ if(fs!="") bad=1; fs=substr($i,7,length($i)-7) }
        }
        if($1=="/dev/ubi0_2:"){ if(fs!="ubifs") bad=1; ubi++ }
        for(n=1;n<=3;n++) {
          dev="/dev/mmcblk0p" n ":"
          if(u==uuid[n] || $1==dev){
            if(u!=uuid[n] || $1!=dev || fs!=(n==1?"swap":"ext4")) bad=1
            count[n]++
          }
        }
      }
      END {exit !(ubi==1 && count[1]==1 && count[2]==1 && count[3]==1 && !bad)}' ||
        g_die 'ambiguous or inconsistent block signatures'
}
g_effective() {
    local file changes named literal
    [ -f /etc/config/fstab ] && [ ! -L /etc/config/fstab ] || g_die 'fstab type'
    for file in fstab network wireless firewall dhcp; do
        [ ! -e "/tmp/.uci/$file" ] && [ ! -L "/tmp/.uci/$file" ] &&
            [ ! -e "/var/run/uci/$file" ] && [ ! -L "/var/run/uci/$file" ] || g_die 'pending UCI or override'
    done
    changes=$(uci -q changes) || g_die 'UCI changes query'
    [ -z "$changes" ] || g_die 'pending UCI changes'
    named=$(uci -s -N export fstab) || g_die 'effective UCI export'
    literal=$(uci -s -N export /etc/config/fstab) || g_die 'literal UCI export'
    [ -n "$literal" ] && [ "$named" = "$literal" ] || g_die 'effective policy differs from serialized file'
    if [ -e /etc/fstab ] || [ -L /etc/fstab ]; then
        [ -f /etc/fstab ] && [ ! -L /etc/fstab ] &&
            awk '!/^[[:space:]]*(#|$)/ {exit 1}' /etc/fstab || g_die 'traditional fstab'
    fi
}
g_packages() {
    awk 'BEGIN {RS=""; FS="\n"; v["block-mount"]="2026.05.23~16718b6e-r1";v["rsync"]="3.5.2-r1";
        v["libacl"]="2.3.2-r2";v["libattr"]="2.5.2-r3";v["libpopt0"]="1.19-r1"
        ucode="2026.07.09~b885dd0f-r3"
        v["ucode"]=v["libucode20230711"]=v["ucode-mod-fs"]=v["ucode-mod-digest"]=ucode}
        {p="";version=""; for(i=1;i<=NF;i++){if($i~/^P:/) p=substr($i,3); if($i~/^V:/) version=substr($i,3)}
         if(p in v){if(v[p]!=version) bad=1; n[p]++}}
        END {for(p in v) if(n[p]!=1) bad=1; exit bad}' /lib/apk/db/installed || g_die 'prerequisite versions'
}
g_init() {
    [ "$1" = /tmp/wilko-r009-work ] && [ "$2" = /tmp/wilko-r009-work/p2 ] || g_die 'unexpected work area'
    G_CARD=
    G_RECOVERY=
    g_check none
    g_packages
    local d
    for d in /overlay /overlay/upper /overlay/work /etc/config; do
        [ -d "$d" ] && [ ! -L "$d" ] || g_die "unexpected directory $d"
    done
    [ ! -L /rwm ] && { [ ! -e /rwm ] || { [ -d /rwm ] && [ -z "$(ls -A /rwm)" ]; }; } ||
        g_die 'internal recovery mountpoint occupied'
}
g_check() {
    g_paths "$1"
    g_board
    g_card "$1"
    g_effective
    g_paths "$1"
}
g_mount() {
    local options map
    case "$1" in ro) options=ro,noload;; rw) options=rw;; *) g_die 'bad p2 mount transition';; esac
    g_check none
    [ -z "$(ls -A /tmp/wilko-r009-work/p2)" ] || g_die 'covered mountpoint contents'
    if [ "$1" = ro ]; then
        e2fsck -fn /dev/mmcblk0p2 || g_die 'offline filesystem check'
        g_check none
    fi
    mount -t ext4 -o "$options" /dev/mmcblk0p2 /tmp/wilko-r009-work/p2 || g_die 'mount p2'
    # Discover the new mount only after full source/type/root/parent/option validation.
    map=$(g_map "$1") || g_die "new mount identity ($1); leave mounted for inspection"
    [ "${map% *}" = "$G_BASE" ] || g_die 'base mounts changed on mount'
    G_MID=${map##* }
    g_check "$1"
}
g_umount() {
    case "$1" in ro|rw) ;; *) g_die 'bad p2 unmount transition';; esac
    g_check "$1"
    umount /tmp/wilko-r009-work/p2 || g_die 'unmount p2'
    G_MID=-
    g_check none
}
