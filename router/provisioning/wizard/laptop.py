#!/usr/bin/env python3
"""DEV-NET spare commissioning wizard for Xubuntu."""
import argparse
import base64
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys
import tempfile
import time
import webbrowser
from xml.etree import ElementTree as ET

STATE = Path.home() / ".local/state/devnet-wizard"
FOLDER_ID = "devnet-studio-v1"
DEVICE = r"[A-Z2-7]{7}(?:-[A-Z2-7]{7}){7}"
IMAGE = {"GL.iNet stock firmware":"factory.bin","U-Boot recovery":"factory.ubi","Upstream OpenWrt":"sysupgrade.bin"}


def sha(p):
    with p.open("rb") as src:
        return hashlib.file_digest(src,"sha256").hexdigest()


def firmware(kit, kind):
    cfg = json.loads((kit/"kit.json").read_text())
    if cfg["board"] != "glinet,gl-axt1800":
        raise ValueError("Kit is for a different model.")
    name = next(n for n in cfg["images"] if n.endswith("-"+IMAGE[kind]))
    if Path(name).name != name:
        raise ValueError("Unexpected image filename")
    p=kit/"firmware"/name
    if sha(p) != cfg["images"][name]:
        raise ValueError("Firmware checksum mismatch. Use the verified laptop backup.")
    return p


# RFC 1918 and RFC 6598 define these address ranges independently of local settings.
def lan(value):
    addr=ipaddress.IPv4Address(value)
    if not any(addr in n for n in map(ipaddress.ip_network,((0xc0a80000,16),(0x0a000000,8),(0xac100000,12)))):
        raise ValueError("Enter the wired spare's private LAN IPv4 address.")
    return str(addr)


def tail(value):
    addr=ipaddress.IPv4Address(value)
    if addr not in ipaddress.ip_network((0x64400000, 10)):
        raise ValueError("Pairing needs the router's Tailscale IPv4 address.")
    return str(addr)


def invite(code):
    ident,sep,addr=code.strip().removeprefix("DEVNET1/").partition("@")
    if not sep or not re.fullmatch(DEVICE,ident):
        raise ValueError("Paste the complete STUDIO pairing code from the other router.")
    return ident,tail(addr)


def sync_xml(body, own, local_ip, other, remote_ip, folder="/tmp/devnet-files/STUDIO", port=22000, peer_port=22000):
    if not re.fullmatch(DEVICE,own) or not re.fullmatch(DEVICE,other) or own==other or (local_ip,port)==(remote_ip,peer_port):
        raise ValueError("Two distinct router identities and endpoints are required.")
    root=ET.fromstring(body)
    if root.tag!="configuration" or not any(d.get("id")==own for d in root.findall("device")):
        raise ValueError("Local sync identity did not match its configuration.")
    if any(d.get("id") not in (own,other) for d in root.findall("device")) or any(f.get("id")!=FOLDER_ID for f in root.findall("folder")):
        raise ValueError("A different library or router is already paired.")
    for d in root.findall("device"):
        if d.get("id")==other:root.remove(d)
    for f in root.findall("folder"):root.remove(f)
    peer=ET.SubElement(root,"device",id=other,name="STUDIO peer",introducer="false")
    ET.SubElement(peer,"address").text=f"tcp://{remote_ip}:{peer_port}"
    f=ET.SubElement(root,"folder",id=FOLDER_ID,label="STUDIO",path=folder,type="sendreceive",
                    rescanIntervalS="60",fsWatcherEnabled="true",ignorePerms="true")
    for key in (own,other):ET.SubElement(f,"device",id=key)
    ver=ET.SubElement(f,"versioning",type="simple");ET.SubElement(ver,"param",key="keep",val="5")
    root.find("gui").set("enabled","false")
    opts=root.find("options")
    for key,val in {"listenAddress":f"tcp://{local_ip}:{port}","globalAnnounceEnabled":"false",
                    "localAnnounceEnabled":"false","relaysEnabled":"false","natEnabled":"false",
                    "startBrowser":"false","urAccepted":"-1","crashReportingEnabled":"false","autoUpgradeIntervalH":"0"}.items():
        for old in opts.findall(key):opts.remove(old)
        ET.SubElement(opts,key).text=val
    return ET.tostring(root,encoding="utf-8",xml_declaration=True)


