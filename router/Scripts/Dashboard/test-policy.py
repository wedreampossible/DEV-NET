"""Run the phone-policy validator in the verified OpenWrt x86 userspace."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys

root = Path(sys.argv[1]).resolve()
script = Path(__file__).with_name("check-phone.uc").resolve()
rule = {"Caps": [], "Dsts":[{"Net":"100.110.245.99/32","Ports":{"First":445,"Last":445}}],
        "Srcs":["100.118.6.33/32"],"IPProto":[6],"SrcCaps":None}
cases = [("phone-only",True,[rule]),("other destination",True,[rule,dict(rule,Dsts=[{"Net":"100.119.0.4/32"}])]),
         ("no grant",False,[]),("any source",False,[dict(rule,Srcs=["0.0.0.0/0"])]),
         ("UDP",False,[dict(rule,IPProto=[17])]),("source capability",False,[dict(rule,SrcCaps=["example"])]),
         ("IPv6 capability covers router",False,[rule,dict(rule,Caps=[{"Dst":"fd7a:115c:a1e0::/48"}])]),
         ("IPv4 broad destination",False,[rule,dict(rule,Dsts=[{"Net":"100.64.0.0/10"}])]),
         ("broader port",False,[dict(rule,Dsts=[{"Net":"100.110.245.99/32","Ports":{"First":1,"Last":445}}])])]
web=deepcopy(rule)
web["Dsts"][0]["Ports"]={"First":8443,"Last":8443}
cases.extend([("phone SMB and dashboard",True,[rule,web]),("SMB still required",False,[web]),
              ("other phone dashboard",False,[rule,dict(web,Srcs=["100.64.1.10/32"])]),
              ("direct LuCI denied",False,[rule,dict(web,Dsts=[{"Net":"100.110.245.99/32","Ports":{"First":443,"Last":443}}])])])
pcip="100.100.2.11"
pcweb=dict(web,Srcs=[pcip+"/32"])
cases.extend([("verified PC dashboard",True,[rule,web,pcweb]),
              ("merged dashboard sources",True,[rule,dict(web,Srcs=rule["Srcs"]+[pcip])]),
              ("PC cannot use SMB",False,[rule,dict(rule,Srcs=[pcip])]),
              ("other PC dashboard",False,[rule,dict(web,Srcs=["100.100.2.12"])]),
              ("PC cannot use SSH",False,[rule,dict(pcweb,Dsts=[{"Net":"100.110.245.99/32","Ports":{"First":22,"Last":22}}])])])
with TemporaryDirectory() as tmp:
    work=Path(tmp)
    (work/"validator").write_bytes(script.read_bytes())
    (work/"pc").write_text(json.dumps({"id":"node-pc","ip":pcip}))
    (work/"status").write_text(json.dumps({"BackendState":"Running","Self":{"HostName":"wilko-smartwan"},
        "TailscaleIPs":["100.110.245.99","fd7a:115c:a1e0::ea38:f564"],"Peer":{"pc":{"ID":"node-pc","HostName":"wilko-pc","OS":"linux","TailscaleIPs":[pcip]}, "p":{"TailscaleIPs":["100.118.6.33"],"HostName":"OnePlus 15","OS":"android"}}}))
    (work/"prefs").write_text(json.dumps({"NetfilterMode":0,"RunSSH":False}))
    cases.extend([("enrolled SMB enabled",True,[rule,web,pcweb,dict(rule,Srcs=[pcip])]),
                  ("merged enrolled SMB",True,[dict(rule,Srcs=[pcip,"100.118.6.33"])]),
                  ("SMB still needs phone grant",False,[dict(rule,Srcs=[pcip])]),
                  ("unknown SMB source refused",False,[rule,dict(rule,Srcs=["100.100.2.14"])]),
                  ("enrolled PC port range refused",False,[rule,dict(pcweb,Dsts=[{"Net":"100.110.245.99/32","Ports":{"First":445,"Last":8443}}])])])
    cases.extend([("different laptop ID",False,[rule,pcweb]), ("laptop enrollment absent",False,[rule,pcweb])])
    studioip="100.107.0.2"
    studio={"id":"node-studio","ip":studioip,"login":"studio@example.org"}
    studio_rule=dict(rule,Srcs=[studioip+"/32"])
    cases.extend([("studio phone SMB",True,[rule,studio_rule]),
                  ("studio phone management",False,[rule,dict(web,Srcs=[studioip])]),
                  ("studio wrong account",False,[rule,studio_rule]),
                  ("studio wrong node",False,[rule,studio_rule]),
                  ("studio enrollment absent",False,[rule,studio_rule])])
    status=json.loads((work/"status").read_text())
    status["User"]={"205":{"LoginName":studio["login"]}}
    status["Peer"]["guest"]={"ID":studio["id"],"HostName":"device-of-shared-to-user","OS":"",
                             "TailscaleIPs":[studioip],"UserID":205,"ShareeNode":True}
    (work/"status").write_text(json.dumps(status))
    (work/"guest").write_text(json.dumps(studio))
    owner = {"id":"node-oneplus", "ip":"100.118.6.33", "login":"owner@example.org"}
    status["Self"]["UserID"] = 101
    status["Peer"]["p"].update(ID=owner["id"], UserID=101)
    status["User"]["101"] = {"LoginName":owner["login"]}
    (work/"status").write_text(json.dumps(status))
    ssh_rule = dict(rule, Dsts=[{"Net":"100.110.245.99/32", "Ports":{"First":2223,"Last":2223}}])
    cases.extend([
        ("OnePlus remote SSH enrolled", True, [rule,ssh_rule]),
        ("other SSH source", False, [rule,dict(ssh_rule,Srcs=[pcip])]),
        ("unbound phone ID for SSH", False, [rule,ssh_rule]),
        ("no OnePlus SSH enrollment", False, [rule,ssh_rule]),
    ])
    for label,accept,rules in cases:
        if label=="OnePlus remote SSH enrolled":
            (work/"owner-ssh").write_text(json.dumps(owner))
        if label=="unbound phone ID for SSH":
            (work/"owner-ssh").write_text(json.dumps(dict(owner,id="previous-phone")))
        if label=="no OnePlus SSH enrollment":
            (work/"owner-ssh").unlink()
        if label=="enrolled SMB enabled":
            (work/"pc").write_text(json.dumps({"id":"node-pc","ip":pcip,"smb":True}))
        if label=="different laptop ID":
            (work/"pc").write_text(json.dumps({"id":"old-machine","ip":pcip}))
        if label=="laptop enrollment absent":
            (work/"pc").unlink()
        if label=="studio wrong account":
            (work/"guest").write_text(json.dumps(dict(studio,login="other@example.org")))
        if label=="studio wrong node":
            (work/"guest").write_text(json.dumps(dict(studio,id="other")))
        if label=="studio enrollment absent":
            (work/"guest").unlink()
        (work/"map").write_text(json.dumps({"PacketFilter":rules}))
        result=subprocess.run(["unshare","-Urm","--","sh","-ec",
            'mount --make-rprivate /; mount --bind "$1" "$2/tmp"; exec chroot "$2" ucode /tmp/validator /tmp/status /tmp/prefs /tmp/map standard /tmp/pc /tmp/guest /tmp/absent-tablet /tmp/absent-media /tmp/owner-ssh',
            "lab",tmp,str(root)],capture_output=True,text=True)
        if result.returncode!=int(not accept): raise SystemExit(f"{label}: {result.returncode} {result.stderr}")
        print("PASS",label)
