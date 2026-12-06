#!/usr/bin/env python3
"""Install the reviewed STUDIO share over pinned Ethernet. Phone policy is a separate change."""
import argparse
import base64
import getpass
from hashlib import sha256
from pathlib import Path
import os
import runpy
import secrets
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PREP = runpy.run_path(str(HERE / "prepare.py"))
SMB = PREP["SMB"]


def password(generate):
    if not generate:
        if not sys.stdin.isatty():
            raise ValueError("Enter the SMB credential in a private terminal")
        value = getpass.getpass("studio-buddy SMB password: ")
        if not value or value != getpass.getpass("Confirm studio-buddy password: "):
            raise ValueError("Password confirmation did not match")
        return value
    folder = Path.home() / ".local/state/wilko-smartwan"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    loc = folder / "studio-buddy.pass"
    if not loc.exists():
        with loc.open("x") as output:
            output.write(secrets.token_urlsafe(24) + "\n")
    st = loc.lstat()
    if not loc.is_file() or loc.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Credential file must be private and owned by this account")
    print(f"Private credential on wilko-pc: {loc}", flush=True)
    return loc.read_text().rstrip("\n")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true", help="use the private studio-buddy.pass on wilko-pc")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        ssh = SMB["pinned_ssh"](tmp)
        acl_helper = tmp / "default-acl"
        subprocess.run(
            [os.environ.get("GO", "go"), "build", "-trimpath", "-ldflags=-s -w -buildid=",
             "-o", str(acl_helper), str(HERE / "default_acl.go")],
            env={**os.environ, "GOOS": "linux", "GOARCH": "arm64", "CGO_ENABLED": "0",
                 "GOTOOLCHAIN": "local"},
            check=True,
        )
        def read(name):
            p = SMB["run_step"](ssh, 'set -eu\n[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]\n/usr/libexec/wilko-smb-guard storage\ncat ' + name)
            p.check_returncode()
            return p.stdout.decode()
        conf, guard = read("/etc/ksmbd/ksmbd.conf"), read("/usr/libexec/wilko-smb-guard")
        files = {"pin": HERE / "pin.sh", "default-acl": acl_helper}
        assets = {"base-config":conf, "base-guard":guard, "new-config":PREP["build_config"](conf),
                  "new-guard":PREP["build_guard"](guard)}
        pw = password(args.generate)
        if not pw or "\0" in pw or len(pw.encode()) >= 128:
            raise ValueError("Invalid SMB password length or encoding")
        digest = subprocess.check_output(["openssl","dgst","-provider","legacy","-md4","-binary"],
                                         input=pw.encode("utf-16le"))
        if len(digest) != 16:
            raise ValueError("NT password encoding failed")
        assets["buddy-record"] = "studio-buddy:" + base64.b64encode(digest).decode() + "\n"
        for key, data in assets.items():
            files[key] = tmp / key
            files[key].write_text(data)
        bundle = SMB["PLAN"]["SUPPORT"]["bundle"](files)
        body = (HERE / "install-share.sh").read_text().replace("BUNDLE_SHA",sha256(bundle).hexdigest())
        result = SMB["run_step"](ssh, SMB["GUARDS"] + "\n" + body, bundle)
        sys.stdout.buffer.write(result.stdout)
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
