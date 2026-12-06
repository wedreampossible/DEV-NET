#!/usr/bin/env python3
"""Preview locally by default. Live controls use the project's pinned wired SSH transport."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

SCRIPTS = Path(__file__).resolve().parent
SRC = SCRIPTS / "SmartWAN"
FILES = ("control.sh", "manager.sh", "balance-lib.sh", "balance-engine.sh",
         "lease.awk", "lease-event.sh", "wilko-balance.init")
BASE = "/usr/libexec/wilko-smartwan"
INSTALL = r"""
umask 077
base=/usr/libexec/wilko-smartwan
init=/etc/init.d/wilko-balance
exec 6>/var/run/wilko-balance-install.lock
flock -x 6
work=$(mktemp -d /usr/libexec/.wilko-smartwan.XXXXXX)
trap 'rm -rf "$work"' EXIT
cat > "$work/service.tar"
printf '%s  %s\n' 'BUNDLE_DIGEST' "$work/service.tar" | sha256sum -cs -
mkdir "$work/image"
(cd "$work/image" && tar xf ../service.tar && sha256sum -cs SHA256SUMS)
chmod 700 "$work/image/"*.sh "$work/image/wilko-balance.init"
if [ -e "$base" ] || [ -L "$base" ]; then
    [ ! -L "$base" ] && [ -d "$base" ] || die 'Unexpected service path'
    cmp -s "$work/image/SHA256SUMS" "$base/SHA256SUMS" &&
        (cd "$base" && sha256sum -cs SHA256SUMS) || die 'Existing service build differs'
fi
if [ -e "$init" ] || [ -L "$init" ]; then
    [ ! -L "$init" ] && cmp -s "$init" "$work/image/wilko-balance.init" || die 'Existing init script differs'
fi
[ -d "$base" ] || mv "$work/image" "$base"
if [ ! -e "$init" ]; then
    cp -p "$base/wilko-balance.init" "$work/init" && mv "$work/init" "$init"
fi
flock -u 6
"""
IDENTITY = r"""
set -eu
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="preview",
                        choices=("preview", "trial", "confirm", "rollback", "status"))
    action = parser.parse_args().action
    if action == "preview":
        print("Local preview. USB gateway shown is the earlier OnePlus offer.", flush=True)
        subprocess.run(["sh", "-c", '. "$1"; emit_plan 192.168.0.1 10.238.78.192',
                        "preview", SRC / "balance-lib.sh"], check=True, env={"PATH":"/usr/bin:/bin","HOME_PERCENT":"50"})
        print("Add usb0 to the WAN zone, lease metric 200. Unplug removes the dynamic interface,"
              " classifier, policy rules and owned routes. Trial timeout is 600 seconds.")
        return 0
    transport = runpy.run_path(str(SCRIPTS / "smb-deploy-wired.py"))
    payload = b""
    if action == "trial":
        payload = transport["PLAN"]["SUPPORT"]["bundle"]({name: SRC/name for name in FILES})
        script = (transport["GUARDS"] + runpy.run_path(str(SCRIPTS/"smb-media.py"))["STATE"] +
                  INSTALL.replace("BUNDLE_DIGEST", sha256(payload).hexdigest()) +
                  f'{BASE}/control.sh trial 6>&-\n')
    elif action == "status":
        script = IDENTITY + """
ip -4 route show default
ip -4 rule show
for t in 20150 20160 20161; do ip -4 route show table "$t" 2>/dev/null || :; done
[ ! -f /var/run/wilko-balance/current ] || head -1 /var/run/wilko-balance/current
for state in pending confirmed; do
    [ ! -e /usr/libexec/wilko-smartwan/$state ] || echo "$state"
done
"""
    else:
        script = IDENTITY + f'{BASE}/control.sh {action}\n'
    with tempfile.TemporaryDirectory(prefix="wilko-balance-") as temp:
        ssh = transport["pinned_ssh"](Path(temp))
        result = transport["run_step"](ssh, script, payload)
        sys.stdout.buffer.write(result.stdout)
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