def account_records(owner,studio):
    if owner==studio or min(len(owner),len(studio))<8 or max(len(owner.encode()),len(studio.encode()))>200:
        raise ValueError("Choose two different passwords of 8–200 bytes.")
    def nt(password):
        raw=sp.check_output(["openssl","dgst","-provider","legacy","-md4","-binary"],input=password.encode("utf-16le"))
        return base64.b64encode(raw).decode()
    salt=os.urandom(16)
    web={"Mode":"write","Salt":salt.hex(),"Hash":hashlib.pbkdf2_hmac("sha256",studio.encode(),salt,600000).hex()}
    return (nt(owner)+"\n"+nt(studio)+"\n"+json.dumps(web)+"\n").encode()


class Session:
    def __init__(self,name,addr,work):
        self.addr=lan(addr)
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?",name):
            raise ValueError("Use a router name of up to 40 lowercase letters, numbers or dashes.")
        self.name=name
        self.ssh=["ssh","-4","-F","/dev/null","-o","StrictHostKeyChecking=ask","-o","HostKeyAlgorithms=ssh-ed25519",
                  "-o","HostKeyAlias=devnet-"+name,"-o","UserKnownHostsFile="+str(STATE/"known_hosts"),
                  "-o","GlobalKnownHostsFile=/dev/null","-o","ForwardAgent=no","-o","ClearAllForwardings=yes",
                  "-o","ConnectTimeout=6","-o","ControlMaster=auto","-o","ControlPersist=90",
                  "-o","ControlPath="+str(work/"ssh"),"root@"+self.addr]

    def command(self,*argv,data=None):
        return sp.check_output(self.ssh+[shlex.join(argv)],input=data)

    def unit(self,*args,data=None):
        return self.command("/usr/sbin/devnet-unit",*args,data=data)

    def inspect(self):
        # A marker in the immutable image keeps these calls off the original production router.
        self.command("test","-f","/rom/usr/share/devnet/wizard/platform.sh")
        state=dict(x.split("=",1) for x in self.unit("inspect").decode().splitlines() if "=" in x)
        if state.get("board")!="glinet,gl-axt1800":
            raise ValueError("This is not the wizard image on a Slate AX.")
        return state

    def close(self):
        sp.run(self.ssh[:-1]+["-O","exit",self.ssh[-1]],stdout=sp.DEVNULL,stderr=sp.DEVNULL)


def password(label):
    first=getpass.getpass(label+" password: ")
    if first!=getpass.getpass("Type it again: "):raise ValueError("Passwords did not match.")
    return first


def report(s):
    addr=s.get("tail") or "your-router-LAN-IP"
    print("\nOwner in File Manager: smb://"+addr+"/PRIVATE   User: dn-owner")
    print("Shared in File Manager: smb://"+addr+"/STUDIO   User: dn-studio or dn-owner")
    print("Studio in a browser: https://"+addr+":9443/media/studio/")
    print("Use the Studio password on the browser sign-in page. For remote use, connect Tailscale first.")


