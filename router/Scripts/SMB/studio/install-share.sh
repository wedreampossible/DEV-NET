# Run with the project's pinned SSH, router/Extroot guards and private bundle.
set -eu
set -o pipefail
umask 077
exec 8>/var/lock/wilko-dashboard.lock
flock -x 8
/usr/libexec/wilko-smb-guard storage
work=$(mktemp -d /tmp/wilko-studio.XXXXXX)
db=/etc/ksmbd/ksmbdpwd.db
conf=/etc/ksmbd/ksmbd.conf
guard=/usr/libexec/wilko-smb-guard
pin=/usr/libexec/wilko-studio-pin
publish() {
    local src="$1" dest="$2" mode="$3" tmp
    tmp=$(mktemp "${dest%/*}/.studio.XXXXXX")
    cp "$src" "$tmp" && chmod "$mode" "$tmp" && mv -f "$tmp" "$dest"
}
restore_server=0
cleanup() {
    if [ "$restore_server" = 1 ]; then
        publish "$work/old-config" "$conf" 0600
        publish "$work/old-guard" "$guard" 0755
        /etc/init.d/ksmbd start || :
    fi
    rm -rf "$work"
}
trap cleanup EXIT
cd "$work"
cat > payload.tar
echo 'BUNDLE_SHA  payload.tar' | sha256sum -cs -
tar xf payload.tar
sha256sum -cs SHA256SUMS
[ ! -L "$conf" ] && [ ! -L "$db" ] && [ ! -L "$guard" ] && [ ! -L "$pin" ] || die 'Unexpected config symlink'
cmp -s base-config "$conf" && cmp -s base-guard "$guard" || die 'Live configuration changed'
[ ! -e "$pin" ] || cmp -s pin "$pin" || die 'Pin helper differs'
awk -F: 'NF==2 && $1=="studio-buddy" && length($2)==24 && $2~/^[A-Za-z0-9+\/]+==$/ {ok++} END {exit !(NR==1 && ok==1)}' buddy-record
awk -F: '$1=="wilko-smb"{w++} $1=="studio-buddy"{s++} END{exit !(w==1 && s<=1)}' "$db"
if grep '^studio-buddy:' "$db" > existing; then cmp -s existing buddy-record || die 'A different SMB credential already exists'; fi
if grep -q '^studio-rw:' /etc/group; then
    awk -F: '$1=="studio-rw"{if ($3<32768)exit 1; n=split($4,a,",");for(i=1;i<=n;i++)if(a[i]!="" && a[i]!="wilko-smb" && a[i]!="studio-buddy")exit 1}' /etc/group
    gid=$(awk -F: '$1=="studio-rw"{print $3}' /etc/group)
    awk -F: -v g="$gid" '$4==g && $1!="studio-buddy" {exit 1}' /etc/passwd
fi
if id studio-buddy >/dev/null 2>&1; then
    awk -F: '$1=="studio-buddy" && $3>=32768 && $6=="/nonexistent" && $7=="/bin/false"{ok++} END{exit !(ok==1)}' /etc/passwd
    [ "$(id -gn studio-buddy)" = studio-rw ] && [ "$(id -G studio-buddy)" = "$(id -g studio-buddy)" ] || die 'Unexpected buddy account groups'
fi
# Check the physical directory before the service or any account is changed.
cd /mnt/nas
[ ! -L STUDIO ] && { [ ! -e STUDIO ] || [ -d STUDIO ]; } || die 'Unexpected STUDIO object'
[ ! -e /tmp/wilko-studio-export ] || [ -d /tmp/wilko-studio-export ] || die 'Unexpected export target'
/etc/init.d/ksmbd running || die 'Existing sharing service is offline'
cp -p "$conf" "$work/old-config"
cp -p "$guard" "$work/old-guard"
restore_server=1
/etc/init.d/ksmbd stop
! pidof ksmbd.mountd >/dev/null || die 'Sharing is still active'
/usr/libexec/wilko-smb-guard storage
if [ -d STUDIO ]; then
    # Refuse special files and hard-linked files whose other name could be outside STUDIO.
    find STUDIO -xdev ! -type d ! -type f -print | awk 'END{exit NR!=0}' || die 'Unexpected entries in STUDIO'
    find STUDIO -xdev -type f -print0 | xargs -0 -r ucode -e 'import * as fs from "fs"; for(let p in ARGV){let s=fs.lstat(p); if(s?.type!="file" || s.nlink!=1 || s.dev.major!=179 || s.dev.minor!=3) exit(1);}'  || die 'Review hard links in STUDIO'
else
    mkdir -m 0700 STUDIO
fi
set +u
. /lib/functions.sh
gid=$(group_add_next studio-rw)
if ! user_exists studio-buddy; then user_add studio-buddy "" "$gid" 'Studio SMB' /nonexistent /bin/false; fi
group_add_user studio-rw wilko-smb
set -u
[ "$(id -g studio-buddy)" = "$gid" ]
case " $(id -G wilko-smb) " in *" $gid "*) :;; *) die 'Owner group membership failed';; esac
if ! grep -q '^studio-buddy:' "$db"; then
    { cat "$db"; cat "$work/buddy-record"; } > "$work/new-db"
    publish "$work/new-db" "$db" 0600
fi
# Keep every inode and its owner. Give the shared group access and inheritance.
# No file data is copied or replaced. Directory sticky bits would prevent cross-user deletion.
find STUDIO -xdev -type f -print0 | xargs -0 -r chgrp "$gid"
find STUDIO -xdev -type f -print0 | xargs -0 -r chmod u+rw,g+rwX,o-rwx
find STUDIO -xdev -type d -print0 | xargs -0 -r chgrp "$gid"
find STUDIO -xdev -type d -print0 | xargs -0 -r chmod 2770
cd "$work"
chmod 0700 default-acl
./default-acl
publish pin "$pin" 0755
"$pin" pin
publish new-guard "$guard" 0755
publish new-config "$conf" 0600
"$guard" pin
/etc/init.d/ksmbd start
for i in 1 2 3 4 5 6 7 8; do
    ksmbd.control -l 2>/dev/null | grep -iw STUDIO >/dev/null && break
    sleep 1
done
ksmbd.control -l 2>/dev/null | grep -iw STUDIO >/dev/null
"$pin" check
restore_server=0
echo 'PASS STUDIO export active on p3; original WILKO definition preserved'
