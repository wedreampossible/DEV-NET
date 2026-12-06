"""Compare the OnePlus dashboard files with the live router, or publish from a checked baseline."""
import argparse
import hashlib
import io
from pathlib import Path
import runpy
import shlex
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "router/Scripts"
TARGETS = runpy.run_path(str(SCRIPTS / "deploy-smartwan-dashboard.py"))["FILES"]
NAMES = ("index.html", "panel.html", "panel.css", "smartwan.js")
SSH = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "devnet-router"]
GUARD = """set -eu
test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800
set -- $SSH_CONNECTION
test "$1" = 100.118.6.33 && test "$3" = 100.110.245.99 && test "$4" = 2223 || exit 1
awk '$3=="179:2" && $5=="/overlay" && $6 ~ /(^|,)rw(,|$)/ {seen++} END{exit !(seen==1)}' /proc/self/mountinfo
"""
APPLY = """
umask 077
exec 7>/var/lock/wilko-dashboard-install.lock
flock -x 7
mkdir before
: > changed
while read -r name path base next; do
    test -f "$path" && test ! -L "$path" || exit 1
    echo "$next  $name" | sha256sum -c - >/dev/null
    live=$(sha256sum "$path" | cut -d' ' -f1)
    if test "$live" = "$next"; then continue; fi
    if test "$live" != "$base"; then echo "Live file differs from the chosen baseline: $name" >&2; exit 1; fi
    cp -p "$path" "before/$name"
    echo "$name $path" >> changed
done < manifest
replace_file() {
    scratch=$(mktemp "${2}.devnet.XXXXXX")
    cp -p "$1" "$scratch" && mv -f "$scratch" "$2" || { rm -f "$scratch"; return 1; }
}
: > applying
rollback() {
    trap - EXIT HUP INT TERM
    while read -r name path; do replace_file "before/$name" "$path"; done < applying
}
trap 'rollback' EXIT
trap 'exit 1' HUP INT TERM
while read -r name path; do
    chmod 0644 "$name"
    echo "$name $path" >> applying
    replace_file "$name" "$path"
done < changed
while read -r name path base next; do echo "$next  $path" | sha256sum -c - >/dev/null; done < manifest
trap - EXIT HUP INT TERM
echo "Live dashboard files verified"
"""


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply-from", metavar="COMMIT", help="publish the committed page files if the live copies match this earlier revision or the desired revision")
    args = parser.parse_args()
    sources = {name: SCRIPTS / "Dashboard" / name for name in NAMES}
    paths = [TARGETS[name] for name in NAMES]
    listing = subprocess.check_output(SSH + [GUARD + "\nsha256sum " + shlex.join(paths)], text=True)
    live = {path: digest for digest, path in (line.split(maxsplit=1) for line in listing.splitlines())}
    data = {name: src.read_bytes() for name, src in sources.items()}
    digests = {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()}
    for name in NAMES:
        print(f"{'Matches' if live[TARGETS[name]] == digests[name] else 'Changed'}  {name}", flush=True)
    if not args.apply_from:
        return
    rev = git("rev-parse", "--verify", "--end-of-options", args.apply_from + "^{commit}").decode().strip()
    manifest = []
    for name, src in sources.items():
        path = src.relative_to(ROOT).as_posix()
        if git("show", "HEAD:" + path) != data[name]:
            parser.error(f"Commit your changes to {name} before publishing.")
        baseline = hashlib.sha256(git("show", rev + ":" + path)).hexdigest()
        manifest.append(f"{name} {TARGETS[name]} {baseline} {digests[name]}\n")
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as tar:
        contents = {**data, "manifest": "".join(manifest).encode(), "apply.sh": ("set -eu\n" + APPLY).encode()}
        for name, raw in contents.items():
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(raw))
    stage = """
umask 077
dir=$(mktemp -d /tmp/devnet-pages.XXXXXX)
trap 'rm -rf "$dir"' EXIT
cd "$dir"
tar xf -
sh apply.sh
"""
    subprocess.run(SSH + [GUARD + stage], input=payload.getvalue(), check=True)


if __name__ == "__main__":
    run()
