# Called after identity, swap, package and boot verification. stdin is the checked bundle.
set -eu
set -o pipefail
umask 077
dir=/etc/wilko-smb
rule=/etc/nftables.d/40-wilko-smb.nft
guard=/usr/libexec/wilko-smb-guard
nas=/mnt/nas
nas_uuid=8f5a6e7f-30cb-45cb-a3fe-a4be34ddeb82
scratch=$(mktemp -d /tmp/wilko-smb-stage.XXXXXX)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"
tar -xf -
sha256sum -cs SHA256SUMS
unchanged() { [ -z "$(uci -q changes "$1")" ] || die "Pending $1 changes"; }
for config in fstab firewall ksmbd; do unchanged "$config"; done
[ "$(ubus call network.interface.lan status | jsonfilter -e '@.l3_device')" = br-lan ] || die 'unexpected LAN'
for feed in base packages target kmods; do
    apk --network=no --cache=no --logfile=no verify "$feed/packages.adb"
    echo "$scratch/$feed/packages.adb" >> feeds
done
feed_apk() { apk --network=no --cache=no --logfile=no --interactive=no --progress=no --repositories-file "$scratch/feeds" "$@"; }
if [ -e "$dir" ]; then
    [ -f "$dir/plan" ] && cmp -s "$dir/plan" bundle-id || die 'Unknown deployment state'
else
    for path in "$rule" "$guard" /etc/ksmbd /etc/config/ksmbd /tmp/wilko-smb-export; do
        [ ! -e "$path" ] && [ ! -L "$path" ] || die "Pre-existing $path"
    done
    ! db info -e ksmbd-server >/dev/null || die 'unexpected existing server'
    ! grep -q '^wilko-smb:' /etc/passwd && ! grep -q '^wilko-smb:' /etc/group || die 'existing account or group'
fi
check_card
require_mount /rwm ubifs /dev/ubi0_2
nas_section=
for s in $(uci show fstab | sed -n 's/^fstab\.\([^.=]*\)=mount$/\1/p'); do
    if [ "$(uci -q get "fstab.$s.uuid" || :)" = "$nas_uuid" ]; then
        [ -z "$nas_section" ] || die 'duplicate p3 entries'
        nas_section=$s
    elif [ "$(uci -q get "fstab.$s.target" || :)" = "$nas" ]; then die 'conflicting NAS target'; fi
done
[ -n "$nas_section" ] || die 'missing p3 entry'
case "$(uci -q get "fstab.$nas_section.target"):$(uci -q get "fstab.$nas_section.enabled")" in
    /mnt/mmcblk0p3:0) ;;
    /mnt/nas:1) [ -f "$dir/plan" ] || die 'unrecognized p3 boot policy';;
    *) die 'unexpected p3 policy';;
esac

# Resume a completed setup by checking its identity. Preserve existing sessions and data.
if [ -f "$dir/online" ]; then
    "$guard" pin
    db info -e ksmbd-server=3.5.6-r1 >/dev/null
    echo 'SETUP_ALREADY_ONLINE'
    exit 0
fi

