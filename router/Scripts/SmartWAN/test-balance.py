#!/usr/bin/env python3
"""Exercise the OpenWrt preview with real IPv4 flows inside disposable Linux namespaces."""
from collections import Counter
from pathlib import Path
import os
import queue
import subprocess
import sys
import threading

HERE = Path(__file__).resolve().parent
TARGET = "203.0.113.9"
PORT = "17777"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def ip(*args):
    run("ip", *args)


def pair(device, peer, router_ip, peer_ip):
    ip("link", "add", device, "type", "veth", "peer", "name", "eth0", "netns", peer)
    ip("addr", "add", router_ip, "dev", device)
    ip("link", "set", device, "up")
    ip("-n", peer, "addr", "add", peer_ip, "dev", "eth0")
    ip("-n", peer, "link", "set", "eth0", "up")


def phone(gateway):
    pair("usb0", "cell", gateway.rsplit(".", 1)[0]+".250/24", gateway+"/24")
    ip("route", "add", "default", "via", gateway, "dev", "usb0", "metric", "200")


ECHO = """
import socket, sys
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
s.bind((sys.argv[1],int(sys.argv[2])))
print('ready',flush=True)
while True:
    payload,address=s.recvfrom(128)
    s.sendto(sys.argv[3].encode(),address)
"""
CLIENT = """
import socket,sys
target=(sys.argv[1],int(sys.argv[2]))
for port in range(int(sys.argv[3]),int(sys.argv[3])+int(sys.argv[4])):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.settimeout(1)
        s.bind(('192.168.1.2',port))
        s.sendto(b'?',target)
        try: print(s.recv(32).decode())
        except TimeoutError: print('unreachable')
"""


def flows(port, count=1):
    result = run("ip","netns","exec","client",sys.executable,"-c",CLIENT,TARGET,PORT,
                 str(port),str(count),capture_output=True)
    return result.stdout.splitlines()


def snapshots(stream, events):
    block = []
    for line in stream:
        if line.strip() == "END":
            events.put(block)
            block = []
        else:
            block.append(line.rstrip())


def next_plan(events, wanted, install_rules=False):
    block = events.get(timeout=20)
    mode = block[0].split()[1]
    if mode != wanted:
        raise AssertionError(f"Expected {wanted}, received {block[0]}")
    def batch(prefix):
        return "".join(line[len(prefix):]+"\n" for line in block[1:] if line.startswith(prefix))
    run("ip","-4","-batch","-",input=batch("IP "))
    if install_rules:
        run("ip","-4","-batch","-",input=batch("RULE "))
    run("nft","-f","-",input=batch("NFT "))
    print(block[0], flush=True)
    return block[0]


