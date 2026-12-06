#!/usr/bin/env python3
"""Exercise installed dashboard methods via a short-lived dashboard-only HTTPS RPC session."""
from http.client import HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import re
import runpy
import socket
import ssl
import time

scripts=Path(__file__).resolve().parents[1]
smb=runpy.run_path(str(scripts/'smb-deploy-wired.py'))
router='192.168.1.1'
obj='wilko.dashboard'
methods=['status','sharing_off','sharing_on','cellular_off','cellular_on']
anonymous='0'*32

def verify():
    with TemporaryDirectory() as tmp:
        ssh=smb['pinned_ssh'](Path(tmp))
        src=smb['TRANSPORT']['wired_source']()
        def remote(body):
            result=smb['run_step'](ssh,body)
            if result.returncode:raise RuntimeError('Wired management check failed')
            return result.stdout.decode()
        def ucall(method,args):
            # Inputs here are locally generated session IDs, scopes and method names.
            return json.loads(remote("ubus call session "+method+" '"+json.dumps(args)+"'") or "{}")
        # Public TLS certificate obtained via the existing pinned SSH trust path.
        cert_reply=smb['run_step'](ssh,'cat /etc/uhttpd.crt'); cert_reply.check_returncode()
        cert=cert_reply.stdout
        if b"BEGIN CERTIFICATE" in cert: cert=ssl.PEM_cert_to_DER_cert(cert.decode())
        fingerprint=hashlib.sha256(cert).digest()
        def http(method,path,payload=None):
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_NONE
            conn=HTTPSConnection(router,443,context=ctx,timeout=15,source_address=(src,0))
            try:
                conn.connect()
                if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).digest()!=fingerprint:raise ValueError('HTTPS certificate differs from SSH-pinned router')
                conn.request(method,path,body=json.dumps(payload) if payload else None,
                             headers={'Content-Type':'application/json'} if payload else {})
                r=conn.getresponse()
                return r.status,r.read()
            finally: conn.close()
        def rpc(sid,method):
            code,response=http('POST','/ubus/',{'jsonrpc':'2.0','id':1,'method':'call','params':[sid,obj,method,{}]})
            assert code==200
            return json.loads(response)
        def listens():
            try:
                with socket.create_connection((router,445),timeout=2,source_address=(src,0)):return True
            except OSError:return False
        def wan_state():
            return remote("cat /proc/sys/kernel/random/boot_id; sha256sum /etc/config/network /etc/config/firewall /usr/libexec/wilko-smartwan/confirmed; /etc/init.d/wilko-balance enabled && /etc/init.d/wilko-balance running && echo 'SmartWAN active and enabled'")
        baseline=wan_state()
        st,body=http('GET','/smartwan/')
        assert st==200 and b'/cgi-bin/luci/admin/services/smartwan' in body
        st,body=http('GET','/cgi-bin/luci/admin/services/smartwan')
        assert st==403 and b'luci_password' in body
        for method in methods:
            result=rpc(anonymous,method)
            assert result.get('error',{}).get('code')==-32002 or result.get('result',[None])[0]==6,method
        print('PASS trusted HTTPS shortcut, LuCI sign-in and all five guest denials',flush=True)
        sid=ucall('create',{'timeout':120})['ubus_rpc_session']
        assert re.fullmatch(r'[0-9a-f]{32}',sid)
        def invoke(action):
            r=rpc(sid,action)
            if r.get('result',[None])[0]!=0:raise RuntimeError(f'{action} request rejected')
            body=r['result'][1]
            if action!='status' and body.get('ok')!=True: raise RuntimeError(f'{action}: '+str(body.get('reason')))
            return body
        touched_share=touched_cell=False
        try:
            ucall('grant',{'ubus_rpc_session':sid,'scope':'ubus','objects':[[obj,m] for m in methods]})
            initial=invoke('status')
            assert initial['sharing'] and initial['cellular']=='on' and initial['nasKiB']>0
            assert listens()
            # Avoid interrupting an active phone or LAN SMB file session.
            active=remote("""awk '$3=="tcp" && $6=="ESTABLISHED" && $0~/ dport=445 / {n++}END{print n+0}' /proc/net/nf_conntrack""").strip()
            if active!='0':raise RuntimeError('An SMB session is active. Wait before exercising the file-sharing switch.')
            touched_cell=True
            invoke('cellular_off')
            state=invoke('status')
            assert state['cellular']=='off' and state['sharing'] and listens()
            remote("""set -eu
test -f /etc/nftables.d/39-wilko-dashboard-pause.nft
nft -n list chain inet fw4 wilko_cell_pause | grep -F 'iifname "tailscale0" tcp dport 445' | grep -q drop
[ "$(tailscale debug prefs | jsonfilter -e '@.ShieldsUp')" = true ]
fw4 check >/dev/null 2>&1
""")
            smb['guest_denied']()
            print('PASS cellular OFF: persistent TCP 445 block, shields up, local share answers and rejects guest',flush=True)
            touched_share=True
            invoke('sharing_off')
            assert not invoke('status')['sharing'] and not listens()
            remote('if /etc/init.d/ksmbd enabled; then exit 1; fi')
            print('PASS file sharing OFF: LAN listener closed and startup disabled',flush=True)
            invoke('cellular_on')
            state=invoke('status')
            assert state['cellular']=='on' and not state['sharing'] and not listens()
            remote("""set -eu
[ ! -e /etc/nftables.d/39-wilko-dashboard-pause.nft ]
if nft list chain inet fw4 wilko_cell_pause >/dev/null 2>&1; then exit 1; fi
[ "$(tailscale debug prefs | jsonfilter -e '@.ShieldsUp')" = false ]
""")
            print('PASS cellular ON with SMB off: phone-only policy checked and share remains stopped',flush=True)
            touched_cell=False
            invoke('sharing_on')
            assert invoke('status')['sharing'] and listens()
            remote('set -eu; /etc/init.d/ksmbd enabled; /usr/libexec/wilko-smb-guard pin')
            smb['guest_denied']()
            touched_share=False
            state=invoke('status')
            assert state['cellular']=='on' and state['sharing'] and wan_state()==baseline
            print('PASS sharing ON: guarded p3 listener, startup enabled, guest denied',flush=True)
            print('PASS both switches restored, boot/network/firewall/confirmed balancing policy matched',flush=True)
            print(json.dumps(state),flush=True)
        finally:
            try:
                if touched_share: invoke('sharing_on')
            finally:
                try:
                    if touched_cell: invoke('cellular_on')
                finally:
                    ucall('destroy',{'ubus_rpc_session':sid})
        assert rpc(sid,'status').get('result',[None])[0]!=0
        print('PASS temporary dashboard-only RPC session revoked',flush=True)

if __name__=='__main__': verify()