def connect_flow(action):
    print("Use Ethernet to the spare. Unplug this setup cable from the working router. Set a new root password in the spare’s LuCI first.")
    name=input("Name for this spare [devnet-spare]: ").strip() or "devnet-spare"
    addr=input("Spare LAN address: ").strip()
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory() as tmp:
        session=Session(name,addr,Path(tmp))
        try:
            s=session.inspect()
            if s.get("unit") and s["unit"]!=name:
                raise ValueError("Use the previously enrolled name "+s["unit"]+".")
            if action=="prepare":
                if s.get("storage")=="online":
                    print("The enrolled card is already active.");return
                cid=s.get("card","")
                if not re.fullmatch("[0-9a-fA-F]{32}",cid):raise ValueError("Insert a fresh microSD in the spare and retry.")
                print(f"Card {cid} · {int(s['sectors'])/2097152:.1f} GiB. Preparing will erase this card and create Extroot and data volumes.")
                if input("Type ERASE "+cid[-8:]+" to prepare only this card: ").strip()!="ERASE "+cid[-8:]:
                    print("Cancelled.");return
                print(session.unit("prepare",cid,name).decode())
                if input("Reboot the spare onto the card now? [y/N] ").lower()=="y":
                    try:session.unit("reboot-card")
                    except sp.CalledProcessError as e:
                        if e.returncode!=255:raise
                    print("Reconnect after the spare boots, then choose Set up access.")
                return
            if s.get("storage")!="online":raise ValueError("Prepare the card and boot the spare from it first.")
            if action=="access":
                if s.get("accounts")!="ready" or input("Replace existing share passwords? [y/N] ").lower()=="y":
                    creds=account_records(password("Owner · PRIVATE and STUDIO"),password("Studio · STUDIO only"))
                    print(session.unit("accounts",data=creds).decode())
                if not s.get("tail"):
                    print("Connect the spare WAN to the internet. Open the official Tailscale sign-in link shown next.",flush=True)
                    p=sp.Popen(session.ssh+[shlex.join(["/usr/sbin/devnet-unit","login"])],stdout=sp.PIPE,stderr=sp.STDOUT,text=True)
                    try:
                        for line in p.stdout:
                            print(line.rstrip(),flush=True)
                            url=re.search(r"https://login\.tailscale\.com/a/[A-Za-z0-9_-]+",line)
                            if url:webbrowser.open(url[0])
                        if p.wait():raise ValueError("Tailscale sign-in did not finish. Retry Set up access.")
                    finally:
                        if p.poll() is None:p.terminate();p.wait()
                for _ in range(15):
                    s=session.inspect()
                    if s.get("shares")=="online" and s.get("tail"):break
                    time.sleep(1)
                if s.get("shares")!="online" or not s.get("tail"):raise ValueError("Shares or Tailscale are still starting. Use Check status.")
                report(s)
                print("Studio HTTPS certificate fingerprint:",session.unit("fingerprint").decode().strip())
            elif action=="pair":
                myip=tail(s.get("tail",""))
                cfg=session.unit("sync-read");own=session.unit("sync-id").decode().strip()
                if not re.fullmatch(DEVICE,own):raise ValueError("Unable to read this router’s sync identity.")
                print("\nYour STUDIO pairing code:\nDEVNET1/"+own+"@"+myip)
                code=input("\nOther router’s code (Enter to finish without pairing): ").strip()
                if not code:return
                other,ip=invite(code)
                new=sync_xml(cfg,own,myip,other,ip)
                print("Pairing STUDIO with",ip,"enables two-way changes and deletions. Five older versions are retained for incoming changes.")
                if input("Pair this router? [y/N] ").lower()=="y":
                    session.unit("sync-write",ip,data=new)
                    print("Saved on this router. Enter this router’s code on the other one. Their tailnet policies must allow peer TCP 22000.")
            else:
                print(json.dumps(s,indent=2))
                if s.get("shares")=="online":report(s)
        finally:session.close()


