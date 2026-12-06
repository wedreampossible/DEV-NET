# stdin contains only the account record, over the encrypted, pinned SSH session.
set -eu
umask 077
dir=/etc/wilko-smb
[ -f "$dir/shared-owned" ]
/usr/libexec/wilko-smb-guard storage
cred=$(mktemp /etc/ksmbd/.wilko-pwd.XXXXXX)
trap 'rm -f "$cred"' EXIT
cat > "$cred"
# The native format is UTF-8 username, colon, base64 of a 16-byte NT hash.
awk -F: 'NF==2 && $1=="wilko-smb" && length($2)==24 && $2~/^[A-Za-z0-9+\/]+==$/ {ok=1} END{exit !(NR==1 && ok)}' "$cred"
if [ -s /etc/ksmbd/ksmbdpwd.db ]; then
    cmp -s "$cred" /etc/ksmbd/ksmbdpwd.db || die 'existing SMB credential differs; enter the original password'
else
    mv "$cred" /etc/ksmbd/ksmbdpwd.db
fi
chmod 0600 /etc/ksmbd/ksmbdpwd.db
if [ ! -f "$dir/online" ]; then
    rule=/etc/nftables.d/40-wilko-smb.nft
    if [ -f "$dir/phone-input.nft" ]; then
        cp "$dir/phone-input.nft" "$rule.new"
    else
        cat > "$rule.new" <<'NFT'
chain wilko_smb_input {
    type filter hook input priority -10; policy accept;
    tcp dport 139 drop
    iifname != "br-lan" tcp dport 445 counter drop
}
NFT
    fi
    mv "$rule.new" "$rule"
    fw4 check; fw4 reload
    nft -n list chain inet fw4 wilko_smb_input | grep -Fq 'iifname != "br-lan" tcp dport 445'
    touch "$dir/ready"
    /usr/libexec/wilko-smb-guard pin
    /etc/init.d/ksmbd enable
    /etc/init.d/ksmbd start
    ok=0
    for i in 1 2 3 4 5 6 7 8 9 10; do
        if awk '$4=="0A" && $2~/:01BD$/{ok=1}END{exit !ok}' /proc/net/tcp /proc/net/tcp6; then ok=1; break; fi
        sleep 1
    done
    [ "$ok" = 1 ] || die 'SMB listener failed to start'
    touch "$dir/online"
fi
/etc/init.d/ksmbd enabled
/usr/libexec/wilko-smb-guard pin
echo 'LAN SMB listener and persistent storage guard configured'
df -Pk /overlay /mnt/nas
cat /proc/swaps