# A previous run can finish the persistent changes before private password
# entry. Verify the installed state in place so that resuming does not unmount
# p3 or restart the firewall a second time.
if [ -f "$dir/shared-owned" ] && [ "$(uci -q get "fstab.$nas_section.target")" = "$nas" ] &&
    [ "$(uci -q get "fstab.$nas_section.enabled")" = 1 ] &&
    [ "$(uci -q get "fstab.$nas_section.options")" = rw,nodev,nosuid ] &&
    cmp -s "$guard" volume-guard && cmp -s smb.conf /etc/ksmbd/ksmbd.conf &&
    cmp -s firewall-closed "$rule" && "$guard" storage; then
    while read -r pkg; do db info -e "$pkg" >/dev/null || die "installed package mismatch: $pkg"; done < expected-packages
    echo '8ba3f649e472dd568f7be1686aca23a8f48122a1cbe51d5739a853a9d47c407a  /etc/init.d/ksmbd' | sha256sum -cs -
    nft -n list chain inet fw4 wilko_smb_input | grep -Fq 'tcp dport 445 drop' || die 'staging barrier absent'
    awk '$4=="0A" && $2~ /:(01BD|008B)$/ {bad=1} END{exit bad}' /proc/net/tcp /proc/net/tcp6 || die 'unexpected listener'
    uid=$(id -u wilko-smb); gid=$(id -g wilko-smb)
    [ "$uid" -ge 32768 ] && [ "$gid" -ge 32768 ] || die 'unexpected SMB account identity'
    awk -F: '$1=="wilko-smb" && $7=="/bin/false"{yes++}END{exit !(yes==1)}' /etc/passwd
    awk -F: '$1=="wilko-smb" && ($2=="x" || $2~/^[!*]/){yes++}END{exit !(yes==1)}' /etc/shadow
    inode=$(ucode -e 'import * as fs from "fs";let s=fs.lstat("/mnt/nas/shared");if(s?.type!="directory" || s.dev.major!=179 || s.dev.minor!=3 || s.uid!=int(ARGV[0]) || s.gid!=int(ARGV[1]) || (s.mode & 511)!=448) exit(1);printf("179:3:%d",s.inode);' "$uid" "$gid")
    [ "$(cat "$dir/shared-owned")" = "$inode" ] || die 'staged directory identity changed'
    echo 'STAGED existing p3 and install verified, awaiting private SMB credential'
    exit 0
fi

if ! db info -e ksmbd-server=3.5.6-r1 >/dev/null; then
    feed_apk add --simulate ksmbd-server=3.5.6-r1 > proposed
    cmp -s proposed expected-solver || die 'Approved APK transaction changed'
    if [ "${WILKO_SMB_CHECK_ONLY:-0}" = 1 ]; then
        echo 'PASS full staging script, authenticated bundle and fresh installer admission'
        exit 0
    fi
    if [ ! -d "$dir" ]; then mkdir -m 0700 "$dir"; fi
    cp bundle-id "$dir/plan"
    # fw4 includes this directory inside table inet fw4. Test the generated
    # rules, then reload atomically before apk can run service postinstall hooks.
    cp firewall-closed "$rule.new"; mv "$rule.new" "$rule"
    fw4 check; fw4 reload
    nft -n list chain inet fw4 wilko_smb_input | grep -Fq 'tcp dport 445 drop' || die 'install barrier absent'
    feed_apk add ksmbd-server=3.5.6-r1
else
    [ -f "$dir/plan" ] || die 'unmanaged server'
    [ "${WILKO_SMB_CHECK_ONLY:-0}" != 1 ] || exit 0
fi
while read -r pkg; do db info -e "$pkg" >/dev/null || die "installed package mismatch: $pkg"; done < expected-packages
/etc/init.d/ksmbd stop
/etc/init.d/ksmbd disable
# On a retry, close LAN access again before manipulating the export.
cp firewall-closed "$rule.new"; mv "$rule.new" "$rule"
fw4 check; fw4 reload
nft -n list chain inet fw4 wilko_smb_input | grep -Fq 'tcp dport 445 drop'
if awk '$5=="/tmp/wilko-smb-export"{found=1}END{exit !found}' /proc/self/mountinfo; then
    awk '$5=="/tmp/wilko-smb-export"{n++;if($3=="179:3" && $4=="/shared")ok++}END{exit !(n==1 && ok==1)}' /proc/self/mountinfo
    umount /tmp/wilko-smb-export
fi
cp volume-guard "$guard.new"; chmod 0755 "$guard.new"; mv "$guard.new" "$guard"
if ! echo '8ba3f649e472dd568f7be1686aca23a8f48122a1cbe51d5739a853a9d47c407a  /etc/init.d/ksmbd' | sha256sum -cs -; then
    echo '7e9ae94daa7917471aac89dee87459e773870f53747aedf150a68ec2110964d5  /etc/init.d/ksmbd' | sha256sum -c -
    awk '$0=="\tinit_config"{print "\t/usr/libexec/wilko-smb-guard pin || return 1"}
         {sub(/procd_set_param command \/usr\/sbin\/ksmbd.mountd --n$/, "procd_set_param command /usr/libexec/wilko-smb-guard serve"); print}' /etc/init.d/ksmbd > /etc/init.d/ksmbd.new
    echo '8ba3f649e472dd568f7be1686aca23a8f48122a1cbe51d5739a853a9d47c407a  /etc/init.d/ksmbd.new' | sha256sum -c -
    chmod 0755 /etc/init.d/ksmbd.new; mv /etc/init.d/ksmbd.new /etc/init.d/ksmbd
