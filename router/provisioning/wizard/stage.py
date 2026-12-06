"""Stage the spare-only overlay for the official OpenWrt ImageBuilder."""
from pathlib import Path
import shutil
import subprocess
import os
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FILES = {
    "unit.sh": "usr/sbin/devnet-unit",
    "watch.sh": "usr/libexec/devnet-share-watch",
    "shares.init": "etc/init.d/devnet-shares",
    "workers.init": "etc/init.d/devnet-workers",
    "platform.sh": "usr/share/devnet/wizard/platform.sh",
    "ksmbd.conf": "usr/share/devnet/wizard/ksmbd.conf",
    "filter.nft": "etc/nftables.d/48-devnet-spare.nft",
}

def stage(dest, arch="arm64"):
    dest = Path(dest)
    for src, name in FILES.items():
        d = dest / name
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / src, d)
        d.chmod(0o755 if src.endswith((".init", ".sh")) else 0o644)
    env = dict(os.environ, GO111MODULE="off", GOWORK="off", CGO_ENABLED="0", GOOS="linux", GOARCH=arch)
    subprocess.run(["go","build","-trimpath","-ldflags=-s -w -buildid=","-o",dest/"usr/libexec/devnet-media","."],
                   env=env, cwd=ROOT/"router/Scripts/Dashboard/media",check=True)
    # The browser application is now installed as a runnable, per-unit service.
    old = dest / "usr/share/devnet/staged"
    if old.exists():
        shutil.rmtree(old)

if __name__=="__main__":
    stage(Path(sys.argv[1]).resolve())
