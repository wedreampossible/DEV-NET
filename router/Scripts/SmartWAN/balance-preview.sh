#!/bin/sh
# OpenWrt / BusyBox. Print a plan on a change in usable gateways; never apply it.
set -eu
. "$(dirname "$0")/balance-lib.sh"

home_state='-,0,0,-'
cell_state='-,0,0,-'
last=''
warmup=1
while :; do
    home_state=$(sample phy0-sta0 "$home_state")
    cell_state=$(sample usb0 "$cell_state")
    home=${home_state##*,}
    cell=${cell_state##*,}
    if [ "$warmup" -gt 0 ]; then
        warmup=0
    elif [ "$home,$cell" != "$last" ]; then
        emit_plan "$home" "$cell"
        last="$home,$cell"
    fi
    sleep "$interval"
done
