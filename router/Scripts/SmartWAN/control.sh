#!/bin/sh
set -eu
umask 077
base=/usr/libexec/wilko-smartwan
init=/etc/init.d/wilko-balance
live=/etc/config/firewall
state=/var/run/wilko-balance
die() { echo "$*" >&2; exit 1; }
publish() { cp -p "$1" "$2.wilko-new" && mv -f "$2.wilko-new" "$2"; }

wan_section() {
    uci -q show firewall | awk -F= '$1~/\.name$/ && $2=="\047wan\047" {sub(/\.name$/,"",$1); print $1; n++} END{exit n!=1}'
}
stage_firewall() {
    local action="$1" wan
    [ -z "$(uci changes firewall)" ] || die 'Uncommitted firewall changes'
    wan=$(wan_section)
    if [ "$action" = add_list ]; then
        [ "$(uci -q get "$wan.masq")" = 1 ] && [ "$(uci -q get "$wan.input")" = REJECT ] || die 'WAN policy differs'
    fi
    mkdir -p "$work/config" "$work/override" "$work/delta"
    cp -p "$live" "$work/firewall.source"
    cp -p "$work/firewall.source" "$work/config/firewall"
    edit() { uci -c "$work/config" -C "$work/override" -t "$work/delta" "$@"; }
    edit "$action" "$wan.device=usb0"
    edit commit firewall
}

if [ "${1:-}" = watch ]; then
    token="$2"
    sleep 600
    exec "$base/control.sh" expire "$token"
fi
exec 8>/var/run/wilko-balance-control.lock
flock -x 8
work=$(mktemp -d /tmp/wilko-balance-ctl.XXXXXX)
trap 'rm -rf "$work"' EXIT
case "${1:-}" in
    trial)
        [ ! -e "$base/pending" ] && [ ! -e "$base/confirmed" ] || die 'Already active'
        [ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ] || die 'Wrong board'
        [ "$(ip -4 route show default | head -1 | awk '{print $3,$5}')" = "198.51.100.1 phy0-sta0" ] || die 'Home default changed'
        [ -z "$(uci changes network)" ] || die 'Pending network edits'
        if uci -q show network | grep -Eq "('usb0'|^network.wilko_usb=)"; then die 'USB already managed'; fi
        if uci -q show firewall | grep -qw usb0; then die 'USB already assigned'; fi
        [ -z "$(ubus list 'network.interface.*' | sed -n '/^network\.interface\.wilko_usb$/p')" ] || die 'Interface name already used'
        ! nft list tables | grep -Fx 'table ip smartwan05' || die 'Routing table name occupied'
        for table in 20150 20160 20161; do
            [ -z "$(ip -4 route show table "$table" 2>/dev/null)" ] || die "Occupied routing table $table"
        done
        for pref in 5208 5209 20147 20148 20149 20150 20160; do
            [ -z "$(ip -4 rule show pref "$pref")" ] || die "Occupied rule $pref"
        done
        for opt in flow_offloading flow_offloading_hw; do
            [ "$(uci -q get firewall.@defaults[0].$opt || echo 0)" = 0 ] || die 'Flow offload enabled'
        done
        stage_firewall add_list
        cp -p "$work/firewall.source" "$base/firewall.before"
        cp -p "$work/config/firewall" "$base/firewall.trial"
        token=$(cat /proc/sys/kernel/random/uuid)
        deadline=$(( $(cut -d. -f1 /proc/uptime) + 600 ))
        printf '%s %s %s\n' "$(cat /proc/sys/kernel/random/boot_id)" "$token" "$deadline" > "$base/pending"
        # Independent of SSH and procd. The token invalidates timers from older trials.
        setsid /bin/sh "$base/control.sh" watch "$token" 8>&- </dev/null >/dev/null 2>&1 &
        cmp -s "$live" "$base/firewall.before" || die 'Firewall changed during preparation'
        "$init" enable 8>&-
        publish "$base/firewall.trial" "$live"
        fw4 check && fw4 reload && "$init" start 8>&- || {
            flock -u 8
            "$base/control.sh" rollback
            exit 1
        }
        echo 'Trial armed for ten minutes; use confirm to keep it or rollback to stop.'
        ;;
    confirm)
        [ -f "$base/pending" ] || die 'No trial to confirm'
        read -r boot token deadline < "$base/pending"
        [ "$boot" = "$(cat /proc/sys/kernel/random/boot_id)" ] && [ "$(cut -d. -f1 /proc/uptime)" -lt "$deadline" ] || die 'Trial expired'
        [ -s "$state/balanced-proof" ] || die 'No balanced-state observation in this trial'
        cmp -s "$base/pending" "$state/balanced-proof" || die 'Stale trial result'
        mv "$base/pending" "$base/confirmed"
        echo 'Confirmed; enabled at startup.'
        ;;
    rollback|expire)
        if [ "$1" = expire ]; then
            [ -f "$base/pending" ] && [ "$(cut -d' ' -f2 "$base/pending")" = "$2" ] || exit 0
        fi
        [ -f "$base/pending" ] || [ -f "$base/confirmed" ] || exit 0
        if ! "$init" stop 8>&-; then
            if "$init" running; then die 'Failed stopping supervisor'; fi
        fi
        # Wait for the worker's cleanup; recover after a crash using its ownership journal.
        mkdir -p "$state"
        exec 7>"$state/manager.lock"
        waits=0
        until flock -nx 7; do
            waits=$((waits+1))
            [ "$waits" -le 30 ] || die 'Supervisor is still running'
            sleep 1
        done
        "$base/manager.sh" cleanup 7>&- 9>&- </dev/null
        if cmp -s "$live" "$base/firewall.trial"; then
            publish "$base/firewall.before" "$live"
        elif ! cmp -s "$live" "$base/firewall.before"; then
            stage_firewall del_list
            cmp -s "$live" "$work/firewall.source" || die 'Firewall changed during restore'
            publish "$work/config/firewall" "$live"
        fi
        fw4 check && fw4 reload || die 'Firewall restore needs attention'
        "$init" disable
        rm -f "$base/pending" "$base/confirmed" "$state/balanced-proof"
        echo 'Native routing restored; SmartWAN disabled.'
        ;;
    *) die 'Use trial, confirm or rollback' ;;
esac
