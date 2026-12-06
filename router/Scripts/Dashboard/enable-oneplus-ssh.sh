# Run over the project's pinned wired SSH connection. The input tar contains
# check-phone.uc, enrollment.json, and the OnePlus router public key in authorized_keys.
set -eu
umask 077
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
exec 7>/var/run/wilko-balance-control.lock; flock -x 7
exec 8>/var/lock/wilko-dashboard.lock; flock -x 8
exec 9>/var/lock/wilko-dashboard-install.lock; flock -x 9
work=$(mktemp -d /tmp/devnet-oneplus.XXXXXX)
cd "$work"
trap 'rm -rf "$work"' EXIT
tar xf -
phone=100.118.6.33
router=100.110.245.99
dir=/etc/devnet-oneplus-ssh
service=/etc/init.d/devnet-oneplus-ssh
policy=/usr/share/wilko-dashboard/check-phone.uc
guard=/etc/nftables.d/40-wilko-smb.nft
mirror=/etc/wilko-smb/phone-input.nft
fw=/etc/config/firewall
[ -z "$(uci changes firewall)" ]
[ "$(uci -q get firewall.wilkots.input)" = REJECT ]
[ "$(uci -q get firewall.wilkots.forward)" = REJECT ]
[ "$(uci -q get firewall.wilkots.device)" = tailscale0 ]
/usr/libexec/wilko-smb-guard pin
cmp "$guard" "$mirror"
ucode -c -o validator.bc check-phone.uc
tailscale status --json > status
tailscale debug prefs > prefs
tailscale debug netmap > netmap
ucode check-phone.uc status prefs netmap dashboard /etc/wilko-smb/dashboard-laptop.json /etc/wilko-smb/studio-phone.json /etc/wilko-smb/dashboard-tablet.json /etc/wilko-smb/media-phone.json enrollment.json
ucode -e 'import {readfile} from "fs"; let s=json(readfile("status")), e=json(readfile("enrollment.json")); let count=0;
for(let k in s.Peer) { let p=s.Peer[k]; if(e.id && p.ID===e.id && p.HostName=="OnePlus 15" && p.OS=="android" && p.UserID===s.Self.UserID && !p.ShareeNode && index(p.TailscaleIPs,e.ip)>=0 && e.ip=="100.118.6.33" && e.login && lc(s.User?.[sprintf("%s",p.UserID)]?.LoginName || "")===e.login) count++; } exit(count===1 ? 0 : 1);'
awk 'NR==1 && $1=="ssh-ed25519" && $2 ~ /^AAAAC3NzaC1lZDI1NTE5AAAA[A-Za-z0-9+\/]+$/ {good=1} END{exit !(NR==1 && good)}' authorized_keys
cat > service <<'INIT'
#!/bin/sh /etc/rc.common
USE_PROCD=1
START=99
start_service() {
    [ -s /etc/devnet-oneplus-ssh/authorized_keys ] || return 1
    procd_open_instance
    procd_set_param command /usr/sbin/dropbear -F -E -s -g -j -k -D /etc/devnet-oneplus-ssh -p 100.110.245.99:2223 -l tailscale0 -P /var/run/dropbear.devnet-oneplus.pid
    procd_set_param respawn 3600 10 0
    procd_close_instance
}
INIT
verify() {
    cmp check-phone.uc "$policy" && cmp authorized_keys "$dir/authorized_keys" &&
    cmp enrollment.json "$dir/enrollment.json" && cmp service "$service" &&
    "$service" enabled && "$service" running &&
    awk '$4=="0A" && $2 ~ /:08AF$/ {seen++; if ($2!="63F56E64:08AF") bad=1} END {exit !(seen==1 && !bad)}' /proc/net/tcp /proc/net/tcp6 &&
    nft -n list chain inet fw4 wilko_smb_input | grep -F "ip saddr $phone ip daddr $router tcp dport 2223" | grep -q return &&
    nft -n list chain inet fw4 input_wilkots | grep -F "ip saddr $phone ip daddr $router tcp dport 2223" | grep -q accept &&
    /usr/libexec/wilko-smb-guard pin
}
if [ -e "$dir" ] || [ -e "$service" ]; then verify; exit; fi
[ ! -L "$dir" ] && [ ! -L "$service" ]
[ "$(sha256sum "$policy" | cut -d' ' -f1)" = 1b8d3e77fec0213184de7e99841c8b1ece028b200166202b9ae26cf56aabc3a4 ] || cmp check-phone.uc "$policy"
if uci -q get firewall.devnet_oneplus_ssh >/dev/null || grep -q 'tcp dport 2223' "$guard"; then exit 1; fi
awk '$4=="0A" && $2~/:08AF$/{used=1}END{exit used?1:0}' /proc/net/tcp /proc/net/tcp6
mkdir before staged override delta
cp -p "$policy" before/policy; cp -p "$fw" before/firewall; cp -p "$guard" before/guard
awk -v p="$phone" -v r="$router" '{print; if (index($0,"iifname \"tailscale0\" ip saddr " p " ip daddr " r " tcp dport 445 counter return")) { n++; sub("tcp dport 445","tcp dport 2223"); print }} END {exit n==1?0:1}' before/guard > newguard
cp -p before/firewall staged/firewall
edit() { uci -c "$PWD/staged" -C "$PWD/override" -t "$PWD/delta" "$@"; }
edit set firewall.devnet_oneplus_ssh=rule
for arg in 'name=DEV-NET OnePlus private SSH' src=wilkots family=ipv4 src_ip="$phone/32" dest_ip="$router/32" proto=tcp dest_port=2223 target=ACCEPT; do edit set "firewall.devnet_oneplus_ssh.$arg"; done
edit commit firewall
publish() { tmp=$(mktemp "${2}.XXXXXX"); cp -p "$1" "$tmp" && mv "$tmp" "$2"; }
undo() {
    trap - EXIT
    if [ -x "$service" ]; then "$service" stop || :; "$service" disable || :; fi
    rm -f "$service" "$dir/authorized_keys" "$dir/enrollment.json"; rmdir "$dir" 2>/dev/null || :
    publish before/policy "$policy"; publish before/firewall "$fw"; publish before/guard "$guard"; publish before/guard "$mirror"
    fw4 check && fw4 reload
    rm -rf "$work"
}
cmp before/firewall "$fw"; cmp before/guard "$guard"; cmp before/policy "$policy"
trap undo EXIT
mkdir -m 700 "$dir"
cp authorized_keys "$dir/authorized_keys"; cp enrollment.json "$dir/enrollment.json"
chmod 600 "$dir/authorized_keys" "$dir/enrollment.json"
chmod 755 service; publish service "$service"
chmod 644 check-phone.uc; publish check-phone.uc "$policy"
publish newguard "$guard"; publish newguard "$mirror"; publish staged/firewall "$fw"
fw4 check; fw4 reload
"$service" enable; "$service" start
for n in 1 2 3 4 5; do
    if verify; then trap 'rm -rf "$work"' EXIT; echo 'Verified OnePlus-only key listener, firewall, and existing SMB guard'; exit 0; fi
    sleep 1
done
exit 1
