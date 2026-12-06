#!/usr/bin/env python3
"""Enroll the owner's Galaxy Tab. Optionally install its own ED25519 public key."""
import argparse
import base64
import io
import json
import runpy
import subprocess
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
transport = runpy.run_path(str(HERE / "smb-deploy-wired.py"))

KEY_INSTALL = """
set -eu
umask 077
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
work=$(mktemp -d /tmp/devnet-tablet-key.XXXXXX)
trap 'rm -rf "$work"' EXIT
cd "$work"; tar xf -
cmp tablet.json /etc/wilko-smb/dashboard-tablet.json
exec 9>/var/lock/wilko-dashboard-install.lock; flock -x 9
keydir=/etc/devnet-tablet-ssh
service=/etc/init.d/devnet-tablet-ssh
[ ! -L "$service" ] && [ ! -L "$keydir" ] && [ ! -L "$keydir/authorized_keys" ]
if [ -e "$service" ]; then
    cmp service "$service"
    if [ -f "$keydir/publisher.pub" ]; then
        cat "$keydir/publisher.pub" >>authorized_keys
    fi
    cmp authorized_keys "$keydir/authorized_keys"
else
    [ ! -e "$keydir" ]
    # A new install owns these paths. Remove only this install on a failed check.
    undo() {
        if [ -x "$service" ]; then "$service" stop || :; "$service" disable || :; fi
        rm -f "$service" "$keydir/authorized_keys"; rmdir "$keydir" || :
        rm -rf "$work"
    }
    mkdir -m 0700 "$keydir"; trap undo EXIT
    cp authorized_keys "$keydir/authorized_keys"; chmod 0600 "$keydir/authorized_keys"
    cp service "$service"; chmod 0755 "$service"
fi
"$service" enable
"$service" running || "$service" start
for i in 1 2 3 4 5; do
    if awk '$4=="0A" && $2=="63F56E64:08AE"{ok=1}END{exit !ok}' /proc/net/tcp; then
        "$service" enabled
        trap 'rm -rf "$work"' EXIT
        echo 'PASS dedicated key-only tablet SSH listener on 100.110.245.99:2222'
        exit 0
    fi
    sleep 1
done
exit 1
"""

def bundle(files):
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w") as tar:
        for name,data in files.items():
            info=tarfile.TarInfo(name)
            info.size=len(data)
            info.mode=0o600
            tar.addfile(info,io.BytesIO(data))
    return buf.getvalue()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-key",type=Path)
    parser.add_argument("--enrollment", type=Path, required=True,
                        help="Private JSON with the enrolled tablet's id, ip and login")
    args=parser.parse_args()
    tablet=json.loads(args.enrollment.read_text())
    if not isinstance(tablet, dict) or set(tablet) != {"id","ip","login"} or not all(
        isinstance(value,str) and value.strip() for value in tablet.values()
    ):
        parser.error("Expected nonempty id, ip and login strings")
    enrollment=json.dumps(tablet).encode()
    key=None
    if args.public_key:
        parts=args.public_key.read_text().strip().split()
        if len(parts)<2 or parts[0]!="ssh-ed25519":
            parser.error("Expected one OpenSSH Ed25519 public key")
        raw=base64.b64decode(parts[1],validate=True)
        if len(raw)!=51 or raw[:19]!=bytes.fromhex('0000000b')+b'ssh-ed25519'+bytes.fromhex('00000020'):
            parser.error("Invalid Ed25519 key data")
        subprocess.run(["ssh-keygen","-lf",str(args.public_key)],check=True)
        key=(" ".join(parts[:2])+" DEV-NET Samsung tablet\n").encode()
    with tempfile.TemporaryDirectory() as d:
        ssh=transport["pinned_ssh"](Path(d))
        def run(cmd,files):
            result=transport["run_step"](ssh,cmd,bundle(files))
            print(result.stdout.decode(),end="")
            result.check_returncode()
        run((HERE/"Dashboard/enable-tablet.sh").read_text(),{"validator":(HERE/"Dashboard/check-phone.uc").read_bytes(),"tablet.json":enrollment})
        if key:
            run(KEY_INSTALL,{"tablet.json":enrollment,"authorized_keys":key,"service":(HERE/"Dashboard/tablet-ssh.init").read_bytes()})

if __name__=="__main__":
    main()
