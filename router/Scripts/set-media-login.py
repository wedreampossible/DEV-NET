#!/usr/bin/env python3
"""Set a shared media password on the verified router from its owner's wired laptop."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("guest", "studio"))
    parser.add_argument("--mode", choices=("read", "add", "write"), help="Studio folder permissions")
    parser.add_argument("--generate", action="store_true", help="Save a generated password in a new private local file")
    args = parser.parse_args()
    if args.role == "guest" and args.mode:
        parser.error("Guest access is always watch-only")
    if args.role == "studio" and not args.mode:
        parser.error("Choose the Studio permission with --mode read, add or write")
    os.umask(0o077)
    if args.generate:
        password = secrets.token_urlsafe(18)
        state = Path.home() / ".local/state/wilko-smartwan"
        state.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", prefix=f"devnet-{args.role}-", suffix=".pass",
                                         dir=state, delete=False) as f:
            f.write(password + "\n")
            saved = f.name
    else:
        password = getpass.getpass("New shared media password: ")
        if len(password) < 14 or len(password.encode()) > 256 or password != getpass.getpass("Enter it again: "):
            parser.error("Use matching passwords of at least 14 characters and at most 256 UTF-8 bytes")
    salt = secrets.token_bytes(16)
    verifier = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)
    try:
        with tempfile.TemporaryDirectory() as folder:
            ssh = runpy.run_path(str(HERE / "smb-deploy-wired.py"))["pinned_ssh"](Path(folder))
            cmd = ('set -eu; test "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800; '
                   '/usr/libexec/wilko-smb-guard storage; '
                   '/usr/libexec/devnet-media configure-login ' + args.role)
            subprocess.run(ssh + [cmd], input=json.dumps(
                dict(Salt=salt.hex(), Hash=verifier.hex(), Mode=args.mode or "watch")).encode(), check=True)
    finally:
        if args.generate:
            print("Generated password file:", saved)
    print("Media login configured.")


if __name__ == "__main__":
    main()
