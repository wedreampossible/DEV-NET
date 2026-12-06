#!/bin/sh
set -eu
umask 022
kit=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$kit"
sha256sum --quiet -c SHA256SUMS
tmp=$(mktemp -d)
mkdir "$tmp/files"
tar --same-permissions --zstd -xf inputs/openwrt-imagebuilder-*.tar.zst -C "$tmp"
tar --same-permissions --zstd -xf inputs/files.tar.zst -C "$tmp/files"
cd "$tmp"/openwrt-imagebuilder-*/
tar --zstd -xf "$kit/inputs/packages.tar.zst"
names=$(cut -d= -f1 "$kit/inputs/package-lock.txt" | tr '\n' ' ')
make image PROFILE=glinet_gl-axt1800 "PACKAGES=$names parted blkid syncthing" "FILES=$tmp/files" "DISABLED_SERVICES=ksmbd syncthing devnet-workers"
printf 'Firmware output: %s/bin/targets/qualcommax/ipq60xx\n' "$PWD"
