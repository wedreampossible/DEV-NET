"""Exercise catch-up, exact artifacts and retries with a disconnected working checkout."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parent


class CollectorTests(unittest.TestCase):
    def test_catchup(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pc, remote, maker = (base / n for n in ("pc", "origin.git", "builder"))
            home = base / "home"
            home.mkdir()
            env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
            env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Fixture",
                       GIT_AUTHOR_EMAIL="build@example.invalid", GIT_COMMITTER_NAME="Fixture",
                       GIT_COMMITTER_EMAIL="build@example.invalid")
            def run(*args, cwd=None, check=True):
                return sp.run(args, cwd=cwd or base, env=env, capture_output=True, text=True, check=check)
            run("git", "init", "--bare", "-b", "main", remote)
            run("git", "clone", remote, maker)
            (maker / "tools").mkdir()
            for name in ("auto-backup.py", "backup-devnet.py"):
                shutil.copyfile(TOOLS / name, maker / "tools" / name)
            (maker / "source").write_text("the compiled revision")
            run("git", "add", ".", cwd=maker)
            run("git", "commit", "-m", "source", cwd=maker)
            run("git", "push", "origin", "main", cwd=maker)
            source = run("git", "rev-parse", "HEAD", cwd=maker).stdout.strip()
            run("git", "clone", remote, pc)
            kit = base / "kit"
            kit.mkdir()
            (kit / "firmware").write_bytes(b"kit")
            (kit / "SHA256SUMS").write_text(hashlib.sha256(b"kit").hexdigest()+"  firmware\n")
            pointer = home / ".local/state/devnet-wizard/current-kit"
            pointer.parent.mkdir(parents=True)
            pointer.write_text(str(kit))
            conf = home / ".config/devnet-build-backup/config.json"
            conf.parent.mkdir(parents=True)
            conf.write_text(json.dumps({"baseline": []}))
            cache = home / ".local/state/devnet-build-artifacts"
            cache.mkdir()
            reports = maker / "reports/builds"
            reports.mkdir(parents=True)
            items = []
            for i, target in enumerate(("router", "mobile", "mobile", "router")):
                body = ("artifact" + str(i)).encode()
                digest = hashlib.sha256(body).hexdigest()
                filename = "devnet-router-arm64.tar.gz" if target == "router" else "devnet-mobile-1.apk"
                name = f"20260101T00000{i}Z-{target}-{i:010x}"
                items.append((name, filename, digest, body))
                if i == 3:
                    text = "# Router build failed\n\nBuild exit code: 1\n"
                else:
                    text = (f"# {target.title()} build passed\n\n[Source](https://github.com/wedreampossible/DEV-NET/commit/{source})\n"
                            f"Build exit code: 0\nArtifact: `{filename}`\nBytes: {len(body)}\nSHA-256: `{digest}`\n")
                    (cache / digest).write_bytes(b"corrupt!" if i == 1 else body)
                (reports / (name + ".md")).write_text(text)
            run("git", "add", "reports", cwd=maker)
            run("git", "commit", "-m", "remote builds", cwd=maker)
            run("git", "push", "origin", "main", cwd=maker)
            cmd = [sys.executable, pc / "tools/auto-backup.py", "scan"]
            first = run(*cmd, check=False)
            self.assertNotEqual(first.returncode, 0)
            self.assertIn("Pending " + items[1][0], first.stderr)
            dest = home / "WILKO-SmartWAN/Backups/Build snapshots/Automatic"
            self.assertEqual({p.name for p in dest.iterdir()}, {items[0][0], items[2][0]})
            (cache / items[1][2]).write_bytes(items[1][3])
            run(*cmd)
            snapshots = {p.name: p.stat().st_ino for p in dest.iterdir()}
            self.assertEqual(set(snapshots), {i[0] for i in items[:3]})
            run(*cmd)
            self.assertEqual(snapshots, {p.name:p.stat().st_ino for p in dest.iterdir()})
            for name, filename, _, body in items[:3]:
                folder = dest / name
                self.assertEqual((folder / filename).read_bytes(), body)
                run("sha256sum", "--quiet", "-c", "SHA256SUMS", cwd=folder)
                with tarfile.open(folder / "build-source.tar.gz") as archive:
                    self.assertEqual(archive.extractfile("source").read(), b"the compiled revision")
            self.assertEqual(run("git", "rev-parse", "HEAD", cwd=pc).stdout.strip(), source)
            self.assertFalse((pc / "reports").exists())


if __name__ == "__main__":
    unittest.main()
