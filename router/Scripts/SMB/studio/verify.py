#!/usr/bin/env python3
"""Exercise both SMB identities in isolated clients. All test data lives in one new folder."""
import ctypes
import errno
import getpass
import multiprocessing
import os
from pathlib import Path
import re
import runpy
import secrets
import tempfile

PROJECT = Path(__file__).resolve().parents[3]
SMB = runpy.run_path(str(PROJECT / "Scripts/smb-deploy-wired.py"))
BASE = b"smb://192.168.1.1/STUDIO/"
OWNER, BUDDY = "wilko-smb", "studio-buddy"


def client_process(user, password, pipe):
    try:
        cli = SMB["Client"](user, password.encode("utf-8"))
        C = ctypes
        for method, sig in (("smbc_rename", [C.c_char_p, C.c_char_p]), ("smbc_mkdir", [C.c_char_p, C.c_uint]),
                            ("smbc_rmdir", [C.c_char_p])):
            getattr(cli.lib, method).argtypes = sig
        while True:
            op, *args = pipe.recv()
            if op == "close":
                break
            uri = BASE + args[0].encode()
            try:
                if op == "open-root":
                    fd = cli.checked(cli.lib.smbc_opendir(BASE))
                    cli.checked(cli.lib.smbc_closedir(fd))
                elif op == "mkdir":
                    cli.checked(cli.lib.smbc_mkdir(uri, 0o700))
                elif op in ("create", "edit"):
                    flags = os.O_CREAT | os.O_EXCL if op == "create" else os.O_TRUNC
                    with cli.open(uri, os.O_WRONLY | flags) as fd:
                        if cli.checked(cli.lib.smbc_write(fd, args[1], len(args[1]))) != len(args[1]):
                            raise IOError("short SMB write")
                elif op == "read":
                    buf = C.create_string_buffer(len(args[1]) + 1)
                    with cli.open(uri, os.O_RDONLY) as fd:
                        n = cli.checked(cli.lib.smbc_read(fd, buf, len(buf)))
                        if buf.raw[:n] != args[1]:
                            raise IOError("SMB readback differs")
                elif op == "rename":
                    cli.checked(cli.lib.smbc_rename(uri, BASE + args[1].encode()))
                elif op == "rm":
                    cli.checked(cli.lib.smbc_unlink(uri))
                elif op == "rmdir":
                    cli.checked(cli.lib.smbc_rmdir(uri))
                elif op == "deny-wilko":
                    fd = cli.lib.smbc_opendir(b"smb://192.168.1.1/WILKO/")
                    if fd >= 0:
                        cli.lib.smbc_closedir(fd)
                        raise ValueError("buddy could open WILKO")
                    if C.get_errno() not in (errno.EACCES, errno.EPERM):
                        raise OSError(C.get_errno(), "expected access denied opening WILKO")
                else:
                    raise ValueError("unknown SMB operation")
                pipe.send(None)
            except Exception as exc:
                pipe.send(f"{user} {op}: {exc}")
    finally:
        pipe.close()


def verify(owner_password, buddy_password):
    ctx = multiprocessing.get_context("spawn")
    sessions = []
    token = "studio-proof-" + secrets.token_hex(12)
    nested, deep = token + "/buddy", token + "/buddy/deep"
    owner_file, buddy_file = token + "/from-owner", deep + "/from-buddy"
    renamed_owner, moved_owner = token + "/owner-renamed", nested + "/moved-owner"
    renamed_buddy, moved_buddy = deep + "/buddy-renamed", token + "/moved-buddy"
    moved_dir = token + "/moved-dir"
    created = False
    def command(i, op, *args):
        pipe, p = sessions[i]
        pipe.send((op, *args))
        if not pipe.poll(30):
            raise TimeoutError(f"SMB {op} did not respond")
        problem = pipe.recv()
        if problem:
            raise RuntimeError(problem)
    with tempfile.TemporaryDirectory() as tmp:
        ssh = SMB["pinned_ssh"](Path(tmp))
        def remote(body):
            result = SMB["run_step"](ssh, 'set -eu\n[ "$(cat /tmp/sysinfo/board_name)" = glinet,gl-axt1800 ]\n/usr/libexec/wilko-studio-pin check\n' + body)
            result.check_returncode()
        remote("true")
        try:
            for user, password in ((OWNER, owner_password), (BUDDY, buddy_password)):
                parent, child = ctx.Pipe()
                p = ctx.Process(target=client_process, args=(user, password, child))
                p.start()
                child.close()
                sessions.append((parent, p))
            for i in (0, 1):
                command(i, "open-root", "")
            command(0, "mkdir", token)
            created = True
            command(0, "create", owner_file, b"owner original")
            command(1, "mkdir", nested)
            command(1, "mkdir", deep)
            command(1, "create", buddy_file, b"buddy original")
            for path, user, kind in ((token, OWNER, "directory"), (nested, BUDDY, "directory"),
                                     (deep, BUDDY, "directory"), (owner_file, OWNER, "file"), (buddy_file, BUDDY, "file")):
                assert re.fullmatch(r"[a-z0-9/-]+", path)
                mode = 0o2770 if kind == "directory" else 0o660
                remote(f"""gid=$(awk -F: '$1=="studio-rw"{{print $3}}' /etc/group)
ucode -e 'import * as fs from "fs"; let s=fs.lstat(ARGV[0]); exit(s?.type=="{kind}" && s.dev.major==179 && s.dev.minor==3 && s.uid==int(ARGV[1]) && s.gid==int(ARGV[2]) && (s.mode & 4095)=={mode} ? 0 : 1);' /mnt/nas/STUDIO/{path} "$(id -u {user})" "$gid"
""")
            for writer, creator, source, renamed, moved, original in (
                    (1, 0, owner_file, renamed_owner, moved_owner, b"owner original"),
                    (0, 1, buddy_file, renamed_buddy, moved_buddy, b"buddy original")):
                command(writer, "read", source, original)
                command(writer, "edit", source, b"edited by other user")
                command(creator, "read", source, b"edited by other user")
                command(writer, "rename", source, renamed)
                command(writer, "rename", renamed, moved)
                command(writer, "rm", moved)
            command(0, "rename", deep, moved_dir)
            command(0, "rmdir", moved_dir)
            command(0, "rmdir", nested)
            command(1, "rmdir", token)
            created = False
            command(1, "deny-wilko", "")
            remote(f'test ! -e /mnt/nas/STUDIO/{token}')
            print("PASS p3 ownership, shared group and inherited modes; both cross-account read/edit/rename/move/delete tests; buddy denied WILKO; probes removed")
        finally:
            if created:
                # Only remove the named children of the root we created. Never recurse into user data.
                for op, names in (("rm", [owner_file, buddy_file, renamed_owner, moved_owner, renamed_buddy, moved_buddy]),
                                  ("rmdir", [deep, nested, moved_dir, token])):
                    for name in names:
                        try:
                            command(0, op, name)
                        except (RuntimeError, OSError, EOFError):
                            pass
                print("Cleanup attempted for", token)
            for pipe, p in sessions:
                try:
                    pipe.send(("close",))
                except (EOFError, OSError):
                    pass
                pipe.close()
                p.join(2)
                if p.is_alive():
                    p.terminate()
                    p.join()


if __name__ == "__main__":
    verify(getpass.getpass("Existing wilko-smb password: "), getpass.getpass("studio-buddy password: "))
