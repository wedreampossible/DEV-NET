#!/bin/sh
# Pin STUDIO to the verified p3 directory. An unmounted target denies traversal.
set -eu
umask 077
dir=/mnt/nas/STUDIO
target=/tmp/wilko-studio-export
/usr/libexec/wilko-smb-guard storage
[ -d "$dir" ] && [ ! -L "$dir" ] || exit 1
cd "$dir"
ucode -e 'import * as fs from "fs"; let s=fs.lstat("."); exit(s.type=="directory" && s.dev.major==179 && s.dev.minor==3 ? 0 : 1);'
case "${1:-}" in
    pin)
        if ! awk -v p="$target" '$5==p {n++} END{exit !n}' /proc/self/mountinfo; then
            if [ ! -e "$target" ]; then mkdir -m 000 "$target"; fi
            [ -d "$target" ] && [ ! -L "$target" ] && [ -z "$(ls -A "$target")" ] || exit 1
            ls -ldn "$target" | awk '$1=="d---------" && $3==0 && $4==0 {ok=1} END {exit !ok}'
            mount -o bind . "$target"
        fi ;;
    check) ;;
    *) exit 2 ;;
esac
awk -v p="$target" '$5==p {n++; if ($3=="179:3" && $4=="/STUDIO" && $6~/^rw(,|$)/ && $(NF-2)=="ext4") ok++}
    index($5,p"/")==1 {bad++} END{exit !(n==1 && ok==1 && !bad)}' /proc/self/mountinfo
ucode -e 'import * as fs from "fs"; let a=fs.lstat("."),b=fs.lstat(ARGV[0]); exit(a.inode==b.inode && b.dev.major==179 && b.dev.minor==3 ? 0 : 1);' "$target"
