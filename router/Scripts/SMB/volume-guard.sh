#!/bin/sh
# Gate ksmbd on the two approved filesystems. Its export is a pinned bind mount.
set -eu
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
nas=/mnt/nas
export_dir=/tmp/wilko-smb-export
storage_ok() {
    awk '
        $5=="/" && $NF ~ /(^|,)upperdir=\/overlay\/upper(,|$)/ {root++}
        $5=="/overlay" && $3=="179:2" && $4=="/" && $6~/^rw(,|$)/ && $(NF-2)=="ext4" {p2++}
        $5=="/mnt/nas" {n++; if($3=="179:3" && $4=="/" && $6~/^rw(,|$)/ && $(NF-2)=="ext4" && $(NF-1)=="/dev/mmcblk0p3") p3++}
        index($5,"/mnt/nas/")==1 {bad++}
        END {exit !(root==1 && p2==1 && n==1 && p3==1 && !bad)}' /proc/self/mountinfo &&
        [ "$(hexdump -v -s 1128 -n 16 -e '1/1 "%02x"' /dev/mmcblk0p3)" = 8f5a6e7f30cb45cba3fea4be34ddeb82 ]
}
pinned() {
    awk -v path="$export_dir" '$5==path {n++; if($3=="179:3" && $4=="/shared" && $6~/^rw(,|$)/ && $(NF-2)=="ext4") ok++}
        END{exit !(n==1 && ok==1)}' /proc/self/mountinfo
}
firewall_ok() {
    rules=$(nft -n list chain inet fw4 wilko_smb_input) || return 1
    policy=/etc/wilko-smb/phone-input.nft
    if [ ! -e "$policy" ]; then
        # A dual-interface share must always have its phone policy.
        grep -Eq '^[[:space:]]*interfaces[[:space:]]*=[[:space:]]*br-lan[[:space:]]*$' /etc/ksmbd/ksmbd.conf &&
            printf '%s\n' "$rules" | grep -Fq 'iifname != "br-lan" tcp dport 445'
        return
    fi
    cmp -s "$policy" /etc/nftables.d/40-wilko-smb.nft || return 1
    expected=$(awk '{$1=$1; print}' "$policy")
    actual=$(printf '%s\n' "$rules" | sed -E '1d; $d; s/counter packets [0-9]+ bytes [0-9]+/counter/g' | awk '{$1=$1; print}')
    [ "$actual" = "$expected" ]
}
case "${1:-}" in
    storage) storage_ok ;;
    pin)
        storage_ok || exit 42
        [ -f /etc/wilko-smb/ready ] || exit 1
        [ "$(ubus call network.interface.lan status | jsonfilter -e '@.l3_device')" = br-lan ]
        firewall_ok
        [ "$(readlink -f "$nas/shared")" = "$nas/shared" ]
        cd "$nas/shared"
        ucode -e 'import * as fs from "fs"; let s=fs.stat("."); if(s?.type!="directory" || s.dev.major!=179 || s.dev.minor!=3) exit(1);'
        if ! pinned; then
            ! awk -v p="$export_dir" '$5==p{found=1}END{exit !found}' /proc/self/mountinfo || exit 1
            if [ ! -e "$export_dir" ]; then mkdir -m 000 "$export_dir"; fi
            [ ! -L "$export_dir" ] && [ -d "$export_dir" ] && [ -z "$(ls -A "$export_dir")" ]
            mount -o bind . "$export_dir"
        fi
        pinned
        ucode -e 'import * as fs from "fs"; let a=fs.stat("."), b=fs.stat(ARGV[0]); if(a.inode!=b.inode || a.dev.major!=b.dev.major || a.dev.minor!=b.dev.minor) exit(1);' "$export_dir"
        ;;
    serve)
        "$0" pin
        /usr/sbin/ksmbd.mountd --n & child=$!
        trap 'kill -TERM "$child" 2>/dev/null || :; wait "$child" || :; exit 0' TERM INT HUP
        while kill -0 "$child" 2>/dev/null; do
            if ! storage_ok || ! pinned; then
                [ ! -w /sys/class/ksmbd-control/kill_server ] || echo hard > /sys/class/ksmbd-control/kill_server
                kill -TERM "$child" 2>/dev/null || :
                wait "$child" || :
                exit 42
            fi
            sleep 5
        done
        wait "$child"
        ;;
    *) exit 2 ;;
esac
