#!/usr/bin/env python3
"""Test the tether service in the release's x86 userspace and isolated Linux networks."""
from pathlib import Path
import hashlib
import os
import runpy
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
network = runpy.run_path(str(HERE / "test-balance.py"))
run = network["run"]
ip = network["ip"]
target = network["TARGET"]
release_hash = "55e52bb34de582a1ebe56bd50f94ff54ac7c77f5bca9cae807656d1930456da4"


def wait_for(label, check, seconds=35):
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() >= end:
            raise AssertionError("Timed out waiting for " + label)
        time.sleep(0.3)
    print("PASS", label, flush=True)


def lab(archive):
    run("mount", "--make-rprivate", "/")
    run("mount", "-t", "tmpfs", "tmpfs", "/run")
    run("mount", "-t", "sysfs", "sysfs", "/sys")
    root = Path("/run/openwrt")
    root.mkdir()
    run("tar", "--no-same-owner", "-xzf", archive, "-C", root)
    for name in ("proc", "sys", "dev"):
        run("mount", "--rbind", "/" + name, root / name)
    run("mount", "-t", "tmpfs", "tmpfs", root / "tmp")
    (root/"tmp/run/ubus").mkdir(parents=True)
    (root/"tmp/lock").mkdir()
    (root/"tmp/resolv.conf.d").mkdir()
    (root/"tmp/sysinfo").mkdir()
    (root/"tmp/sysinfo/board_name").write_text("glinet,gl-axt1800\n")
    libs = root / "lab-libs"
    libs.mkdir()
    run("mount", "--bind", "/usr/lib/x86_64-linux-gnu", libs)
    shutil.copy2(shutil.which("ip"), root/"lab-ip")
    dest = root/"sbin/ip"
    dest.unlink()
    dest.write_text('#!/bin/sh\nexec /lab-libs/ld-linux-x86-64.so.2 --library-path /lab-libs /lab-ip "$@"\n')
    dest.chmod(0o755)
    def inside(*args, **kwargs):
        return run("chroot", root, *args, **kwargs)
    def launch(*args):
        return subprocess.Popen(args, stdout=sys.stderr, stderr=sys.stderr)
    base = root/"usr/libexec/wilko-smartwan"
    policy = os.environ.get("WILKO_TEST_UPLINKS")
    if policy:
        shutil.copy2(policy, root/"usr/libexec/wilko-uplink-policy")
    launcher = runpy.run_path(str(HERE.parent/"smartwan-balance-wired.py"))
    bundle = runpy.run_path(str(HERE.parent/"htop-wired.py"))["bundle"]
    payload = bundle({n: HERE/n for n in launcher["FILES"]})
    installer = "set -eu\ndie() { echo \"$*\" >&2; exit 1; }\n" + launcher["INSTALL"].replace(
        "BUNDLE_DIGEST", hashlib.sha256(payload).hexdigest())
    for _ in range(2):
        subprocess.run(["chroot",root,"/bin/sh","-c",installer], input=payload,check=True)
    print("PASS production installer and a repeat installation",flush=True)
    good = ["10.42.17.250","255.255.255.0","10.42.17.1","10.42.17.1"]
    invalid = [
        ["192.168.1.3",good[1],"192.168.1.5",good[3]],
        ["100.89.1.3",good[1],"100.89.1.5",good[3]],
        [good[0],"255.0.255.0",*good[2:]], [good[0],"0.0.0.0",*good[2:]],
        ["10.42.17.0",*good[1:]], [*good[:2],good[0],good[3]],
        [*good[:2],"10.42.17.1 10.42.17.2",good[3]], [*good[:3],"bad-dns"],
        good+["10.42.17.33 dev lan2"], [good[0],good[1],"10.42.18.1",good[3]],
    ]
    for row in invalid:
        probe = subprocess.run(["chroot",root,"awk","-f","/usr/libexec/wilko-smartwan/lease.awk"],
                               text=True,input="\n".join(row)+"\n",capture_output=True)
        assert probe.returncode==1 and not probe.stdout,row
    print("PASS ten invalid or overlapping lease refusals",flush=True)
    # procd is PID 1 on hardware. Substitute only its start/stop dispatch here.
    init = root/"etc/init.d/wilko-balance"
    init.rename(init.with_suffix(".real"))
    init.write_text("""#!/bin/sh
case "$1" in
start) USB_ID_DIR=/tmp/phone/function PROBE_TARGETS=203.0.113.9 PROBE_INTERVAL=1 /usr/libexec/wilko-smartwan/manager.sh </dev/null >/tmp/worker.log 2>&1 & echo $! >/tmp/worker.pid ;;
stop) [ ! -s /tmp/worker.pid ] || kill "$(cat /tmp/worker.pid)" 2>/dev/null || : ;;
*) exec /etc/rc.common /etc/init.d/wilko-balance.real "$@" ;;
esac
""")
    init.chmod(0o755)
    (root/"tmp/phone/function").mkdir(parents=True)
    (root/"tmp/phone/function/driver").symlink_to("/sys/bus/usb/drivers/rndis_host")
    (root/"tmp/phone/idVendor").write_text("22d9\n")
    (root/"tmp/phone/product").write_text("unrelated phone\n")
    (root/"etc/config/network").write_text("""
config interface 'lan'
 option proto 'static'
 option device 'br-lan'
 option ipaddr '192.168.1.1/24'
config interface 'wan'
 option proto 'static'
 option device 'phy0-sta0'
 option ipaddr '192.168.0.27/24'
 option gateway '192.168.0.1'
""")
    for name in ("home","cell","client"):
        ip("netns","add",name)
        ip("-n",name,"link","set","lo","up")
    ip("link","set","lo","up")
    def pair(name,peer,addr):
        ip("link","add",name,"type","veth","peer","name","eth0","netns",peer)
        ip("-n",peer,"addr","add",addr,"dev","eth0")
        ip("-n",peer,"link","set","eth0","up")
    pair("phy0-sta0","home","192.168.0.1/24")
    pair("br-lan","client","192.168.1.2/24")
    ip("-n","client","route","add","default","via","192.168.1.1")
    for name in ("home","cell"):
        ip("-n",name,"addr","add",target+"/32","dev","lo")
        launch("ip","netns","exec",name,sys.executable,"-c",network["ECHO"],target,network["PORT"],name)
    def server(gw):
        prefix=gw.rsplit(".",1)[0]
        pair("usb0","cell",gw+"/24")
        return launch("ip","netns","exec","cell","dnsmasq","--no-daemon","--port=0",
                      "--conf-file=/dev/null","--bind-interfaces","--interface=eth0","--user=root",
                      "--group=root","--no-ping",f"--dhcp-range={prefix}.250,{prefix}.251,5m",
                      "--dhcp-option=3,"+gw,"--dhcp-option=6,"+gw,"--dhcp-leasefile=/run/cell.leases")
    launch("chroot",root,"/sbin/ubusd")
    wait_for("local ubus socket",lambda:(root/"tmp/run/ubus/ubus.sock").is_socket())
    launch("chroot",root,"/sbin/netifd","-l","3")
    wait_for("netifd home default",lambda:"192.168.0.1" in run("ip","route","show","default",capture_output=True).stdout)
    run("sysctl","-qw","net.ipv4.ip_forward=1")
    inside("/sbin/fw4","start")
    ctl="/usr/libexec/wilko-smartwan/control.sh"
    fw= (root/"etc/config/firewall").read_bytes()
    dhcp=server("10.238.78.192")
    state=root/"tmp/run/wilko-balance"
    try:
        ip("rule","add","pref","20150","lookup","main")
        conflict=subprocess.run(["chroot",root,ctl,"trial"],capture_output=True,text=True)
        assert conflict.returncode and "Occupied rule 20150" in conflict.stderr,conflict
        assert (root/"etc/config/firewall").read_bytes()==fw and not (base/"pending").exists()
        ip("rule","del","pref","20150","lookup","main")
        inside(ctl,"trial")
        time.sleep(2)
        assert not (state/"link").exists()
        assert network["flows"](21900)==["home"]
        print("PASS foreign handset ignored and home forwarding works",flush=True)
        (root/"tmp/phone/product").write_text("OnePlus 15\n")
        def balanced():
            p=state/"current"
            return p.exists() and p.read_text().startswith("BEGIN balanced")
        wait_for("USB DHCP and balanced service",balanced)
        assert "10.238.78.192" in (root/"tmp/resolv.conf.d/resolv.conf.auto").read_text()
        flows=network["flows"](22000,100)
        assert flows.count("home")==flows.count("cell")==50, flows
        print("PASS 50 home and 50 USB flows through fw4; negotiated DNS published",flush=True)
        if policy:
            import json
            def configure(mode, percent, home, usb):
                raw=json.dumps(dict(mode=mode,percent=percent,home=home,usb=usb))
                out=inside("/usr/libexec/wilko-uplink-policy","rpc","set",input=raw,capture_output=True)
                assert json.loads(out.stdout)["ok"],out.stdout
            def weights():
                out=inside("/usr/libexec/wilko-uplink-policy","rpc","status",capture_output=True)
                return json.loads(out.stdout)["effective"]
            configure("manual",30,True,True)
            wait_for("manual 30/70 routing",lambda:weights()==[30,70])
            assert network["flows"](22800,100).count("home")==30
            configure("manual",30,False,True)
            wait_for("USB-only selection",lambda:weights()==[0,100])
            assert network["flows"](23000,10)==["cell"]*10
            configure("manual",30,False,False)
            wait_for("both off",lambda:(state/"current").read_text().startswith("BEGIN offline"))
            inside("/sbin/fw4","reload")
            rules=inside("nft","list","chain","inet","fw4","wilko_uplink_selection",capture_output=True).stdout
            assert rules.count("counter packets")==2
            out=subprocess.run(["ip","netns","exec","client","ping","-c","1","-W","1",target],capture_output=True)
            assert out.returncode
            configure("manual",50,True,False)
            wait_for("home-only selection",lambda:weights()==[100,0])
            assert network["flows"](23100,10)==["home"]*10
            configure("manual",50,True,True)
            wait_for("return to both links",lambda:weights()==[50,50])
        inside("/sbin/fw4","reload")
        assert network["flows"](22200,4).count("cell")==2
        ip("-n","home","addr","del",target+"/32","dev","lo")
        wait_for("failed home Internet moves new flows to cellular",lambda:(state/"current").read_text().startswith("BEGIN cellular"))
        for options in ([],["mark","0x80000"]):
            route=run("ip","route","get",target,*options,capture_output=True).stdout
            assert "dev usb0" in route,route
        ip("-n","home","addr","add",target+"/32","dev","lo")
        wait_for("Wi-Fi recovery while USB stays online",balanced)
        dhcp.terminate(); dhcp.wait()
        ip("link","del","usb0")
        wait_for("unplug removes USB rule, lease and table",lambda:not (state/"engine-owned").exists() and not (state/"net-owned").exists())
        assert network["flows"](22300,8)==["home"]*8
        os.unlink("/run/cell.leases")
        dhcp=server("10.42.17.1")
        wait_for("reattach with a different DHCP gateway",balanced)
        assert "10.42.17.1" in (state/"current").read_text()
        inside(ctl,"confirm")
        inside(ctl,"rollback")
        assert (root/"etc/config/firewall").read_bytes()==fw
        assert not (state/"engine-owned").exists() and not (state/"net-owned").exists()
        assert network["flows"](22400,4)==["home"]*4
        print("PASS confirm and rollback, byte-for-byte firewall restore, home forwarding",flush=True)
        inside(ctl,"trial")
        token=(base/"pending").read_text().split()[1]
        inside(ctl,"expire","old-token")
        assert (base/"pending").exists()
        inside("/sbin/uci","set","firewall.@defaults[0].synflood_rate=30/s")
        inside("/sbin/uci","commit","firewall")
        inside(ctl,"expire",token)
        assert not (base/"pending").exists() and not (state/"engine-owned").exists()
        assert "usb0" not in (root/"etc/config/firewall").read_text()
        assert inside("/sbin/uci","get","firewall.@defaults[0].synflood_rate",capture_output=True).stdout.strip()=="30/s"
        print("PASS active timer token rolls back and preserves an unrelated firewall edit",flush=True)
    finally:
        path=root/"tmp/worker.log"
        if path.exists(): print(path.read_text(), file=sys.stderr)


if __name__=="__main__":
    if len(sys.argv)==2:
        archive=Path(sys.argv[1]).resolve()
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=release_hash:
            raise SystemExit("Use the OpenWrt 25.12.6 x86-64 rootfs release tarball.")
        ids=[os.readlink("/proc/self/ns/"+n) for n in ("net","mnt","user")]
        os.execvp("unshare",["unshare","-Urnmpf","--mount-proc","--kill-child",sys.executable,
                             __file__,"--lab",str(archive),*ids])
    if (len(sys.argv)!=6 or sys.argv[1]!="--lab" or os.getpid()!=1 or
        any(os.readlink("/proc/self/ns/"+n)==s for n,s in zip(("net","mnt","user"),sys.argv[3:])) or
        Path("/proc/self/uid_map").read_text().split()[-1]!="1"):
        raise SystemExit("Pass the path to the x86-64 release rootfs archive.")
    lab(sys.argv[2])
