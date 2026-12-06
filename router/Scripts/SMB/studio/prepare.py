#!/usr/bin/env python3
"""Prepare STUDIO's share and storage guard from the current wired configuration."""
from configparser import ConfigParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import runpy

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
SMB = runpy.run_path(str(PROJECT / "Scripts/smb-deploy-wired.py"))
REPORT = PROJECT / "Reports/STUDIO"
SHARE = (HERE / "share.conf").read_text()


def build_config(original):
    parser = ConfigParser(interpolation=None, strict=True)
    parser.read_string(original)
    if [s.casefold() for s in parser.sections()].count("wilko") != 1:
        raise ValueError("Cannot identify the WILKO share")
    # All existing non-STUDIO shares must have an explicit allowlist that
    # excludes buddy. Otherwise adding a valid SMB identity could grant access.
    for name in parser.sections():
        if name.casefold() in ("global", "studio"):
            continue
        users = parser[name].get("valid users", "").replace(",", " ").split()
        if users != ["wilko-smb"] or parser[name].get("guest ok", "").lower() != "no":
            raise ValueError(f"Inspect access to {name} before adding a user")
    if parser["WILKO"]["path"] != "/tmp/wilko-smb-export":
        raise ValueError("Unexpected WILKO export path")
    # Preserve other sections verbatim, including whitespace and comments.
    out, studio = [], False
    for line in original.splitlines(keepends=True):
        if line.strip().startswith("[") and line.strip().endswith("]"):
            studio = line.strip().casefold() == "[studio]"
        if not studio:
            out.append(line)
    previous = next((parser[n] for n in parser.sections() if n.casefold() == "studio"), None)
    if previous is not None and previous.get("path") not in ("/mnt/nas/STUDIO", "/tmp/wilko-studio-export"):
        raise ValueError("Existing STUDIO uses a different path; inspect before preparing")
    return "".join(out).rstrip("\n") + "\n\n" + SHARE


def build_guard(original):
    stock = (HERE.parent / "volume-guard.sh").read_text()
    guard = stock.replace('        pinned\n        ucode', '''        pinned
        if grep -qxF '[STUDIO]' /etc/ksmbd/ksmbd.conf; then /usr/libexec/wilko-studio-pin pin; fi
        ucode''')
    guard = guard.replace('        "$0" pin\n', '''        "$0" pin
        studio=0
        if grep -qxF '[STUDIO]' /etc/ksmbd/ksmbd.conf; then studio=1; fi
''').replace('if ! storage_ok || ! pinned; then', '''if ! storage_ok || ! pinned || { [ "$studio" = 1 ] && ! /usr/libexec/wilko-studio-pin check; }; then''')
    if original not in (stock, guard):
        raise ValueError("Live volume guard differs from the reviewed versions")
    return guard


def main():
    os.umask(0o077)
    with TemporaryDirectory() as tmp:
        ssh = SMB["pinned_ssh"](Path(tmp))
        def read(cmd):
            res = SMB["run_step"](ssh, 'set -eu\n[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]\n/usr/libexec/wilko-smb-guard storage\n' + cmd)
            res.check_returncode()
            return res.stdout.decode()
        config = read("cat /etc/ksmbd/ksmbd.conf")
        guard = read("cat /usr/libexec/wilko-smb-guard")
        # Each version is private and content-addressed so a later preparation
        # can never replace the checkpoint used for an earlier install.
        for name, data in (("ksmbd.conf", build_config(config)), ("volume-guard.sh", build_guard(guard))):
            p = REPORT / (sha256(data.encode()).hexdigest()[:16] + "-" + name)
            if p.exists():
                if p.read_text() != data:
                    raise ValueError("Previously prepared file differs")
            else:
                with p.open("x") as output:
                    output.write(data)
            print("Prepared", p)


if __name__ == "__main__":
    main()
