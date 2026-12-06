# Input is the verified workstation bundle of phone-input.nft and volume-guard.sh.
# Run via the project's pinned SSH transport, after its storage and board checks.
set -eu
set -o pipefail
umask 077
phone=100.118.6.33
router=100.110.245.99
dir=/etc/wilko-smb
rule=/etc/nftables.d/40-wilko-smb.nft
conf=/etc/ksmbd/ksmbd.conf
guard=/usr/libexec/wilko-smb-guard
exec 9>/tmp/wilko-phone-deploy.lock
flock -n 9
check_card
"$guard" storage
pidof ksmbd.mountd >/dev/null
tailscale status --json | ucode -e '
    import * as fs from "fs";
    let s=json(fs.readfile("/dev/stdin")), count=0;
    for(let k in s.Peer || {}) {
        let p=s.Peer[k];
        if(lc(p.OS)=="android" && p.HostName=="OnePlus 15" && index(p.TailscaleIPs,ARGV[0])>=0) count++;
    }
    if(s.BackendState!="Running" || s.Self.HostName!="wilko-smartwan" ||
       index(s.TailscaleIPs,ARGV[1])<0 || count!=1) exit(1);' "$phone" "$router"
tailscale debug prefs | ucode -e 'import * as fs from "fs";let p=json(fs.readfile("/dev/stdin")); if(!p.ShieldsUp || p.RunSSH || p.NetfilterMode!=0) exit(1);'
[ -z "$(uci changes firewall)" ]
for section in wilkots wilko_phone_smb; do
    if uci -q get "firewall.$section" >/dev/null; then die "Firewall section already exists: $section"; fi
done
[ ! -e "$dir/phone-input.nft" ]
echo "33abad8e336e4fd895c40090800137320d0d9bf67b991845cdf61161af34c4d8  $rule" | sha256sum -cs -
echo "46e0a1ae61dc6e33f7e6cd870b9684f2f4da2b793d25964c1d7b87e1879cecf0  $guard" | sha256sum -cs -
echo "a96bdde0789b77cf085ca0310e1a4229be8844a8a88b9df38d6682b8a8978431  $conf" | sha256sum -cs -

w=$(mktemp -d /tmp/wilko-phone.XXXXXX)
changed=0
service_changed=0
publish() {
    cp -p "$1" "$2.wilko-new" && mv -f "$2.wilko-new" "$2"
}
finish() {
    code=$?
    trap - EXIT
    if [ "$changed" = 1 ]; then
        echo 'Rolling back to the saved LAN-only configuration'
        publish "$w/orig/firewall" /etc/config/firewall &&
            publish "$w/orig/rule" "$rule" &&
            publish "$w/orig/guard" "$guard" &&
            publish "$w/orig/conf" "$conf" &&
            rm -f "$dir/phone-input.nft" &&
            fw4 check && fw4 reload || { echo "Rollback needs attention. Originals: $w/orig"; exit 1; }
        if [ "$service_changed" = 1 ]; then /etc/init.d/ksmbd restart || { echo "Check LAN service. Originals: $w/orig"; exit 1; }; fi
    fi
    rm -rf "$w"
    exit "$code"
}
trap finish EXIT
cd "$w"
mkdir orig config delta overrides
tar -xf -
sha256sum -cs SHA256SUMS
cp -p /etc/config/firewall orig/firewall
cp -p "$rule" orig/rule
cp -p "$conf" orig/conf
cp -p "$guard" orig/guard
cp -p orig/firewall config/firewall
uci -c "$w/config" -C "$w/overrides" -t "$w/delta" batch <<UCI
set firewall.wilkots=zone
set firewall.wilkots.name='wilkots'
add_list firewall.wilkots.device='tailscale0'
set firewall.wilkots.input='REJECT'
set firewall.wilkots.forward='REJECT'
set firewall.wilkots.output='ACCEPT'
set firewall.wilkots.masq='0'
set firewall.wilko_phone_smb=rule
set firewall.wilko_phone_smb.name='WILKO OnePlus SMB'
set firewall.wilko_phone_smb.src='wilkots'
set firewall.wilko_phone_smb.family='ipv4'
set firewall.wilko_phone_smb.src_ip='$phone/32'
set firewall.wilko_phone_smb.dest_ip='$router/32'
set firewall.wilko_phone_smb.proto='tcp'
set firewall.wilko_phone_smb.dest_port='445'
set firewall.wilko_phone_smb.target='ACCEPT'
commit firewall
UCI
[ "$(uci -c "$w/config" -C "$w/overrides" -q get firewall.wilko_phone_smb.dest_ip)" = "$router/32" ]
awk '/^    interfaces = br-lan$/ {print "    interfaces = br-lan tailscale0";n++;next} {print} END{exit !(n==1)}' orig/conf > smb.conf
chmod 0755 volume-guard.sh
chmod 0600 smb.conf phone-input.nft
{ echo 'table inet wilko_phone_syntax {'; cat phone-input.nft; echo '}'; } | nft -c -f -
[ -z "$(uci changes firewall)" ] && cmp -s orig/firewall /etc/config/firewall
changed=1
publish config/firewall /etc/config/firewall
publish phone-input.nft "$rule"
fw4 check
fw4 reload
uci show firewall.wilkots
uci show firewall.wilko_phone_smb
nft -n list chain inet fw4 input | tee input-check
grep -Fq 'iifname "tailscale0" jump input_wilkots' input-check || die 'Missing VPN interface dispatch'
nft -n list chain inet fw4 input_wilkots | tee zone-check
grep -F "ip saddr $phone ip daddr $router tcp dport 445" zone-check | grep -Fq 'accept' || die 'Missing phone-only input permission'
nft -n list chain inet fw4 wilko_smb_input
publish phone-input.nft "$dir/phone-input.nft"
publish volume-guard.sh "$guard"
"$guard" pin
publish smb.conf "$conf"
service_changed=1
/etc/init.d/ksmbd restart
ready=0
for delay in 1 2 3 4 5; do
    sleep 1
    if pidof ksmbd.mountd >/dev/null &&
        awk '$4=="0A" && $2~/:01BD$/{n++} END{exit !(n>=2)}' /proc/net/tcp /proc/net/tcp6; then ready=1;break;fi
done
[ "$ready" = 1 ] || die 'Dual-interface KSMBD listener failed to start'
"$guard" pin
nft -n list chain inet fw4 input | grep -F 'jump input_wilkots'
grep -F 'interfaces =' "$conf"
changed=0
echo 'PASS router phone-only firewall and guarded SMB binding; shields still up'
