#!/usr/bin/env python3
"""Read the retained WILKO sample once from wired wilko-pc and verify its hash."""
import ctypes
from datetime import datetime, timezone
import getpass
from hashlib import sha256
import os
from pathlib import Path
import re
import resource
import runpy
import sys
import tempfile
import warnings


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Use a private terminal on wired wilko-pc")
    media = runpy.run_path(str(Path(__file__).with_name("smb-media.py")))
    smb = media["SMB"]
    evidence = media["REPORT"].read_text()
    name, count, expected = re.findall(
        r"^## Temporary sample on verified p3[^\n]*\n\n`(WILKO-media-[0-9a-f]{20}\.mp4)`, "
        r"([0-9,]+) bytes,[^\n]*SHA-256 `([0-9a-f]{64})`", evidence, re.M
    )[-1]
    size = int(count.replace(",", ""))
    with tempfile.TemporaryDirectory() as tmp:
        ssh = smb["pinned_ssh"](Path(tmp))
        state = smb["run_step"](ssh, smb["GUARDS"] + "\n" + media["STATE"])
        state.check_returncode()
        smb["TRANSPORT"]["wired_source"]()
        warnings.simplefilter("error", getpass.GetPassWarning)
        secret = getpass.getpass("Existing wilko-smb password (hidden): ")
        client = smb["Client"](smb["USER"], secret.encode())
        del secret
        digest, total = sha256(), 0
        buf = ctypes.create_string_buffer(1024 * 1024)
        with client.open((smb["SHARE"] + name).encode(), os.O_RDONLY) as fd:
            while n := client.checked(client.lib.smbc_read(fd, buf, len(buf))):
                total += n
                if total > size:
                    raise ValueError("Sample size changed")
                digest.update(memoryview(buf).cast("B")[:n])
        if total != size or digest.hexdigest() != expected:
            raise ValueError("Sample size or SHA-256 differs from the retained original")
        final = smb["run_step"](ssh, smb["GUARDS"] + "\n" + media["STATE"])
        final.check_returncode()
        if final.stdout != state.stdout:
            raise ValueError("Storage or boot changed during the read")
        print(datetime.now(timezone.utc).isoformat(), "PASS wired wilko-smb read", name,
              total, "bytes", "SHA-256", expected, flush=True)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        sys.exit(f"Authenticated read stopped: {error}")
