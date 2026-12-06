#!/usr/bin/env python3
"""Inspect existing network and VPN state over pinned wired SSH; write evidence on wilko-pc."""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SMB = runpy.run_path(str(ROOT / "Scripts/smb-deploy-wired.py"))
BODY = r"""
check_card
/usr/libexec/wilko-smb-guard storage
echo "BOOT $boot"
echo "SWAP /dev/zram0 only 256 MiB"
echo "IPv4 route to Internet (routing lookup only)"
ip -4 route get 1.1.1.1
echo "IPv4 default"; ip -4 route show default
upstream=$(ip -4 route get 1.1.1.1 | awk 'NR==1{for(i=1;i<NF;i++) if($i=="dev"){print $(i+1);exit}}')
[ -n "$upstream" ] && [ -d "/sys/class/net/$upstream" ]
echo "UPLINK $upstream"; ip -4 addr show dev "$upstream"
echo "LAN IPv4"; ip -4 addr show dev br-lan
echo "IPv6 default (empty means no entry in main)"; ip -6 route show default
echo "Upstream globally scoped IPv6 (may include ULA)"; ip -6 addr show dev "$upstream" scope global
if nft -n list chain inet fw4 srcnat_wan >/dev/null 2>&1; then
    nft -n list chain inet fw4 srcnat_wan | awk '/masquerade/{print "LOCAL_WAN_MASQUERADE_RULE",$0;n++}END{print "MASQUERADE_COUNT",n+0}'
else echo "Local srcnat_wan chain unavailable"; fi
nft -n list chain inet fw4 wilko_smb_input
echo "Installed VPN components and prerequisites"
db list --installed | awk '$1~/^(tailscale|tailscaled|wireguard-tools|kmod-wireguard|luci-proto-wireguard|kmod-tun|ca-bundle|libc|openvpn-openssl|zerotier|kernel)-[0-9]/ {print $1}'
if command -v wg >/dev/null; then printf 'WG interfaces: '; wg show interfaces; fi
if [ -c /dev/net/tun ]; then echo 'TUN device present'; else echo 'TUN device absent'; fi
if [ -d /sys/class/net/tailscale0 ]; then echo 'tailscale0 present'; else echo 'tailscale0 absent'; fi
df -Pk /overlay
"""

def main():
    os.umask(0o077)
    media = (ROOT / "Reports/SMB-MEDIA.md").read_text()
    names = re.findall(r"^## Temporary sample on verified p3[^\n]*\n\n`(WILKO-media-[0-9a-f]{20}\.mp4)`", media, re.M)
    if not names:
        sys.exit("Could not identify the measured sample")
    sample = names[-1]
    sample_check = f"""
p=/mnt/nas/shared/{sample}
[ "$(readlink -f /mnt/nas/shared)" = /mnt/nas/shared ] && [ -d /mnt/nas/shared ] && [ -x /mnt/nas/shared ]
if [ -e "$p" ] || [ -L "$p" ]; then echo 'SAMPLE present {sample}'; else echo 'SAMPLE absent {sample}'; fi
"""
    with tempfile.TemporaryDirectory() as tmp:
        ssh = SMB["pinned_ssh"](Path(tmp))
        result = SMB["run_step"](ssh, SMB["GUARDS"] + "\n" + BODY + sample_check)
    out = result.stdout.decode(errors="replace")
    folder = ROOT / "Reports/REMOTE-ACCESS"
    folder.mkdir(exist_ok=True)
    now = datetime.now(timezone.utc)
    log = folder / ("wired-" + now.strftime("%Y%m%dT%H%M%S%fZ") + ".log")
    with log.open("x") as f:
        f.write(now.isoformat() + "\n" + out + f"\nSSH exit {result.returncode}\n")
    print(out, end="")
    print("Local evidence", log)
    result.check_returncode()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Read-only inspection stopped. {error.cmd[0]} exited {error.returncode}")
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"Read-only inspection stopped. {error}")