fi
# Use a static restricted config. The vendor init honours a regular config
# file and only generates UCI output in /var/etc when starting the service.
cp smb.conf /etc/ksmbd/.wilko-config; mv -f /etc/ksmbd/.wilko-config /etc/ksmbd/ksmbd.conf
[ ! -L /etc/ksmbd/ksmbd.conf ] && cmp -s smb.conf /etc/ksmbd/ksmbd.conf

[ "$(readlink -f "$nas")" = "$nas" ] && [ -d "$nas" ] || die 'NAS mountpoint mismatch'
if awk '$5=="/mnt/nas" || $3=="179:3"{found=1}END{exit !found}' /proc/self/mountinfo; then
    "$guard" storage || die 'unexpected NAS mount'
    umount "$nas" || die 'p3 busy'
fi
[ -z "$(ls -A "$nas")" ] || die 'bare NAS directory populated'
refusal=0; "$guard" pin || refusal=$?
[ "$refusal" -eq 42 ] || die 'missing-volume guard did not refuse'
/etc/init.d/ksmbd start || :
sleep 1
awk '$4=="0A" && $2~ /:(01BD|008B)$/ {bad=1} END{exit bad}' /proc/net/tcp /proc/net/tcp6 || die 'missing-volume service listening'
[ -z "$(ls -A "$nas")" ] || die 'files under bare mount'
echo 'PASS absent p3: stock service entry guarded, no SMB listener, underlay empty'
e2fsck -fn /dev/mmcblk0p3 || die 'offline filesystem inspection did not pass'
[ "$(read_hex /dev/mmcblk0p3 1082 2)" = 0100 ] || die 'filesystem requires attention'
mount -t ext4 -o rw,nodev,nosuid /dev/mmcblk0p3 "$nas"
"$guard" storage
cd -P "$nas"
ucode -e 'import * as fs from "fs";let s=fs.stat(".");if(s.dev.major!=179 || s.dev.minor!=3) exit(1);'
if [ ! -e shared ] && [ ! -L shared ]; then mkdir -m 0700 shared; fi
[ -d shared ] && [ ! -L shared ] || die 'share path is not a real directory'
shared_id=$(ucode -e 'import * as fs from "fs";let s=fs.lstat("shared");if(s?.type!="directory" || s.dev.major!=179 || s.dev.minor!=3) exit(1);printf("179:3:%d",s.inode);')
if [ -f "$dir/shared-owned" ]; then
    [ "$(cat "$dir/shared-owned")" = "$shared_id" ] || die 'managed share directory replaced'
else
    [ -z "$(ls -A shared)" ] || die 'pre-existing share contents'
fi
(
    set +u
    set +o pipefail
    . /lib/functions.sh
    gid=$(group_add_next wilko-smb)
    if ! user_exists wilko-smb; then user_add wilko-smb "" "$gid" "WILKO SMB" /nonexistent /bin/false; fi
)
uid=$(id -u wilko-smb); gid=$(id -g wilko-smb)
[ "$uid" -ge 32768 ] && [ "$gid" -ge 32768 ]
awk -F: '$1=="wilko-smb" && $7=="/bin/false"{yes++}END{exit !(yes==1)}' /etc/passwd
awk -F: '$1=="wilko-smb" && ($2=="x" || $2~/^[!*]/){yes++}END{exit !(yes==1)}' /etc/shadow
chown "$uid:$gid" shared; chmod 0700 shared
printf '%s\n' "$shared_id" > "$dir/shared-owned"
cd "$scratch"
unchanged fstab
uci set "fstab.$nas_section.target=$nas"
uci set "fstab.$nas_section.enabled=1"
uci set "fstab.$nas_section.options=rw,nodev,nosuid"
uci commit fstab
[ "$(uci get "fstab.$nas_section.uuid")" = "$nas_uuid" ] && [ "$(uci get "fstab.$nas_section.enabled")" = 1 ]
echo 'STAGED guarded share and persistent p3, awaiting private SMB credential'
