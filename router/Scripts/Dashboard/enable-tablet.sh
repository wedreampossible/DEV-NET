# Execute on the verified router. Input tar contains the reviewed validator and enrollment.
set -eu
umask 077
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
exec 7>/var/run/wilko-balance-control.lock; flock -x 7
exec 8>/var/lock/wilko-dashboard.lock; flock -x 8
exec 9>/var/lock/wilko-dashboard-install.lock; flock -x 9
work=$(mktemp -d /tmp/devnet-tablet.XXXXXX)
cd "$work"
trap 'rm -rf "$work"' EXIT
tar xf -
pc=100.73.7.9
tab=100.73.35.96
router=100.110.245.99
prev=/etc/wilko-smb/phone-input.nft
guard=/etc/nftables.d/40-wilko-smb.nft
web=/etc/nftables.d/43-wilko-phone-web.nft
policy=/usr/share/wilko-dashboard/check-phone.uc
enroll=/etc/wilko-smb/dashboard-tablet.json
fw=/etc/config/firewall
[ -z "$(uci changes firewall)" ]
[ "$(uci -q get firewall.wilkots.input)" = REJECT ]
[ "$(uci -q get firewall.wilkots.forward)" = REJECT ]
[ "$(uci -q get firewall.wilkots.device)" = tailscale0 ]
tailscale status --json > status
tailscale debug prefs > prefs
tailscale debug netmap > map
ucode validator status prefs map tablet /etc/wilko-smb/dashboard-laptop.json /etc/wilko-smb/studio-phone.json tablet.json
/usr/libexec/wilko-smb-guard pin
cmp -s "$guard" "$prev"
verify() {
    cmp -s validator "$policy" && cmp -s tablet.json "$enroll" &&
    nft -n list chain inet fw4 wilko_phone_dashboard | grep -F "ip saddr $tab ip daddr $router tcp dport 8443" | grep -Fq "dnat ip to $router:443" &&
    for port in 443 445 2222; do
        nft -n list chain inet fw4 input_wilkots | grep -F "ip saddr $tab ip daddr $router tcp dport $port " | grep -Fq accept || return 1
    done && /usr/libexec/wilko-smb-guard pin
}
if [ -e "$enroll" ]; then verify; exit; fi
# The guard's laptop rules supply known input, source restriction and dashboard NAT patterns.
[ "$(grep -Fc "$pc " "$guard")" = 3 ] && [ "$(grep -Fc "$pc " "$web")" = 1 ]
if grep -Fq "$tab " "$guard"; then exit 1; fi
test "$(sha256sum "$policy" | cut -d' ' -f1)" = 76fd510a6dcad36fa529dabb63b9c7cac9e16693e31e6bc6a24d337705f4cd42
if awk '$4=="0A" && $2~/:08AE$/{found=1}END{exit !found}' /proc/net/tcp /proc/net/tcp6; then exit 1; fi
mkdir before staged override delta
cp -p "$guard" before/guard; cp -p "$web" before/web; cp -p "$policy" before/validator; cp -p "$fw" before/firewall
for name in guard web; do
    awk -v pc="$pc " -v tab="$tab " '{print; at=index($0,pc); if(at){t=substr($0,1,at-1) tab substr($0,at+length(pc)); print t; if(index(t,"tcp dport 445 counter return")) {sub("tcp dport 445","tcp dport 2222",t);print t}}}' "before/$name" > "$name"
done
cp -p "$fw" staged/firewall
edit() { uci -c "$PWD/staged" -C "$PWD/override" -t "$PWD/delta" "$@"; }
for entry in web:443 smb:445 ssh:2222; do
    name=${entry%:*}; port=${entry#*:}; section=firewall.devnet_tab_$name
    if edit -q get "$section" >/dev/null; then exit 1; fi
    edit set "$section=rule"; edit set "$section.name=DEV-NET tablet $name"
    edit set "$section.src=wilkots"; edit set "$section.family=ipv4"; edit set "$section.src_ip=$tab/32"
    edit set "$section.dest_ip=$router/32"; edit set "$section.proto=tcp"; edit set "$section.dest_port=$port"; edit set "$section.target=ACCEPT"
done
edit commit firewall
publish() { tmp=$(mktemp "$2.XXXXXX"); cp -p "$1" "$tmp"; mv -f "$tmp" "$2"; }
restore() {
    publish before/guard "$guard"; publish before/guard "$prev"; publish before/web "$web"
    publish before/validator "$policy"; publish before/firewall "$fw"; rm -f "$enroll"
    fw4 check && fw4 reload
    rm -rf "$work"
}
[ -z "$(uci changes firewall)" ]; cmp before/firewall "$fw"
trap restore EXIT
publish tablet.json "$enroll"; publish validator "$policy"; publish guard "$guard"; publish guard "$prev"; publish web "$web"; publish staged/firewall "$fw"
fw4 check && fw4 reload
verify
trap 'rm -rf "$work"' EXIT
echo 'PASS tablet identity, Tailscale grants, routed HTTPS, SMB, SSH firewall and storage guard'
