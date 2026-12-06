#!/usr/bin/env python3
"""Deploy the owner-approved WILKO share from a private wired wilko-pc terminal."""
import argparse
import base64
import contextlib
import ctypes
import ctypes.util
from datetime import datetime, timezone
import errno
import fcntl
import getpass
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import resource
import runpy
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import warnings
import shutil

SCRIPTS = Path(__file__).resolve().parent
PLAN = runpy.run_path(str(SCRIPTS / "smb-package-preflight.py"))
TRANSPORT = PLAN["TRANSPORT"]
SMB = SCRIPTS / "SMB"
REPORTS = PLAN["REPORT"]
CACHE = REPORTS / "wired-veob9k2a"
SUMS_HASH = "e1d571dd987e1997c799a4bea6a28613f049492bbc91098c777f67e27191274f"
USER = "wilko-smb"
SHARE = "smb://192.168.1.1/WILKO/"
GUARDS = (SCRIPTS / "extroot-common.sh").read_text() + "\n" + PLAN["SUPPORT"]["STATE"]
CLOSED = """chain wilko_smb_input {
    type filter hook input priority -10; policy accept;
    tcp dport 139 drop
    tcp dport 445 drop
}
"""
# The read-only path uses the same source/identity checks as deployment.
CHECK = r"""
check_card
require_mount /rwm ubifs /dev/ubi0_2
db info -e 'kernel=6.12.112~b5fefb5a894e3008353ac9f988245f52-r1' >/dev/null
for tool in fw4 nft e2fsck modprobe sha256sum ucode block hexdump; do command -v "$tool" >/dev/null || die "Missing $tool"; done
nft list table inet fw4 >/dev/null
echo "BOOT $boot"
sha256sum /rwm/upper/etc/config/fstab
uci -q show fstab.wilko_extroot | sha256sum | awk '{print "EXTROOT_POLICY",$1}'
uci -q show fstab.wilko_rwm | sha256sum | awk '{print "RWM_POLICY",$1}'
awk '$3=="179:3" || $5=="/mnt/nas"{print "P3", $3,$5,$6; n++} END{print "P3 mounts", n+0}' /proc/self/mountinfo
df -Pk /overlay
cat /proc/swaps
"""
QUIESCE = r"""
if [ -f /etc/wilko-smb/plan ]; then
    rm -f /etc/wilko-smb/ready /etc/wilko-smb/online
    if [ -x /etc/init.d/ksmbd ]; then /etc/init.d/ksmbd disable; /etc/init.d/ksmbd stop; fi
fi
"""


def assemble(tmp):
    hashes = (CACHE / "SHA256SUMS").read_bytes()
    if sha256(hashes).hexdigest() != SUMS_HASH:
        raise ValueError("Frozen bundle manifest differs from the verified run")
    rows = PLAN["manifest"]()
    files = {}
    for line in hashes.decode().splitlines():
        digest, name = line.split("  ")
        path = CACHE / name
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Bundle digest mismatch for " + name)
        files[name] = path
    expected = {f"{r['feed']}/{r['name']}-{r['version']}.apk" for r in rows}
    expected.update(f"{feed}/packages.adb" for feed in PLAN["INDICES"])
    if set(files) != expected:
        raise ValueError("Bundle members differ from the approved manifest")
    prior = (CACHE / "live-dry-run.log").read_text()
    PLAN["check_solver"](prior, rows)
    solve = prior.split("BEGIN_SIMULATION\n")[1].split("\nEND_SIMULATION")[0]
    for name, data in {
        "bundle-id": SUMS_HASH + "\n", "expected-solver": solve + "\n", "firewall-closed": CLOSED,
        "expected-packages": "".join(f"{r['name']}={r['version']}\n" for r in rows),
    }.items():
        path = tmp / name
        path.write_text(data)
        files[name] = path
    files.update({"volume-guard": SMB / "volume-guard.sh", "smb.conf": SMB / "ksmbd.conf"})
    return PLAN["SUPPORT"]["bundle"](files)


