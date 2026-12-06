#!/bin/sh
# Run in wilko-pc's regular Xubuntu terminal.
set -eu
[ "$(hostname)" = wilko-pc ] || { echo "Run this on wilko-pc."; exit 1; }
. /etc/os-release
[ "$ID" = ubuntu ] && [ "$VERSION_CODENAME" = resolute ] || { echo "This installer is for Ubuntu 26.04."; exit 1; }

if ! command -v tailscale >/dev/null || ! command -v tailscaled >/dev/null; then
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    repo=https://pkgs.tailscale.com/stable/ubuntu
    key=/usr/share/keyrings/tailscale-archive-keyring.gpg
    list=/etc/apt/sources.list.d/tailscale.list
    curl --fail --silent --show-error --location "$repo/resolute.noarmor.gpg" -o "$tmp/key"
    fingerprint=$(gpg --batch --show-keys --with-colons "$tmp/key" | awk -F: '$1=="fpr" {print $10; exit}')
    [ "$fingerprint" = 2596A99EAAB33821893C0A79458CA832957F5868 ] || { echo "Unexpected signing key."; exit 1; }
    printf 'deb [signed-by=%s] %s resolute main\n' "$key" "$repo" > "$tmp/list"
    sudo install -m 0644 "$tmp/key" "$key"
    sudo install -m 0644 "$tmp/list" "$list"
    sudo apt-get update -o "Dir::Etc::sourcelist=$list" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0
    sudo apt-get install --no-install-recommends -y tailscale
fi
sudo systemctl enable --now tailscaled
if ! tailscale status --json | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("BackendState")!="Running")'; then
    sudo tailscale up --accept-dns=false --accept-routes=false --shields-up
fi
printf '\nThis laptop’s Tailscale IPv4 address: '
tailscale ip -4
