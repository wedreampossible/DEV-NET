#!/bin/sh
set -u
online=/tmp/devnet-shares-online
stop(){
    rm -f "$online"
    /etc/init.d/devnet-workers stop >/dev/null 2>&1 || :
    /etc/init.d/ksmbd stop >/dev/null 2>&1 || :
}
trap 'stop; exit 0' TERM INT
previous=
while :; do
    if /usr/sbin/devnet-unit check >/dev/null 2>&1; then
        current=$(ip -4 -o addr show | awk '$2=="br-lan"||$2=="tailscale0"{print $2,$4}')
        if [ "$previous" != "$current" ] || [ ! -f "$online" ]; then
            stop
            if /etc/init.d/ksmbd start && /etc/init.d/devnet-workers start; then
                for i in 1 2 3 4 5; do
                    if awk '$2 ~ /:01BD$/ && $4=="0A"{ok=1} END{exit !ok}' /proc/net/tcp /proc/net/tcp6; then
                        touch "$online"; previous=$current; break
                    fi
                    sleep 1
                done
            fi
        fi
    elif [ -f "$online" ] || [ -n "$previous" ]; then
        stop; previous=
    fi
    sleep 5 & wait $!
done
