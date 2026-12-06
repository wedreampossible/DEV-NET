# Called from the wired installer with a verified bundle unpacked in private tmpfs.
set -eu
umask 077
exec 7>/var/run/wilko-balance-control.lock
flock -x 7
exec 8>/var/lock/wilko-dashboard.lock
flock -x 8
exec 9>/var/lock/wilko-dashboard-install.lock
flock -x 9
fw=/etc/config/firewall
pcfile=/etc/wilko-smb/dashboard-laptop.json
guard=/etc/nftables.d/40-wilko-smb.nft
saved=/etc/wilko-smb/phone-input.nft
web=/etc/nftables.d/43-wilko-phone-web.nft
validator=/usr/share/wilko-dashboard/check-phone.uc
pc=$(jsonfilter -i pc.json -e '@.ip')
smb=$(jsonfilter -i pc.json -e '@.smb' || :)
tailscale status --json > status
tailscale debug prefs > prefs
tailscale debug netmap > map
ucode -e 'import {readfile} from "fs"; let s=json(readfile("status")),pc=json(readfile("pc.json"));
    for(let k in s.Peer||{}) { let p=s.Peer[k]; if(p.ID===pc.id && p.HostName=="wilko-pc" && lc(p.OS)=="linux" &&
        index(p.TailscaleIPs,pc.ip)>=0 && p.Online && p.UserID===s.Self.UserID) exit(0); } exit(1);'
if [ -e studio.json ]; then
    cmp -s studio.json /etc/wilko-smb/studio-phone.json
    ucode validator status prefs map studio pc.json
else
    [ ! -e /etc/wilko-smb/studio-phone.json ]
fi
if [ "$smb" = true ]; then
    ucode validator status prefs map laptop-smb pc.json
else
    ucode validator status prefs map laptop pc.json
fi
[ "$(uci -q get firewall.wilkots.input)" = REJECT ]
[ "$(uci -q get firewall.wilkots.forward)" = REJECT ]
[ "$(uci -q get firewall.wilkots.device)" = tailscale0 ]
[ -z "$(uci changes firewall)" ]
/usr/libexec/wilko-smb-guard pin
accepts() {
    nft -n list chain inet fw4 input_wilkots | grep -F "ip saddr $pc ip daddr 100.110.245.99 tcp dport $1 " | grep -Fq accept
}
verify() {
    cmp -s guard "$guard" && cmp -s guard "$saved" && cmp -s web "$web" &&
    cmp -s validator "$validator" && cmp -s pc.json "$pcfile" &&
    accepts 443 && { [ "$smb" != true ] || accepts 445; } &&
    nft -n list chain inet fw4 wilko_phone_dashboard | grep -F "ip saddr $pc ip daddr 100.110.245.99 tcp dport 8443" | grep -Fq 'dnat ip to 100.110.245.99:443' &&
    /usr/libexec/wilko-smb-guard pin
}
[ ! -L "$pcfile" ]
if [ -e "$pcfile" ]; then
    if verify; then echo "PASS laptop rules already installed"; exit 0; fi
    [ "$smb" = true ]
    ucode -e 'import {readfile} from "fs"; let old=json(readfile("/etc/wilko-smb/dashboard-laptop.json")), pc=json(readfile("pc.json")); exit(old.id===pc.id && old.ip===pc.ip && !old.smb ? 0 : 1);'
    cmp -s dashboard-only "$guard"
    cmp -s web "$web"
    accepts 443
    if ! cmp -s validator "$validator"; then
        echo "05f23ead895475ce9d045c3b406f148c240b73112b860c3f4be9180b742969f7  $validator" | sha256sum -cs -
    fi
else
    [ -z "$(uci -q get firewall.wilko_pc_web)" ]
    cmp -s base-guard "$guard"
    echo "a73a2315a9633930ac2894e5046ad9c547c8b0a742392928b45a0612cfd96683  $web" | sha256sum -cs -
    if ! cmp -s validator "$validator"; then
        echo "bebc75c0ae63adc001377d39cfff1c28e82b7b4d7208f2b3b310406156f14f68  $validator" | sha256sum -cs -
    fi
fi
[ -z "$(uci -q get firewall.wilko_pc_smb)" ]
cmp -s "$guard" "$saved"
mkdir staged override delta before
cp -p "$fw" before/firewall
cp -p "$fw" staged/firewall
cp -p "$guard" before/guard
cp -p "$web" before/web
cp -p "$validator" before/validator
edit() { uci -c "$PWD/staged" -C "$PWD/override" -t "$PWD/delta" "$@"; }
add_rule() {
    rule="firewall.$1"
    edit set "$rule=rule"
    edit set "$rule.name=$2"
    edit set "$rule.src=wilkots"
    edit set "$rule.family=ipv4"
    edit set "$rule.src_ip=$pc/32"
    edit set "$rule.dest_ip=100.110.245.99/32"
    edit set "$rule.proto=tcp"
    edit set "$rule.dest_port=$3"
    edit set "$rule.target=ACCEPT"
}
if [ -e "$pcfile" ]; then
    cp -p "$pcfile" before/pc.json
else
    add_rule wilko_pc_web 'WILKO laptop dashboard' 443
fi
if [ "$smb" = true ]; then add_rule wilko_pc_smb 'WILKO laptop SMB' 445; fi
edit commit firewall
{ echo 'table inet wilko_pc_check {'; cat guard web; echo '}'; } | nft -c -f -
publish() {
    if cmp -s "$1" "$2"; then return 0; fi
    scratch=$(mktemp "${2%/*}/.wilko-pc.XXXXXX")
    cp -p "$1" "$scratch" && mv -f "$scratch" "$2"
}
rollback() {
    if cmp -s staged/firewall "$fw"; then publish before/firewall "$fw"; fi
    if cmp -s guard "$guard"; then publish before/guard "$guard"; fi
    if cmp -s guard "$saved"; then publish before/guard "$saved"; fi
    if cmp -s web "$web"; then publish before/web "$web"; fi
    if cmp -s validator "$validator"; then publish before/validator "$validator"; fi
    if cmp -s pc.json "$pcfile"; then
        if [ -f before/pc.json ]; then publish before/pc.json "$pcfile"; else rm "$pcfile"; fi
    fi
    fw4 check && fw4 reload
}
cmp -s before/firewall "$fw"
[ -z "$(uci changes firewall)" ]
trap rollback EXIT
publish pc.json "$pcfile"
publish validator "$validator"
publish web "$web"
publish guard "$guard"
publish guard "$saved"
publish staged/firewall "$fw"
fw4 check
fw4 reload
verify
trap - EXIT
echo "PASS wilko-pc rules for $pc (SMB=${smb:-false}), enrolled phone and storage guard"