def pinned_ssh(tmp):
    if socket.gethostname() != "wilko-pc":
        raise ValueError("Run this from the wired wilko-pc")
    source = TRANSPORT["wired_source"]()
    trust = tmp / "known_hosts"
    trust.write_text(TRANSPORT["pinned_key"](Path.home() / ".ssh/known_hosts"))
    args = ["ssh", "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(Path.home() / ".ssh/wilko-openwrt")]
    for opt in (f"UserKnownHostsFile={trust}", "GlobalKnownHostsFile=/dev/null", "HostKeyAlgorithms=ssh-ed25519",
                "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "BatchMode=yes", "IdentitiesOnly=yes",
                "IdentityAgent=none", "PreferredAuthentications=publickey", "ClearAllForwardings=yes",
                "ForwardAgent=no", "ConnectTimeout=6", "ServerAliveInterval=10", "ServerAliveCountMax=6"):
        args += ["-o", opt]
    return args + ["root@" + TRANSPORT["ROUTER"]]


class Client:
    """Single-process, single-account SMB client using the workstation's Samba library."""
    def __init__(self, user, password):
        C = ctypes
        lib = C.CDLL(ctypes.util.find_library("smbclient") or "libsmbclient.so.0", use_errno=True)
        cbtype = C.CFUNCTYPE(None, C.c_char_p, C.c_char_p, C.c_void_p, C.c_int,
                             C.c_void_p, C.c_int, C.c_void_p, C.c_int)

        def auth(server, share, domain, nd, username, nu, secret, np):
            for dest, cap, value in ((domain, nd, b"WORKGROUP"), (username, nu, user.encode()), (secret, np, password)):
                if cap > 0:
                    value = value[:cap - 1] + b"\x00"
                    C.memmove(dest, value, len(value))

        self.callback = cbtype(auth)
        lib.smbc_init.argtypes = [cbtype, C.c_int]
        lib.smbc_open.argtypes = [C.c_char_p, C.c_int, C.c_uint]
        lib.smbc_read.argtypes = lib.smbc_write.argtypes = [C.c_int, C.c_void_p, C.c_size_t]
        lib.smbc_read.restype = lib.smbc_write.restype = C.c_ssize_t
        lib.smbc_close.argtypes = [C.c_int]
        lib.smbc_unlink.argtypes = lib.smbc_opendir.argtypes = [C.c_char_p]
        lib.smbc_closedir.argtypes = [C.c_int]
        self.lib = lib
        self.checked(lib.smbc_init(self.callback, 0))

    @staticmethod
    def checked(value):
        if value < 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        return value

    @contextlib.contextmanager
    def open(self, uri, flags):
        fd = self.checked(self.lib.smbc_open(uri, flags, 0o600))
        try:
            yield fd
        finally:
            self.checked(self.lib.smbc_close(fd))


class AccessPolicyError(RuntimeError):
    pass


def run_step(ssh, script, payload=b""):
    # Dropbear can reject large SSH exec requests. Send the script on stdin.
    # For steps that also consume stdin, read exactly the script prefix into
    # private router tmpfs. The package tar or password record follows it.
    code = script.encode("utf-8")
    command = "sh -s"
    if payload:
        bootstrap = r"""
set -eu
umask 077
[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]
awk '$5=="/tmp" && $4=="/" && $(NF-2)=="tmpfs" {ok++} END{exit !(ok==1)}' /proc/self/mountinfo
step=$(mktemp /tmp/wilko-smb-step.XXXXXX)
trap 'rm -f "$step"' EXIT
dd bs=1 count="$1" of="$step" 2>/dev/null
printf '%s  %s\n' "$2" "$step" | sha256sum -cs -
sh "$step"
"""
        command = shlex.join(["sh", "-c", bootstrap, "wilko-step", str(len(code)), sha256(code).hexdigest()])
    else:
        # Parse the whole function before running commands that might read stdin.
        code = b"wilko_step() {\n" + code + b"\n}\nwilko_step\n"
    return subprocess.run([*ssh, command], input=code + payload, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def guest_denied():
    # Do not reuse the authenticated client's SMB connection cache.
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:
        try:
            client = Client("guest", b"")
            fd = client.lib.smbc_opendir(SHARE.encode())
            if fd < 0 and ctypes.get_errno() in (errno.EACCES, errno.EPERM):
                os._exit(0)
            if fd >= 0:
                client.lib.smbc_closedir(fd)
        finally:
            os._exit(1)
    if os.waitpid(pid, 0)[1]:
        raise AccessPolicyError("Guest denial did not return an access-denied result")


def acceptance(remote, note, password):
    guest_denied()
    note("PASS guest listing denied")
    client = Client(USER, password)
    filename = "wilko-acceptance-" + secrets.token_hex(12) + ".bin"
    data = secrets.token_bytes(97)
    digest = sha256(data).hexdigest()
    uri = (SHARE + filename).encode()
    created = False
    try:
        with client.open(uri, os.O_CREAT | os.O_EXCL | os.O_WRONLY) as fd:
            created = True
            if client.checked(client.lib.smbc_write(fd, data, len(data))) != len(data):
                raise IOError("Short SMB write")
        probe = "/mnt/nas/shared/" + filename
        remote(f"""/usr/libexec/wilko-smb-guard storage
ucode -e 'import * as fs from "fs"; let s=fs.lstat(ARGV[0]); if(s?.type!="file" || s.dev.major!=179 || s.dev.minor!=3) exit(1); print("Physical file on p3 179:3\\n");' {probe}
echo '{digest}  {probe}' | sha256sum -c -
""")
        with client.open(uri, os.O_RDONLY) as fd:
            buffer = ctypes.create_string_buffer(len(data) + 1)
            n = client.checked(client.lib.smbc_read(fd, buffer, len(buffer)))
            if n != len(data) or buffer.raw[:n] != data:
                raise IOError("SMB readback mismatch")
    finally:
        if created:
            client.checked(client.lib.smbc_unlink(uri))
    remote(f'/usr/libexec/wilko-smb-guard storage\n[ ! -e {probe} ]\n')
    note(f"PASS authenticated SMB create/read/delete, p3 179:3, SHA256 {digest}")


def wan_test(remote, note):
    info = remote(r"""dev=$(awk '$2=="00000000"{print $1;exit}' /proc/net/route)
ubus call network.interface dump | ucode -e 'import * as fs from "fs"; let s=json(fs.readfile("/dev/stdin")); for(let i in s.interface){ if(i.up && i.l3_device==ARGV[0] && length(i["ipv4-address"])) print("WAN_ADDR ",i["ipv4-address"][0].address,"\n"); }' "$dev"
""")
    address = re.search(r"^WAN_ADDR ([0-9.]+)$", info, re.M)
    if not address:
        return False
    target = str(ipaddress.IPv4Address(address[1]))
    route, = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "get", target]))
    if route.get("dev") == TRANSPORT["WIRED"] or not route.get("prefsrc"):
        return False
    def counter():
        rules = remote("nft -n list chain inet fw4 wilko_smb_input")
        return int(re.search(r'iifname != "br-lan" tcp dport 445 counter packets (\d+) bytes \d+ drop', rules)[1])
    before = counter()
    with socket.socket() as sock:
        sock.settimeout(2)
        sock.bind((route["prefsrc"], 0))
        if sock.connect_ex((target, 445)) == 0:
            raise AccessPolicyError("SMB reachable on upstream connection")
    passed = counter() > before
    if passed:
        note("PASS upstream TCP 445 denied, router non-LAN drop counter increased")
    return passed


