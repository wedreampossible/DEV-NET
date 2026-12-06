#!/bin/sh
# The DHCP client publishes data only. The supervisor validates it before netifd sees it.
set -eu
umask 077
[ "$interface" = usb0 ]
case "$1" in
    deconfig|nak) rm -f "$LEASE_DIR/offer" ;;
    renew|bound)
        tmp=$(mktemp "$LEASE_DIR/offer.XXXXXX")
        trap 'rm -f "$tmp"' EXIT
        printf '%s\n' "$ip" "${subnet:-}" "${router:-}" "${dns:-}" > "$tmp"
        mv "$tmp" "$LEASE_DIR/offer"
        ;;
esac
