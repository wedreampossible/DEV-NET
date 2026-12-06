#!/bin/bash
# Standalone diagnostic. All output files are created on wilko-pc.
set -eu
umask 077
cd -- "$(dirname -- "$0")/.."
[[ $# == 0 && $(hostname) == wilko-pc ]] || exit 2
log=$(mktemp Reports/round-010-state-XXXXXXXX.log)
echo "Private transcript: $PWD/$log"
run() {
    local route source identity trust known_fingerprints
    route=$(ip -4 route get 192.168.1.1) || return 1
    echo "$route"
    source=$(awk 'NR==1 {
        for(i=1;i<NF;i++) {if($i=="dev") dev=$(i+1); if($i=="src") src=$(i+1); if($i=="via") indirect=1}
        if ($1=="192.168.1.1" && dev=="enx6c1ff7704846" && !indirect && src~/^192\.168\.1\.[0-9]+$/) print src
    }' <<< "$route")
    [[ -n "$source" ]] || { echo 'Direct wired route unavailable'; return 1; }
    identity=$HOME/.ssh/wilko-openwrt
    trust=$HOME/.ssh/known_hosts
    known_fingerprints=$(ssh-keygen -F 192.168.1.1 -f "$trust" | ssh-keygen -lf -) || return 1
    awk '$2=="SHA256:EDUE2zu/MB+8zu9AHvkGna7gtracMbi9ldolz+1rsS8" && $NF=="(ED25519)" {ok=1}
        END{exit !ok}' <<< "$known_fingerprints" || { echo 'Saved host fingerprint mismatch'; return 1; }
    ssh -4 -T -F /dev/null -b "$source" -i "$identity" -o "UserKnownHostsFile=$trust" \
        -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes -o UpdateHostKeys=no \
        -o HostKeyAlgorithms=ssh-ed25519 -o BatchMode=yes -o IdentitiesOnly=yes \
        -o PreferredAuthentications=publickey -o ForwardAgent=no -o ClearAllForwardings=yes \
        -o ConnectTimeout=6 root@192.168.1.1 'sh -s' < Scripts/round-010-state-device.sh
    local ssh_status=$?
    echo "SSH exit $ssh_status"
    return "$ssh_status"
}
status=0
{
    date -u '+%FT%TZ'
    run || status=$?
    date -u '+%FT%TZ'
} > "$log" 2>&1
if [[ $status == 0 ]] && ! grep -Fxq 'END same-boot state inspection' "$log"; then status=1; fi
echo "Collector exit $status"
exit "$status"
