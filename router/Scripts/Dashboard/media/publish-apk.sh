#!/bin/sh
# Dropbear forced command for the enrolled build tablet.
set -eu
umask 077
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
case "${SSH_ORIGINAL_COMMAND:-}" in
    *[!0-9a-f]*|'') exit 2 ;;
esac
[ "${#SSH_ORIGINAL_COMMAND}" = 64 ] || exit 2
read -r length
case "$length" in ''|*[!0-9]*|0*) exit 2 ;; esac
[ "${#length}" -le 8 ] && [ "$length" -gt 0 ] && [ "$length" -le 67108864 ] || exit 2
/usr/libexec/wilko-smb-guard storage
dir=/mnt/nas/DEV-NET-Apps
[ -d "$dir" ] && [ ! -L "$dir" ] || exit 1
cd "$dir"
exec 8>/var/lock/devnet-publish-apk.lock; flock -x 8
tmp=$(mktemp .devnet-upload-apk.XXXXXX)
trap 'rm -f "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
head -c "$((length + 1))" > "$tmp"
[ "$(wc -c < "$tmp")" -eq "$length" ]
echo "$SSH_ORIGINAL_COMMAND  $tmp" | sha256sum -cs -
/usr/libexec/devnet-media check-publish "$tmp" DEV-NET-latest.apk
chmod 0644 "$tmp"
mv -f "$tmp" DEV-NET-latest.apk
echo "$SSH_ORIGINAL_COMMAND"
