# Install the exact phone dashboard rule from the workstation's pinned bundle.
# Input files in the private working directory are phone-input.nft and phone-dashboard.nft.
set -eu
umask 077
base=/etc/nftables.d
rule="$base/40-wilko-smb.nft"
saved=/etc/wilko-smb/phone-input.nft
web="$base/43-wilko-phone-web.nft"
fw=/etc/config/firewall
exec 7>/var/run/wilko-balance-control.lock
flock -x 7
exec 8>/var/lock/wilko-dashboard.lock
flock -x 8
[ -z "$(uci changes firewall)" ]
[ "$(uci -q get firewall.wilkots.input)" = REJECT ]
[ "$(uci -q get firewall.wilkots.forward)" = REJECT ]
[ "$(uci -q get firewall.wilkots.device)" = tailscale0 ]
[ "$(uci -q get firewall.wilko_phone_smb.dest_port)" = 445 ]
if [ -e "$web" ] || [ -L "$web" ]; then exit 1; fi
[ -z "$(uci -q get firewall.wilko_phone_web)" ]
if nft list chain inet fw4 wilko_phone_dashboard >/dev/null 2>&1; then exit 1; fi
echo "561d17868f52fbb70aaec5d398eaa8e129ff9ab669ac829fd65b8649cc55f5e3  $rule" | sha256sum -cs -
cmp -s "$rule" "$saved"
/usr/libexec/wilko-smb-guard pin
mkdir staged override delta
cp -p "$fw" before-firewall
cp -p "$fw" staged/firewall
cp -p "$rule" before-rule
edit() { uci -c "$PWD/staged" -C "$PWD/override" -t "$PWD/delta" "$@"; }
edit set firewall.wilko_phone_web=rule
edit set firewall.wilko_phone_web.name='WILKO OnePlus dashboard'
edit set firewall.wilko_phone_web.src=wilkots
edit set firewall.wilko_phone_web.family=ipv4
edit set firewall.wilko_phone_web.src_ip=100.118.6.33/32
edit set firewall.wilko_phone_web.dest_ip=100.110.245.99/32
edit set firewall.wilko_phone_web.proto=tcp
edit set firewall.wilko_phone_web.dest_port=443
edit set firewall.wilko_phone_web.target=ACCEPT
edit commit firewall
{ echo 'table inet wilko_phone_syntax {'; cat phone-input.nft phone-dashboard.nft; echo '}'; } | nft -c -f -
publish() {
    scratch=$(mktemp "${2%/*}/.wilko-dashboard.XXXXXX")
    cp -p "$1" "$scratch" && mv -f "$scratch" "$2"
}
rollback() {
    if cmp -s "$fw" staged/firewall; then publish before-firewall "$fw"; fi
    if cmp -s "$rule" phone-input.nft; then publish before-rule "$rule"; fi
    if cmp -s "$saved" phone-input.nft; then publish before-rule "$saved"; fi
    if cmp -s "$web" phone-dashboard.nft; then rm "$web"; fi
    fw4 check && fw4 reload
}
cmp -s "$fw" before-firewall
trap 'rollback' EXIT
publish phone-input.nft "$rule"
publish phone-input.nft "$saved"
publish phone-dashboard.nft "$web"
publish staged/firewall "$fw"
fw4 check
fw4 reload
/usr/libexec/wilko-smb-guard pin
nft -n list chain inet fw4 wilko_phone_dashboard | grep -F 'tcp dport 8443' | grep -F 'dnat ip to 100.110.245.99:443'
nft -n list chain inet fw4 input_wilkots | grep -F 'ip saddr 100.118.6.33 ip daddr 100.110.245.99 tcp dport 443' | grep -F 'accept'
nft -n list chain inet fw4 wilko_smb_input | grep -F 'tcp dport 443 ct original proto-dst 8443'
ubus call wilko.dashboard status
trap - EXIT
echo 'PASS HTTPS translation, phone-only interface and destination, canonical SMB guard, firewall reload'
