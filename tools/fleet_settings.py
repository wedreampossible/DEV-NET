"""Render device settings in a temporary build tree without editing the checkout."""
from pathlib import Path
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MOBILE = ROOT / "projects/devnet-mobile"
CONFIG = Path.home() / ".config/devman/fleet-local-overrides.json"
PROPERTIES = MOBILE / "local.properties"
ROUTER = "203.0.113.10"
HOST = "router.example.invalid"
PIN = "0" * 64


def read_private(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as fp:
        st = os.fstat(fp.fileno())
        if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600 or not stat.S_ISREG(st.st_mode):
            raise ValueError("Local settings require an owner-only regular file (0600)")
        return fp.read()


def settings():
    data = json.loads(read_private(CONFIG)) if CONFIG.exists() else {}
    values = dict(data.get("devnet_templates", {}))
    if PROPERTIES.exists():
        fields = {"router.ip": ROUTER, "router.host": HOST, "router.pin": PIN}
        for row in read_private(PROPERTIES).splitlines():
            key, sep, value = row.partition("=")
            if sep and key.strip() in fields:
                values[fields[key.strip()]] = value.strip()
    for token, value in values.items():
        if token == HOST:
            valid = re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", value)
        elif token == PIN:
            valid = re.fullmatch(r"[0-9a-f]{64}", value)
        elif token == "devnet-wired0":
            valid = re.fullmatch(r"[a-zA-Z0-9_-]{1,15}", value)
        elif token == "SHA256:EXAMPLE_UNCONFIGURED":
            valid = re.fullmatch(r"SHA256:[a-zA-Z0-9+/]{43}", value)
        elif re.fullmatch(r"[0-9a-f-]{32,36}", token):
            valid = len(token) == len(value) and re.fullmatch(r"[0-9a-f-]+", value)
        elif re.fullmatch(r"[0-9.]+(/24)?", token):
            valid = ipaddress.IPv4Network(value) if token.endswith("/24") else ipaddress.IPv4Address(value)
        else:
            valid = False
        if not valid:
            raise ValueError("Invalid private fleet mapping")
    return values


def render(text, values):
    for token, value in values.items():
        if token.endswith(".1") and token.count(".") == 3:
            text = text.replace(re.escape(token), re.escape(value))
            if token == "192.0.2.1":
                text = text.replace(re.escape(token[:-1]) + "[0-9]+", re.escape(value[:-1]) + "[0-9]+")
        text = re.sub(r"(?<![a-zA-Z0-9.])" + re.escape(token) + r"(?![a-zA-Z0-9.])",
                      lambda _: value, text)
    return text


def mobile(work):
    values = settings()
    work.mkdir(mode=0o700)
    for path in (MOBILE / "src/com/wilko/devnet/mobile").glob("*.java"):
        data = path.read_text()
        if path.name in {"SharedMediaActivity.java", "SharedRouter.java"}:
            data = render(data, {k: v for k, v in values.items() if k in (ROUTER, HOST, PIN)})
        (work / path.name).write_text(data)


def router(argv):
    values = settings()
    if not values:
        raise ValueError("Private router settings are required")
    with tempfile.TemporaryDirectory(prefix="devnet-") as tmp:
        names = subprocess.check_output(["git", "ls-files", "-z", "--", "router", "tools"], cwd=ROOT)
        dest = Path(tmp)
        for name in names.decode().split("\0"):
            if not name:
                continue
            src, out = ROOT / name, dest / name
            if src.is_symlink() or not src.is_file():
                raise ValueError("Expected regular source files")
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            data = src.read_bytes()
            if b"\0" not in data and not src.name.startswith("test") and "tests" not in src.parts:
                data = render(data.decode(), values).encode()
            out.write_bytes(data)
            out.chmod(0o700 if src.stat().st_mode & 0o100 else 0o600)
        return subprocess.run(argv, cwd=dest, check=False).returncode


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) == 3 and sys.argv[1] == "--mobile":
        mobile(Path(sys.argv[2]))
    elif len(sys.argv) > 2 and sys.argv[1] == "--router":
        raise SystemExit(router(sys.argv[2:]))
    else:
        raise SystemExit("Expected --mobile WORK_DIR or --router COMMAND [ARGUMENTS...]")
