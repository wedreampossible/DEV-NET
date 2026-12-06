"""Check the marked forward paths and their IPv4 TTL at late postrouting."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import ipaddress
import re
import runpy
import secrets
import socket
import sys
import time

speed = runpy.run_path(str(Path(__file__).with_name('smartwan-speed-test.py')))
target = str(ipaddress.IPv4Address(socket.gethostbyname(speed['HOST'])))
transport = speed['TRANSPORT']
wired = transport['TRANSPORT']['WIRED']
source = str(ipaddress.IPv4Address(transport['TRANSPORT']['wired_source']()))
table = 'wilko_check_' + secrets.token_hex(5)
expected = int(sys.argv[1])
assert expected in (56, 64)
with TemporaryDirectory() as tmp, ExitStack() as sockets:
    ssh = transport['pinned_ssh'](Path(tmp))
    def remote(body):
        return speed['remote'](ssh, 'set -eu\n[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]\n' + body)
    state = speed['check_state'](ssh)
    addrs = {label: line.split(' inet ')[1].split('/')[0] for label,line in zip(('home','usb'),state.splitlines(),strict=True)}
    # Allocate source ports first. Unrelated clients and flows cannot hit these counters.
    clients = []
    for _ in range(20):
        s = sockets.enter_context(socket.socket(socket.AF_INET,socket.SOCK_STREAM))
        s.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,wired.encode()+b'\0')
        s.setsockopt(socket.IPPROTO_IP,socket.IP_TTL,57)
        s.settimeout(6)
        s.bind((source,0))
        clients.append(s)
    ports = [s.getsockname()[1] for s in clients]
    match = f'iifname "br-lan" ip saddr {source} ip daddr {target} tcp sport {{ '+', '.join(map(str,ports))+' } tcp dport 443 tcp flags & (syn | ack) == syn'
    entries = []
    for name,dev,want in [('home','phy0-sta0',56),('usb','usb0',expected)]:
        for cond,tag in [(str(want),'ok'),('!= '+str(want),'wrong')]:
            entries.append(f'add rule ip {table} observe {match} oifname "{dev}" ip ttl {cond} counter comment "{name}_{tag}"')
    setup = f'add table ip {table}\nadd chain ip {table} observe {{ type filter hook postrouting priority -148; policy accept; }}\n'+'\n'.join(entries)
    cleanup = f'nft delete table ip {table}'
    remote(f'if nft list table ip {table} >/dev/null 2>&1; then exit 2; fi\nsetsid sh -c \'sleep 90; {cleanup} 2>/dev/null || :\' </dev/null >/dev/null 2>&1 &\nnft -f - <<\'NFT\'\n{setup}\nNFT')
    try:
        with ThreadPoolExecutor(max_workers=20) as pool:
            list(pool.map(lambda sock: sock.connect((target,443)),clients))
        # The listener may close idle TCP sockets. Count all conntrack states
        # for these exact ports, including connections already in TIME_WAIT.
        rows = {}
        wanted = set(ports)
        lookup = """awk '$3=="tcp" && $7=="src=SOURCE" && $8=="dst=DEST" && $10=="dport=443" {
            for(i=11;i<=NF;i++){if($i~/^dst=/)nat=substr($i,5); if($i~/^mark=/)mark=substr($i,6)}
            print substr($9,7), mark, nat
        }' /proc/net/nf_conntrack""".replace('SOURCE',source).replace('DEST',target)
        for attempt in range(5):
            for line in remote(lookup).splitlines():
                port,mark,addr = line.split()
                port = int(port)
                if port in wanted:
                    path = speed['MARKS'][int(mark) & 0x30000000]
                    assert addrs[path] == addr
                    rows[port] = path
            if len(rows) == len(ports):
                break
            time.sleep(.15)
        paths = Counter(rows.values())
        read = remote(f'nft list chain ip {table} observe')
        counts = dict((label,int(n)) for n,label in re.findall(r'counter packets (\d+) bytes \d+ comment "(\w+)"',read))
        assert sum(paths.values()) == 20 and all(paths[n] > 0 for n in ['home','usb']),(paths,counts)
        for name in ('home','usb'):
            assert counts[name+'_wrong'] == 0 and counts[name+'_ok'] >= paths[name],counts
        print(f'20 new wired TCP connections completed. Conntrack and source NAT verified {paths["home"]} home and {paths["usb"]} USB.')
        print(f'Wired sender TTL 57. Home SYN packets with TTL 56: {counts["home_ok"]}. USB SYN packets with TTL {expected}: {counts["usb_ok"]}. Unexpected TTL packets: 0.')
    finally:
        remote(cleanup)
        print('Temporary observation table removed.')
