#!/bin/sh
# Called over authenticated SSH on a freshly flashed spare.
set -eu
umask 077
export LC_ALL=C
state=/etc/devnet-unit
nas=/mnt/devnet
anchor=/tmp/devnet-files
die() { echo "$*" >&2; exit 1; }
. /rom/usr/share/devnet/wizard/platform.sh
platform_check
enrollment_lock() { exec 9>/var/lock/devnet-enrollment; flock -n 9 || die "Another setup is running."; }
uuid() { block info "$1" 2>/dev/null | sed -n 's/.* UUID="\([^"]*\)".*/\1/p'; }
mounted() {
    # Require a single writable ext4 root mount and the expected block device.
    devno=$(cat "/sys/class/block/${2##*/}/dev") || return 1
    awk -v m="$1" -v d="$devno" '$5==m{n++; if($3==d && $4=="/" && $6 ~ /(^|,)rw(,|$)/ && $(NF-2)=="ext4") ok++} END {exit !(n==1 && ok==1)}' /proc/self/mountinfo
}
storage() {
    [ -f "$state/layout" ] && select_card || return 1
    read -r saved ext data unit <"$state/layout"
    [ "$saved" = "$cid" ] && mounted /overlay "$partition1" && mounted "$nas" "$partition2" &&
        [ "$(uuid "$partition1")" = "$ext" ] && [ "$(uuid "$partition2")" = "$data" ]
}
card_nodes() {
    echo "$disk"
    for sys in /sys/class/block/${disk##*/}/*; do
        [ -f "$sys/partition" ] && echo "/dev/${sys##*/}"
    done
    return 0
}
safe_card() {
    select_card || die "Insert the fresh microSD."
    [ "$cid" = "$1" ] && [ "${#cid}" = 32 ] || die "Card identity changed."
    case "$cid" in *[!a-fA-F0-9]*) die "Invalid card identity.";; esac
    internal_boot || die "Storage setup requires boot from the spare's internal flash."
    [ "$(cat /sys/class/block/${disk##*/}/ro)" = 0 ] || die "Read-only card."
    for node in $(card_nodes); do
        [ -b "$node" ] || continue
        sys=/sys/class/block/${node##*/}
        devno=$(cat "$sys/dev")
        awk -v d="$devno" '$3==d {exit 1}' /proc/self/mountinfo || die "The card is mounted."
        awk -v d="$node" '$1==d {exit 1}' /proc/swaps || die "The card has active swap."
        [ -z "$(ls -A "$sys/holders")" ] || die "The card is in use."
    done
}
pin() {
    storage || return 1
    mkdir -p "$anchor"
    [ ! -L "$anchor" ] || return 1
    if ! mounted "$anchor" "$partition2"; then
        awk -v p="$anchor" '$5==p {exit 1}' /proc/self/mountinfo || return 1
        [ -z "$(ls -A "$anchor")" ] || return 1
        mount -o bind "$nas" "$anchor" || return 1
    fi
    mounted "$anchor" "$partition2" || return 1
    awk -v a="$anchor/" -v n="$nas/" 'index($5,a)==1 || index($5,n)==1 {exit 1}' /proc/self/mountinfo
}
prepare() {
    [ "$#" = 2 ] || die "Card and unit name required."
    case "$2" in ""|-*|*-|*[!a-z0-9-]*) die "Use a lowercase router name.";; esac
    [ "${#2}" -le 40 ] || die "Unit name too long."
    safe_card "$1"
    sectors=$(cat /sys/class/block/${disk##*/}/size)
    [ "$sectors" -ge 8388608 ] && [ "$sectors" -lt 4294967296 ] || die "Use a 4 GiB to 2 TiB card."
    mkdir -p "$state"
    if [ ! -f "$state/layout" ]; then
        # Refuse an existing Linux data/Extroot disk, even with a matching model.
        for n in $(card_nodes); do
            [ -b "$n" ] || continue
            fs=$(blkid -p -o value -s TYPE "$n" 2>/dev/null) || [ "$?" = 2 ] || die "Unable to identify card contents."
            case "$fs" in ""|vfat|exfat) :;; *) die "Existing $fs filesystem. Use a fresh card.";; esac
        done
        ext=$(cat /proc/sys/kernel/random/uuid); data=$(cat /proc/sys/kernel/random/uuid)
        printf '%s %s %s %s\n' "$cid" "$ext" "$data" "$2" >"$state/layout.new"
        mv "$state/layout.new" "$state/layout"; sync
    fi
    read -r saved ext data unit <"$state/layout"
    [ "$saved" = "$cid" ] && [ "$unit" = "$2" ] || die "This spare has a different card or name enrolled."
    if [ ! -e "$state/formatted" ]; then
        size=$((sectors / 2048 / 8))
        [ "$size" -ge 1024 ] || size=1024
        [ "$size" -le 32768 ] || size=32768
        parted -s "$disk" mklabel msdos mkpart primary ext4 1MiB "$((size+1))MiB" mkpart primary ext4 "$((size+1))MiB" 100%
        for i in $(seq 1 15); do [ -b "$partition2" ] && break; sleep 1; done
        safe_card "$1"
        mkfs.ext4 -q -F -m 1 -U "$ext" -L DEVNET-EXT "$partition1"
        mkfs.ext4 -q -F -m 0 -U "$data" -L DEVNET-DATA "$partition2"
        sync; touch "$state/formatted"
    fi
    [ "$(uuid "$partition1")" = "$ext" ] && [ "$(uuid "$partition2")" = "$data" ] || die "Formatted UUID mismatch."
    stage=$(mktemp -d /tmp/devnet-stage.XXXXXX)
    mkdir "$stage/ext" "$stage/cfg"
    trap 'umount "$stage/ext" 2>/dev/null || :; rmdir "$stage/ext" 2>/dev/null || :; rm -f "$stage/cfg/fstab"; rmdir "$stage/cfg" "$stage" 2>/dev/null || :' EXIT
    mount -t ext4 "$partition1" "$stage/ext"
    mkdir -p "$stage/ext/upper" "$stage/ext/work" "$nas"
    [ -z "$(ls -A "$nas")" ] || die "Data mountpoint is occupied."
    [ -z "$(ls -A "$stage/ext/work")" ] || die "Card already booted. Inspect before changing it."
    if [ -e /etc/config/fstab ]; then cp /etc/config/fstab "$stage/cfg/fstab"; else touch "$stage/cfg/fstab"; fi
    # On a fresh image there are no other enabled mounts for these paths.
    uci -c "$stage/cfg" -q delete fstab.devnet_ext || :
    uci -c "$stage/cfg" -q delete fstab.devnet_data || :
    # block detect seeds disabled placeholder mounts on a fresh OpenWrt boot.
    while :; do
        section=$(uci -c "$stage/cfg" show fstab | sed -n "s/^\(.*\)\.target='\(\/overlay\|\/mnt\/devnet\)'$/\1/p" | head -n 1)
        [ -n "$section" ] || break
        [ "$(uci -c "$stage/cfg" -q get "$section.enabled")" = 0 ] || die "Existing enabled mount configuration conflicts."
        uci -c "$stage/cfg" delete "$section"
    done
    uci -c "$stage/cfg" batch <<UCI
set fstab.devnet_ext=mount
set fstab.devnet_ext.target='/overlay'
set fstab.devnet_ext.uuid='$ext'
set fstab.devnet_ext.enabled='1'
set fstab.devnet_data=mount
set fstab.devnet_data.target='$nas'
set fstab.devnet_data.uuid='$data'
set fstab.devnet_data.options='rw,nodev,nosuid,noexec'
set fstab.devnet_data.enabled='1'
commit fstab
UCI
    uci set system.@system[0].hostname="$unit"; uci commit system
    /etc/init.d/fstab enable
    rsync -aHAXx --numeric-ids --delete /overlay/upper/ "$stage/ext/upper/"
    mismatch=$(rsync -aHAXxnic --numeric-ids --delete /overlay/upper/ "$stage/ext/upper/")
    [ -z "$mismatch" ] || die "Internal overlay changed during copy. Retry Prepare."
    cp "$stage/cfg/fstab" "$stage/ext/upper/etc/config/fstab"; sync
    cp "$stage/cfg/fstab" /etc/config/.devnet-fstab; mv /etc/config/.devnet-fstab /etc/config/fstab; sync
    echo "Card ready for the spare to reboot."
}
accounts() {
    pin || die "Both enrolled filesystems must be mounted after reboot."
    set +u
    . /lib/functions.sh
    group_add_next dn-studio >/dev/null
    gid=$(awk -F: '$1=="dn-studio"{print $3}' /etc/group)
    for u in dn-owner dn-studio; do
        user_exists "$u" || user_add "$u" "" "$gid" "$u" /nonexistent /bin/false
        [ "$(id -g "$u")" = "$gid" ] || die "Account conflict."
    done
    set -u
    for folder in PRIVATE STUDIO; do
        [ ! -L "$anchor/$folder" ] || die "Unexpected share symlink."
        mkdir -p "$anchor/$folder"
    done
    chown dn-owner:dn-studio "$anchor/PRIVATE"; chmod 0700 "$anchor/PRIVATE"
    chown dn-studio:dn-studio "$anchor/STUDIO"; chmod 2770 "$anchor/STUDIO"
    tmp=$(mktemp -d "$state/credentials.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    cat >"$tmp/input"
    awk 'NR<=2 && length($0)==24 && $0~/^[a-zA-Z0-9+\/]+==$/{print (NR==1?"dn-owner:":"dn-studio:")$0;ok++} END{exit !(ok==2 && NR==3)}' "$tmp/input" >"$tmp/smb"
    # The web verifier uses the same studio password as SMB.
    tail -n 1 "$tmp/input" >"$tmp/web"
    /usr/libexec/devnet-media unit-account "$anchor/STUDIO" "$tmp/web"
    mkdir -p /etc/ksmbd /etc/devnet-web
    chmod 0750 /etc/devnet-web; chown root:dn-studio /etc/devnet-web
    cp "$tmp/web" /etc/devnet-web/.studio; chmod 0640 /etc/devnet-web/.studio; chown root:dn-studio /etc/devnet-web/.studio
    mv /etc/devnet-web/.studio /etc/devnet-web/login-studio.json
    /usr/libexec/devnet-media unit-cert /etc/devnet-web
    chown root:dn-studio /etc/devnet-web/studio.pem; chmod 0640 /etc/devnet-web/studio.pem
    cp "$tmp/smb" /etc/ksmbd/.devnet-db; mv /etc/ksmbd/.devnet-db /etc/ksmbd/ksmbdpwd.db
    cp /rom/usr/share/devnet/wizard/ksmbd.conf /etc/ksmbd/.devnet-cfg; mv -f /etc/ksmbd/.devnet-cfg /etc/ksmbd/ksmbd.conf
    uci batch <<'UCI'
set firewall.dn_tailscale=zone
set firewall.dn_tailscale.name='dntail'
set firewall.dn_tailscale.device='tailscale0'
set firewall.dn_tailscale.input='REJECT'
set firewall.dn_tailscale.output='ACCEPT'
set firewall.dn_tailscale.forward='REJECT'
set firewall.dn_files=rule
set firewall.dn_files.src='dntail'
set firewall.dn_files.proto='tcp'
set firewall.dn_files.dest_port='445 9443'
set firewall.dn_files.target='ACCEPT'
commit firewall
UCI
    fw4 check && /etc/init.d/firewall reload || die "Firewall check failed."
    /etc/init.d/tailscale enable; /etc/init.d/tailscale start
    touch "$state/enabled"; /etc/init.d/devnet-shares enable; /etc/init.d/devnet-shares restart
    echo "Authenticated shares configured."
}
ip_tail() { ip -4 -o address show dev tailscale0 2>/dev/null | awk 'NR==1{split($4,a,"/");print a[1]}'; }
inspect() {
    echo "board=$(cat /tmp/sysinfo/board_name)"
    echo "hostname=$(uci get system.@system[0].hostname)"
    if select_card; then echo "card=$cid"; echo "sectors=$(cat /sys/class/block/${disk##*/}/size)"; fi
    if storage; then echo "storage=online"; elif [ -f "$state/layout" ]; then echo "storage=pending"; else echo "storage=fresh"; fi
    echo "tail=$(ip_tail)"
    [ ! -f "$state/enabled" ] || echo "accounts=ready"
    [ ! -f /tmp/devnet-shares-online ] || echo "shares=online"
    [ ! -f "$state/layout" ] || awk '{print "unit="$4}' "$state/layout"
}
case "${1:-}" in
 inspect) inspect;;
 prepare) shift; enrollment_lock; prepare "$@";;
 reboot-card) enrollment_lock; internal_boot && select_card && [ -f "$state/formatted" ] && read -r saved ext data unit <"$state/layout" && [ "$cid" = "$saved" ] && [ "$(uuid "$partition1")" = "$ext" ] && [ "$(uci -q get fstab.devnet_ext.uuid)" = "$ext" ] || die "Card not ready"; sync; reboot;;
 accounts) enrollment_lock; accounts;;
 login) storage && [ -f "$state/enabled" ] || die "Configure storage and shares first."; read -r saved ext data unit <"$state/layout"; exec tailscale up --hostname="$unit" --netfilter-mode=off --accept-routes=false --accept-dns=false;;
 sync-read)
    pin && [ -e "$state/enabled" ] || die "Enroll storage first."
    enrollment_lock; dir=/etc/devnet-sync; mkdir -p "$dir"; chmod 0700 "$dir"
    if [ ! -f "$dir/config.xml" ]; then
        STNODEFAULTFOLDER=1 syncthing generate --home="$dir" >&2
        chown -R dn-studio:dn-studio "$dir"
    fi
    if [ ! -f "$state/my-sync-id" ]; then
        syncthing device-id --home="$dir" >"$state/.sync-id"
        grep -Eq '^[A-Z2-7]{7}(-[A-Z2-7]{7}){7}$' "$state/.sync-id" || die "Invalid sync identity."
        mv "$state/.sync-id" "$state/my-sync-id"
    fi
    cat "$dir/config.xml";;
 sync-id) cat "$state/my-sync-id";;
 fingerprint) exec /usr/libexec/devnet-media unit-fingerprint /etc/devnet-web;;
 sync-write)
    pin && [ -e "$state/enabled" ] || die "Enroll storage first."
    enrollment_lock; [ -n "$(ip_tail)" ] || die "Sign into Tailscale first."
    peer=${2:-}
    echo "$peer" | awk -F. 'NF==4 && $1==100 && $2>=64 && $2<=127 && $3>=0 && $3<=255 && $4>=0 && $4<=255 && $0~/^[0-9.]+$/{ok=1}END{exit !ok}' || die "Invalid peer address"
    dir=/etc/devnet-sync; [ -f "$dir/cert.pem" ] || die "Missing local sync identity"
    tmp=$(mktemp "$dir/.new.XXXXXX"); trap 'rm -f "$tmp"' EXIT; cat >"$tmp"
    [ -s "$tmp" ] || die "Empty pairing configuration"
    uci batch <<UCI
set firewall.dn_sync=rule
set firewall.dn_sync.src='dntail'
set firewall.dn_sync.src_ip='$peer'
set firewall.dn_sync.dest_port='22000'
set firewall.dn_sync.proto='tcp'
set firewall.dn_sync.target='ACCEPT'
commit firewall
UCI
    fw4 check && /etc/init.d/firewall reload || die "Firewall check failed."
    /etc/init.d/devnet-workers stop || :
    chown dn-studio:dn-studio "$tmp"; mv "$tmp" "$dir/config.xml"; touch "$state/sync-enabled"
    /etc/init.d/devnet-workers start ;;
 check) pin;;
 *) die "Unknown setup action";;
esac
