#!/bin/bash
set -eu
[ "$(readlink /proc/self/ns/net)" != "${DEVNET_TEST_PARENT_NETNS:?run through run.py}" ] || exit 1
testdir=$(cd "$(dirname "$0")" && pwd)
w=$1
source_nft=$2
ip link set lo up
unshare -n sleep 180 & client=$!
unshare -n sleep 180 & remote=$!
server=
trap 'kill "$client" "$remote" ${server:+"$server"} 2>/dev/null || :' EXIT
for p in "$client" "$remote"; do while [ "$(readlink /proc/$p/ns/net)" = "$(readlink /proc/self/ns/net)" ]; do sleep .05; done; done
ip link add br-lan type veth peer name eth0 netns "$client"
ip link add wan0 type veth peer name eth0 netns "$remote"
ip addr add 192.0.2.1/24 dev br-lan; ip link set br-lan up
ip addr add 198.51.100.1/24 dev wan0; ip link set wan0 up
nsenter -t "$client" -n sh -ec 'ip link set lo up; ip link set eth0 up; ip addr add 192.0.2.2/24 dev eth0; ip route add default via 192.0.2.1'
nsenter -t "$remote" -n sh -ec 'ip link set lo up; ip link set eth0 up; ip addr add 198.51.100.2/24 dev eth0; ip route add default via 198.51.100.1'
sysctl -qw net.ipv4.ip_forward=1
nft -f "$source_nft"
sysctl -qw net.netfilter.nf_conntrack_acct=1
nft -f - <<'NFT'
table ip lab {
    chain set_marks {
        type filter hook prerouting priority mangle; policy accept;
        iifname "br-lan" tcp dport 8090 ct mark set 0x10000000
    }
    counter down {}
    counter up {}
    chain compare {
        type filter hook forward priority 2; policy accept;
        oifname "br-lan" tcp sport 8090 counter name down
        iifname "br-lan" tcp dport 8090 counter name up
    }
}
NFT
nsenter -t "$remote" -n python3 "$testdir/download.py" serve "$w" & server=$!
python3 "$testdir/download.py" test "$w" "$client"