def gui(kit,smoke=False):
    import gi
    gi.require_version("Gtk","3.0")
    from gi.repository import Gtk, GLib
    win=Gtk.Window(title="DEV-NET Setup")
    win.set_default_size(620,460);win.set_border_width(24)
    box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12);win.add(box)
    head=Gtk.Label(xalign=0);head.set_markup("<big><b>Set up a DEV-NET router</b></big>");box.pack_start(head,False,False,0)
    desc=Gtk.Label(label="GL.iNet Slate AX · GL-AXT1800 · OpenWrt "+json.loads((kit/"kit.json").read_text())["release"],xalign=0)
    box.pack_start(desc,False,False,0)
    stack=Gtk.Notebook();box.pack_start(stack,True,True,0)
    def page(title,info):
        b=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12);b.set_border_width(16)
        l=Gtk.Label(label=info,xalign=0);l.set_line_wrap(True);b.pack_start(l,False,False,0)
        stack.append_page(b,Gtk.Label(label=title));return b
    status=Gtk.Label(xalign=0);status.set_line_wrap(True);status.set_selectable(True)
    def button(b,label,fn):
        x=Gtk.Button(label=label)
        def click(*_):
            try:fn()
            except Exception as e:status.set_text(str(e))
        x.connect("clicked",click);b.pack_start(x,False,False,0);return x
    def terminal(action):
        sp.Popen(["xfce4-terminal","--disable-server","--title=DEV-NET · "+action,"--execute",sys.executable,str(Path(__file__).resolve()),"--action",action,"--hold"])
    b=page("1 · Firmware","Connect the spare to the laptop by Ethernet. Read the model on its label, then select its current firmware.")
    combo=Gtk.ComboBoxText()
    for x in IMAGE:combo.append_text(x)
    combo.set_active(0);b.pack_start(combo,False,False,0)
    def locate():
        p=firmware(kit,combo.get_active_text());status.set_text("Verified image: "+p.name)
        result=sp.run(["gdbus","call","--session","--dest","org.freedesktop.FileManager1","--object-path","/org/freedesktop/FileManager1","--method","org.freedesktop.FileManager1.ShowItems","['"+p.as_uri()+"']",""],capture_output=True)
        if result.returncode:sp.Popen(["xdg-open",str(p.parent)])
    button(b,"Show the verified flash image",locate)
    button(b,"Open flashing instructions",lambda:sp.Popen(["xdg-open",str(kit/"START-HERE.md")]))
    b=page("2 · Card","Once the wizard firmware boots, set the spare’s root password in LuCI. Insert the fresh microSD. The terminal shows its identity and capacity before you approve erasing it.")
    button(b,"Prepare microSD on the spare",lambda:terminal("prepare"))
    b=page("3 · Access","After the card reboot, connect the spare WAN to the internet. Choose separate owner and Studio passwords, then sign into Tailscale in your browser.")
    button(b,"Set up passwords and Tailscale",lambda:terminal("access"))
    button(b,"Check storage and share addresses",lambda:terminal("status"))
    b=page("4 · STUDIO","Use this on both commissioned routers. Exchange their pairing codes to sync STUDIO. PRIVATE stays on its owner’s card.")
    button(b,"Show or enter a STUDIO pairing code",lambda:terminal("pair"))
    box.pack_end(status,False,False,0);win.connect("destroy",Gtk.main_quit);win.show_all()
    if smoke:
        for i in range(4):stack.set_current_page(i)
        GLib.timeout_add(200,lambda: (win.destroy(),False)[1])
    Gtk.main()


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--action",choices=["prepare","access","status","pair"]);p.add_argument("--hold",action="store_true")
    p.add_argument("--kit",type=Path);p.add_argument("--smoke",action="store_true")
    a=p.parse_args()
    try:
        if a.action:connect_flow(a.action)
        else:
            bundled = Path(__file__).resolve().parent
            kit = a.kit or (bundled if (bundled / "kit.json").is_file() else Path((STATE/"current-kit").read_text().strip()))
            gui(kit.resolve(),a.smoke)
    except (ValueError,OSError,sp.SubprocessError,KeyboardInterrupt) as e:
        print("Setup stopped.",e,file=sys.stderr);return 1
    finally:
        if a.hold:input("\nPress Enter to close.")
    return 0

if __name__=="__main__":
    sys.exit(main())