def save_acceptance(run, available, wan_pass):
    report = REPORTS.parent / "SMB-SHARE.md"
    history = REPORTS.parent / "History" / ("before-" + run.name)
    history.mkdir(mode=0o700)
    original = report.read_text()
    shutil.copy2(report, history / report.name)
    heading, body = original.split("\n", 1)
    wan = "The upstream probe incremented the non-LAN firewall drop counter." if wan_pass else "The active upstream test remains unverified."
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    text = (f"{heading}\n\n**{stamp}. WILKO is online.** A wired SMB client wrote a disposable file. "
            f"The router verified its hash and device 179:3, and the client read and deleted it. "
            f"P2 had {available:,} KiB ({available/1048576:.3f} GiB) available for apps. "
            f"Guest access was denied. {wan} "
            f"[Deployment evidence](SMB-SHARE/{run.name}/result.log)\n\n## Previous observations\n" + body)
    draft = history / "report.tmp"
    draft.write_text(text)
    if report.read_text() != original:
        raise RuntimeError("Shared report changed. The complete live result is in the deployment log.")
    os.replace(draft, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--check", action="store_true", help="validate bundle, native solver and wired identity only")
    phase.add_argument("--stage-only", action="store_true", help="install and stage the approved share before private credential entry")
    args = parser.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with tempfile.TemporaryDirectory(prefix="wilko-smb-") as temp:
        tmp = Path(temp)
        payload = assemble(tmp)
        ssh = pinned_ssh(tmp)
        with (REPORTS / ".deploy.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run = Path(tempfile.mkdtemp(prefix="check-" if args.check else "deploy-", dir=REPORTS))
            print(f"Private evidence: {run}", flush=True)
            log = run / "result.log"
            def note(s):
                print(s.strip(), flush=True)
                with log.open("a") as out:
                    print(datetime.now(timezone.utc).isoformat(), s.strip(), file=out)
            boot = ""
            def remote(body, data=b"", sensitive=False):
                guard = GUARDS
                if boot:
                    guard += f'\n[ "$boot" = {shlex.quote(boot)} ] || die "Boot changed"\n'
                proc = run_step(ssh, guard + "\n" + body, data)
                output = proc.stdout.decode(errors="replace")
                if not sensitive and output:
                    note(output)
                if proc.returncode:
                    raise RuntimeError(f"Guarded router step stopped (exit {proc.returncode})")
                return output
            raw = remote(CHECK)
            boot = re.search(r"^BOOT ([a-f0-9-]{36})$", raw, re.M)[1]
            remote('test "$(id -u)" = 0 && echo "Verified root over pinned wired SSH"')
            # Check the exact forwarding hook syntax against the running kernel
            # via nft check mode (no applied rules or changes to existing chains).
            remote("""nft -c -f - <<'NFT'
table inet wilko_smb_syntax_check {
    chain input { type filter hook input priority -10; policy accept; iifname != "br-lan" tcp dport 445 counter drop; }
}
NFT
""")
            installed = remote('if db info -e ksmbd-server >/dev/null; then echo INSTALLED; else echo ABSENT; fi').strip()
            if installed == "ABSENT":
                simulation = remote(PLAN["SIMULATE"], payload)
                PLAN["check_solver"](simulation, PLAN["manifest"]())
            else:
                remote('test -f /etc/wilko-smb/plan && db info -e ksmbd-server=3.5.6-r1 >/dev/null')
            # Fail before installation if the workstation lacks client/crypto support.
            if not ctypes.util.find_library("smbclient"):
                raise OSError("Workstation Samba client library unavailable")
            md4 = ["openssl", "dgst", "-provider", "legacy", "-md4", "-binary"]
            if subprocess.check_output(md4, input=b"").hex() != "31d6cfe0d16ae931b73c59d7e0c089c0":
                raise OSError("Workstation SMB password encoding unavailable")
            if args.check:
                if installed == "ABSENT":
                    remote("WILKO_SMB_CHECK_ONLY=1\n" + (SMB / "stage.sh").read_text(), payload)
                note("PASS read-only wired preflight")
                return
            if args.stage_only:
                remote((SMB / "stage.sh").read_text(), payload)
                remote(CHECK + '\ndf -Pk /mnt/nas\n')
                return
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise ValueError("Run in a private interactive terminal on wired wilko-pc")
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("SMB password for wilko-smb (new for first setup): ")
            if not password or password != getpass.getpass("Confirm SMB password: "):
                raise ValueError("Password empty or confirmation differs")
            encoded = password.encode("utf-8")
            if len(encoded) >= 128 or "\x00" in password:
                raise ValueError("Choose an SMB password under 128 UTF-8 bytes without NUL")
            # Native ksmbdpwd.db record. No plaintext in argv, files or logs.
            rawhash = subprocess.check_output(md4, input=password.encode("utf-16le"))
            record = USER.encode() + b":" + base64.b64encode(rawhash) + b"\n"
            guarded = False
            try:
                stage = remote((SMB / "stage.sh").read_text(), payload)
                guarded = "SETUP_ALREADY_ONLINE" not in stage
                remote((SMB / "activate.sh").read_text(), record)
                for i in range(10):
                    try:
                        with socket.create_connection((TRANSPORT["ROUTER"], 445), timeout=2,
                                                      source_address=(TRANSPORT["wired_source"](), 0)):
                            break
                    except OSError:
                        if i == 9:
                            raise
                        time.sleep(1)
                acceptance(remote, note, encoded)
                wan_pass = wan_test(remote, note)
                if not wan_pass:
                    note("Upstream active probe unverified; firewall rule confirmed. See transcript.")
                final = remote('/usr/libexec/wilko-smb-guard pin\n' + CHECK + '\ndf -Pk /mnt/nas')
                policy = r"^(?:[a-f0-9]{64}  /rwm/upper/etc/config/fstab|(?:EXTROOT_POLICY|RWM_POLICY) [a-f0-9]{64})$"
                original_policy = re.findall(policy, raw, re.M)
                if len(original_policy) != 3 or re.findall(policy, final, re.M) != original_policy:
                    raise RuntimeError("Extroot or internal recovery policy differs from preflight")
                free = int(re.search(r"^/dev/mmcblk0p2\s+\d+\s+\d+\s+(\d+)\s+\d+%\s+/overlay$", final, re.M)[1])
                note("PASS WILKO online; authenticated test file verified on p3 and removed via SMB")
            except BaseException as error:
                if guarded or isinstance(error, AccessPolicyError):
                    remote(QUIESCE)
                raise
            save_acceptance(run, free, wan_pass)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        sys.exit("HOLD " + str(error))
