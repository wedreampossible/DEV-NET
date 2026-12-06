#!/bin/sh
# Single writer: called synchronously by the procd supervisor.
set -eu
umask 077
base=$(dirname "$0")
. "$base/balance-lib.sh"
state=${BALANCE_STATE:-/var/run/wilko-balance}
mkdir -p "$state"
tables='20150 20160 20161'

stop_engine() {
    [ -e "$state/engine-owned" ] || return 0
    if nft list table ip smartwan05 2>/dev/null | grep -Fq 'comment "wilko-balance"'; then
        nft delete table ip smartwan05
    fi
    while read -r spec; do
        # Generated fixed rule arguments, with no shell evaluation.
        ip -4 rule del $spec 2>/dev/null || :
    done < "$state/rules"
    for t in $tables; do
        if ip -4 route show table "$t" >/dev/null 2>&1; then
            ip -4 route flush table "$t" proto 196
        fi
    done
    rm -f "$state/engine-owned" "$state"/rule.* "$state/current"
}

if [ "${1:-}" = stop ]; then stop_engine; exit; fi
[ "$#" -eq 3 ] && [ "$1" = apply ] || exit 2
home_gateway=$2
usb_gateway=$3
if [ -x /usr/libexec/wilko-uplink-policy ]; then
    decision=$(/usr/libexec/wilko-uplink-policy decision "$home_gateway" "$usb_gateway") || exit 1
    read -r home_percent allow_home allow_usb <<POLICY
$decision
POLICY
    [ "$allow_home" = 1 ] || home_gateway=-
    [ "$allow_usb" = 1 ] || usb_gateway=-
fi
emit_plan "$home_gateway" "$usb_gateway" > "$state/plan"
sed -n 's/^RULE rule add //p' "$state/plan" > "$state/rules.new"
sed -n 's/^IP //p' "$state/plan" > "$state/routes"
sed -n 's/^NFT //p' "$state/plan" > "$state/nft"
if [ ! -e "$state/engine-owned" ]; then
    ! nft list tables | grep -Fx 'table ip smartwan05' || exit 1
    for t in $tables; do
        [ -z "$(ip -4 route show table "$t" 2>/dev/null)" ] || exit 1
    done
    while read -r key pref rest; do
        [ -z "$(ip -4 rule show pref "$pref")" ] || exit 1
    done < "$state/rules.new"
    mv "$state/rules.new" "$state/rules"
    : > "$state/engine-owned"
else
    cmp -s "$state/rules" "$state/rules.new" || exit 1
fi
if nft list table ip smartwan05 > "$state/table" 2>/dev/null; then
    grep -Fq 'comment "wilko-balance"' "$state/table" || exit 1
else
    rm -f "$state/current"
fi
# Reserve both tables before admitting any flow to the classifier.
ip -4 -batch "$state/routes"
while read -r key pref rest; do
    rule=$(ip -4 rule show pref "$pref")
    if [ -z "$rule" ]; then
        ip -4 rule add pref "$pref" $rest
        ip -4 rule show pref "$pref" > "$state/rule.$pref"
    else
        [ -f "$state/rule.$pref" ] && [ "$rule" = "$(cat "$state/rule.$pref")" ] || exit 1
    fi
done < "$state/rules"
if ! cmp -s "$state/plan" "$state/current"; then
    nft -c -f "$state/nft"
    nft -f "$state/nft"
    cp "$state/plan" "$state/current"
    head -1 "$state/plan"
fi