def exercise():
    # Mount a private /run before ip-netns creates its named handles.
    run("mount","--make-rprivate","/")
    run("mount","-t","tmpfs","tmpfs","/run")
    Path("/run/netns").mkdir()
    for ns in ("client","home","cell"):
        ip("netns","add",ns)
        ip("-n",ns,"link","set","lo","up")
    ip("link","set","lo","up")
    run("sysctl","-qw","net.ipv4.ip_forward=1")
    pair("br-lan","client","192.168.1.1/24","192.168.1.2/24")
    ip("-n","client","route","add","default","via","192.168.1.1")
    pair("phy0-sta0","home","192.168.0.27/24","192.168.0.1/24")
    ip("route","add","default","via","192.168.0.1","dev","phy0-sta0")
    for ns in ("cell","home"):
        ip("-n",ns,"addr","add",TARGET+"/32","dev","lo")
    run("nft","-f","-",input="""table ip lab {
        chain nat_out {
            type nat hook postrouting priority srcnat; policy accept;
            oifname { "phy0-sta0", "usb0" } masquerade
        }
    }""")
    # Simulate Tailscale's more-specific route and rules preceding the WAN policies.
    ip("link","add","tailscale0","type","dummy")
    ip("link","set","tailscale0","up")
    ip("route","add","100.118.6.33/32","dev","tailscale0","table","52")
    ip("rule","add","pref","5270","lookup","52")
    children = []
    try:
        for ns in ("home","cell"):
            srv = subprocess.Popen(["ip","netns","exec",ns,sys.executable,"-c",ECHO,TARGET,PORT,ns],
                                   stdout=subprocess.PIPE,text=True)
            children.append(srv)
            assert srv.stdout.readline().strip()=="ready"
        env = dict(os.environ, PROBE_TARGETS=TARGET, PROBE_INTERVAL="1")
        weight = int(env.setdefault("HOME_PERCENT","28"))
        watcher = subprocess.Popen(["busybox","ash",str(HERE/"balance-preview.sh")],
                                   env=env,stdout=subprocess.PIPE,text=True)
        children.append(watcher)
        events = queue.Queue()
        threading.Thread(target=snapshots,args=(watcher.stdout,events),daemon=True).start()
        next_plan(events,"home",install_rules=True)
        assert flows(22000)==["home"]
        phone("10.238.78.192")
        next_plan(events,"balanced")
        series=flows(22100,100)
        assert Counter(series)=={"home":weight,"cell":100-weight},Counter(series)
        assert flows(22000)==["home"]
        old_cell=22100+series.index("cell")
        old_home=22100+series.index("home")
        for port,expected in ((old_cell,"cell"),(old_home,"home")):
            assert flows(port)==[expected]
        print(f"PASS {weight} home / {100-weight} cellular new flows; existing flows stayed pinned")
        for dest,dev in (("100.118.6.33","tailscale0"),("192.168.1.1","lo"),
                         ("192.168.0.1","phy0-sta0")):
            actual=run("ip","-4","route","get",dest,"from","192.168.1.2","iif","br-lan",
                       "mark","0x20000000",capture_output=True).stdout
            assert "dev "+dev in actual,actual
        ip("link","del","usb0")
        next_plan(events,"home")
        assert flows(22300,8)==["home"]*8
        assert flows(old_home)==["home"]
        phone("10.42.17.1")
        assert next_plan(events,"balanced").endswith("10.42.17.1")
        # Keep Wi-Fi and DHCP up while its internet probe and service disappear.
        ip("-n","home","addr","del",TARGET+"/32","dev","lo")
        next_plan(events,"cellular")
        assert flows(22400,8)==["cell"]*8
        ip("-n","cell","addr","del",TARGET+"/32","dev","lo")
        next_plan(events,"offline")
        assert flows(22500)==["unreachable"]
        ip("-n","home","addr","add",TARGET+"/32","dev","lo")
        next_plan(events,"home")
        assert flows(22600)==["home"]
        ip("-n","cell","addr","add",TARGET+"/32","dev","lo")
        next_plan(events,"balanced")
        print("PASS unplug, new USB gateway, internet loss with link up, both down, recovery, LAN and Tailscale routes")
    finally:
        for proc in reversed(children):
            proc.terminate()
            proc.wait(timeout=4)


if __name__ == "__main__":
    if not sys.argv[1:]:
        # Pid namespace kills every remaining test process on exit, including on interruption.
        originals=[os.readlink("/proc/self/ns/"+n) for n in ("net","mnt","user")]
        os.execvp("unshare",["unshare","-Urnmpf","--mount-proc","--kill-child",
                             sys.executable,__file__,"--lab",*originals])
    if (len(sys.argv)!=5 or sys.argv[1]!="--lab" or
        any(os.readlink("/proc/self/ns/"+n)==s for n,s in zip(("net","mnt","user"),sys.argv[2:])) or
        Path("/proc/self/uid_map").read_text().split()[-1]!="1" or os.getpid()!=1):
        raise SystemExit("Run without arguments to create the isolated test networks.")
    exercise()
