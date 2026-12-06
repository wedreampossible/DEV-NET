#!/bin/sh
set -eu
umask 077
base=$(dirname "$0")
. "$base/balance-lib.sh"
state=/var/run/wilko-balance
mkdir -p "$state"
if [ "${1:-}" != cleanup ]; then
    exec 9>"$state/manager.lock"
    flock -n 9 || exit 1
fi
dhcp_pid=''
home_state='-,0,0,-'
cell_state='-,0,0,-'

usb_object() {
    ubus list 'network.interface.*' | sed -n '/^network\.interface\.wilko_usb$/p'
}

remove_lease() {
    [ -f "$state/net-owned" ] || return 0
    if usb_object | grep -qx network.interface.wilko_usb; then
        ubus call network.interface.wilko_usb remove > /dev/null
        local n=0
        while usb_object | grep -qx network.interface.wilko_usb; do
            n=$((n+1)); [ "$n" -lt 5 ] || return 1
            sleep 1
        done
    fi
    rm -f "$state/net-owned" "$state/active-lease"
}

stop_phone() {
    "$base/balance-engine.sh" stop
    if [ -n "$dhcp_pid" ]; then
        kill "$dhcp_pid" 2>/dev/null || :
        wait "$dhcp_pid" 2>/dev/null || :
        dhcp_pid=''
    elif [ -s "$state/lease/pid" ]; then
        # Recover an orphan from an ungraceful supervisor exit.
        local pid
        pid=$(cat "$state/lease/pid")
        if [ -r "/proc/$pid/cmdline" ] && tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$state/lease/pid"; then
            kill "$pid" 2>/dev/null || :
            local i=0
            while [ -e "/proc/$pid" ]; do
                i=$((i+1)); [ "$i" -lt 5 ] || return 1
                sleep 1
            done
        fi
    fi
    remove_lease
    if [ -f "$state/link" ]; then
        local index v6
        read -r index v6 < "$state/link"
        if [ "$(cat /sys/class/net/usb0/ifindex 2>/dev/null)" = "$index" ]; then
            ip link set dev usb0 down
            printf '%s\n' "$v6" > /proc/sys/net/ipv6/conf/usb0/disable_ipv6
        fi
    fi
    rm -f "$state/link" "$state/lease/pid" "$state/lease/offer"
    cell_state='-,0,0,-'
}

phone_index() {
    local dev=${USB_ID_DIR:-/sys/class/net/usb0/device}
    [ "$(cat "$dev/../idVendor" 2>/dev/null)" = 22d9 ] || return 1
    [ "$(cat "$dev/../product" 2>/dev/null)" = 'OnePlus 15' ] || return 1
    case "$(readlink -f "$dev/driver")" in */rndis_host|*/cdc_ether|*/cdc_ncm) ;; *) return 1 ;; esac
    cat /sys/class/net/usb0/ifindex 2>/dev/null
}

wan_ready() {
    nft -n list chain inet fw4 input | grep -E 'iifname .*"usb0".*jump input_wan' >/dev/null &&
    nft -n list chain inet fw4 srcnat | grep -E 'oifname .*"usb0".*jump srcnat_wan' >/dev/null &&
    nft -n list chain inet fw4 srcnat_wan | grep -qw masquerade
}

start_phone() {
    local index="$1"
    [ ! -e /sys/class/net/usb0/master ] && [ -z "$(ip -o addr show dev usb0)" ] || return 1
    [ "$(( $(cat /sys/class/net/usb0/flags) & 1 ))" -eq 0 ] || return 1
    [ -z "$(usb_object)" ] || return 1
    [ -z "$(uci -q get network.wilko_usb)" ] || return 1
    printf '%s %s\n' "$index" "$(cat /proc/sys/net/ipv6/conf/usb0/disable_ipv6)" > "$state/link" || return 1
    echo 1 > /proc/sys/net/ipv6/conf/usb0/disable_ipv6 || return 1
    ip link set dev usb0 up || return 1
    mkdir -p "$state/lease" || return 1
    LEASE_DIR="$state/lease" udhcpc -f -R -i usb0 -p "$state/lease/pid" -s "$base/lease-event.sh" 9>&- &
    dhcp_pid=$!
}

sync_lease() {
    local status
    ip -4 route show table main > "$state/main"
    if [ ! -f "$state/lease/offer" ] ||
       ! awk -f "$base/lease.awk" "$state/lease/offer" "$state/main" > "$state/wanted"; then
        "$base/balance-engine.sh" stop
        remove_lease
        return
    fi
    if ! cmp -s "$state/wanted" "$state/active-lease" ||
       [ -z "$(usb_object)" ]; then
        "$base/balance-engine.sh" stop
        remove_lease
        [ -z "$(usb_object)" ] || return 1
        : > "$state/net-owned"
        ubus call network add_dynamic "$(cat "$state/wanted")" > /dev/null
        cp "$state/wanted" "$state/active-lease"
        cell_state='-,0,0,-'
    fi
    status=$(ubus call network.interface.wilko_usb status)
    if [ "$(printf '%s' "$status" | jsonfilter -e '@.up')" != true ]; then
        "$base/balance-engine.sh" stop
        return
    fi
    home_state=$(sample phy0-sta0 "$home_state")
    cell_state=$(sample usb0 "$cell_state")
    # With no qualified USB uplink, native home routing also works when internet
    # probes are filtered. Avoid installing any classifier during attachment.
    if [ "${cell_state##*,}" = - ]; then
        "$base/balance-engine.sh" stop
    else
        "$base/balance-engine.sh" apply "${home_state##*,}" "${cell_state##*,}"
        if [ "${home_state##*,}" != - ] && [ -f "$base/pending" ]; then
            cp "$base/pending" "$state/balanced-proof"
        fi
    fi
}

if [ "${1:-}" = cleanup ]; then stop_phone; exit 0; fi
trap 'exit 0' INT TERM HUP
trap 'stop_phone' EXIT
stop_phone
while :; do
    index=$(phone_index) || index=''
    current=''
    if [ -e "$state/link" ]; then read -r current unused < "$state/link"; fi
    if [ -n "$current" ] && { [ "$current" != "$index" ] || ! wan_ready || ! kill -0 "$dhcp_pid" 2>/dev/null; }; then
        stop_phone
    fi
    if [ -n "$index" ] && wan_ready; then
        if [ ! -e "$state/link" ]; then
            if ! start_phone "$index"; then
                stop_phone
                sleep "$interval"
                continue
            fi
        fi
        if [ "$(( $(cat /sys/class/net/usb0/flags) & 1 ))" -eq 0 ]; then
            ip link set dev usb0 up
        fi
        sync_lease
    fi
    sleep "$interval"
done
