"""Build an exact Git revision and share the source and build receipt on main."""
import argparse
import datetime as dt
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[1]
REMOTES = {"git" + "@github.com:wedreampossible/DEV-NET.git", "https://github.com/wedreampossible/DEV-NET.git"}
OUTPUT = {
    "mobile": Path("projects/devnet-mobile/build/devnet-mobile-0.2.4.apk"),
    "router": Path("router/build/devnet-router-arm64.tar.gz"),
}
SOURCE_ROOTS = ("router/Scripts/", "projects/devnet-mobile/", "scripts/", "tools/")
SOURCE_EXT = {".py", ".go", ".sh", ".js", ".cjs", ".java", ".xml", ".css", ".html", ".uc", ".awk", ".c", ".h", ".kt", ".kts", ".gradle", ".svg", ".png", ".webp"}
PRIVATE = {".ssh", ".local", ".aws", ".codex", "secrets", "backups", "private", "credentials", "build", "__pycache__"}
SECRET = re.compile(rb"(?m)^-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|(?:github_pat_|gh[pousr]_|tskey-(?:api|auth)-|sk-proj-)[A-Za-z0-9_-]{16,}")


def git(*args, **kwargs):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, **kwargs)


def read(*args):
    return git(*args, stdout=subprocess.PIPE).stdout.decode().strip()


def paths(*args):
    return [os.fsdecode(p) for p in git(*args, stdout=subprocess.PIPE).stdout.split(b"\0") if p]


def validate(path, data):
    p = Path(path)
    parts = set(s.lower() for s in p.parts)
    if (parts & PRIVATE or path.startswith(("router/Reports/", "router/Scripts/packages/"))
            or p.name.startswith((".env", "id_rsa", "id_ed25519", "credentials."))
            or p.suffix.lower() in {".log", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".apk", ".pass"}
            or SECRET.search(data)):
        raise ValueError(f"Private material in {path}. Remove it from the shared change before publishing.")


def capture_source(target):
    git("add", "--update", "--", ".")
    untracked = paths("ls-files", "--others", "--exclude-standard", "-z")
    new = [p for p in untracked if p.startswith(SOURCE_ROOTS) and Path(p).suffix in SOURCE_EXT]
    remaining = sorted(set(untracked) - set(new))
    if remaining:
        raise ValueError("Review these new files before building. Stage project files or ignore local files:\n"
                         + "\n".join(remaining))
    for p in new:
        if (ROOT / p).is_symlink():
            raise ValueError(f"Review and explicitly stage this new symlink: {p}")
        validate(p, (ROOT / p).read_bytes())
    if new:
        git("add", "--", *new)
    for p in paths("diff", "--cached", "--no-renames", "--diff-filter=ACMT", "--name-only", "-z"):
        validate(p, git("show", ":" + p, stdout=subprocess.PIPE).stdout)
    if read("diff", "--cached", "--name-only"):
        git("commit", "-m", f"Capture project source for {target} build")
    return read("rev-parse", "HEAD")


def ancestor(a, b):
    result = subprocess.run(["git", "merge-base", "--is-ancestor", a, b], cwd=ROOT)
    if result.returncode not in (0, 1):
        raise RuntimeError("Could not compare the local and remote branches.")
    return result.returncode == 0


def update():
    git("fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main")
    remote = "refs/remotes/origin/main"
    if ancestor(remote, "HEAD"):
        return
    if ancestor("HEAD", remote):
        git("merge", "--ff-only", remote)
        return
    if read("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Both devices have new commits and this checkout has edits. Commit the edits, then run sync.")
    # Test the merge before touching the worktree. A conflict leaves both histories intact.
    merged = subprocess.run(["git", "merge-tree", "--write-tree", "HEAD", remote],
                            cwd=ROOT, stdout=subprocess.DEVNULL)
    if merged.returncode:
        raise ValueError("The devices changed overlapping lines. Resolve the merge with origin/main, then run sync.")
    git("merge", "--no-edit", remote)


def publish():
    for attempt in range(3):
        update()
        if read("rev-parse", "HEAD") == read("rev-parse", "origin/main"):
            return
        # Include manually committed changes in the privacy check, even if a later commit deleted them.
        seen = set()
        for rev in read("rev-list", "origin/main..HEAD").splitlines():
            for path in paths("diff-tree", "--root", "-m", "--no-commit-id", "-r", "--no-renames",
                              "--diff-filter=ACMT", "--name-only", "-z", rev):
                blob = read("rev-parse", rev + ":" + path)
                if (path, blob) not in seen:
                    validate(path, git("cat-file", "blob", blob, stdout=subprocess.PIPE).stdout)
                    seen.add((path, blob))
        last_remote = read("rev-parse", "origin/main")
        pushed = subprocess.run(["git", "push", "--porcelain", "origin", "HEAD:refs/heads/main"], cwd=ROOT)
        if pushed.returncode == 0:
            return
        if attempt == 2 or read("ls-remote", "origin", "refs/heads/main").split()[0] == last_remote:
            raise RuntimeError("Push did not complete. Local commits are saved. Run sync to retry.")



def retain_for_backup(artifact, digest):
    # The shared output filename may be reused before the laptop comes online.
    cache = Path.home() / ".local/state/devnet-build-artifacts"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    blob = cache / digest
    if blob.is_file():
        with blob.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == digest:
                return
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
        tmp = Path(f.name)
    try:
        shutil.copyfile(artifact, tmp)
        with tmp.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("Artifact changed while retaining the build for backup")
            os.fsync(f.fileno())
        tmp.replace(blob)
    finally:
        tmp.unlink(missing_ok=True)


def build(target):
    backup_config = Path.home() / ".config/devnet-build-backup"
    laptop_backup = (backup_config / "config.json").is_file()
    retain = laptop_backup or (backup_config / "retain").is_file()
    rev = capture_source(target)
    # All compilers consume only the committed source, including when an editor changes a local file mid-build.
    artifact = OUTPUT[target]
    with tempfile.TemporaryDirectory(prefix="devnet-build-") as tmp:
        tmp = Path(tmp)
        tree = tmp / "source"
        tree.mkdir()
        git("archive", "--output=" + str(tmp / "source.tar"), rev)
        subprocess.run(["tar", "-xf", tmp / "source.tar", "-C", tree], check=True)
        env = os.environ.copy()
        if target == "mobile":
            env["DEVNET_SIGNING_DIR"] = str(ROOT / "projects/devnet-mobile/.local")
            cmd = ["sh", "projects/devnet-mobile/compile.sh"]
        else:
            cmd = [sys.executable, "router/compile.py"]
        result = subprocess.run(cmd, cwd=tree, env=env)
        finished = dt.datetime.now(dt.timezone.utc)
        status = "passed" if result.returncode == 0 else "failed"
        lines = [f"# {target.title()} build {status}", "", f"Finished at {finished.isoformat(timespec='seconds')}.",
                 "", f"[Source commit {rev[:8]}](https://github.com/wedreampossible/DEV-NET/commit/{rev})",
                 "", f"Build exit code: {result.returncode}"]
        if result.returncode == 0:
            out = ROOT / artifact
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as dest:
                copy = Path(dest.name)
            try:
                shutil.copyfile(tree / artifact, copy)
                with copy.open("rb") as f:
                    digest = hashlib.file_digest(f, "sha256").hexdigest()
                size = copy.stat().st_size
                if retain:
                    try:
                        retain_for_backup(copy, digest)
                    except (OSError, ValueError) as exc:
                        print("Could not cache this build for a delayed backup:", exc, file=sys.stderr)
                os.replace(copy, out)
            finally:
                copy.unlink(missing_ok=True)
            lines += ["", f"Artifact: `{artifact.name}`", f"Bytes: {size}", f"SHA-256: `{digest}`"]
        name = finished.strftime("%Y%m%dT%H%M%SZ") + f"-{target}-{uuid.uuid4().hex[:10]}.md"
        receipt = Path("reports/builds") / name
        (ROOT / receipt.parent).mkdir(exist_ok=True, parents=True)
        (ROOT / receipt).write_text("\n".join(lines) + "\n")
        git("add", "--", str(receipt))
        git("commit", "--only", "-m", f"{target.title()} build {status} from {rev[:8]}", "--", str(receipt))
        print("Build receipt:", receipt, flush=True)
        if result.returncode == 0 and laptop_backup:
            # The background job can retry independently after this build releases its lock.
            try:
                subprocess.run(["systemctl", "--user", "start", "--no-block", "devnet-build-backup.service"],
                               timeout=5, check=True)
            except (OSError, subprocess.SubprocessError) as exc:
                print("Backup wake-up deferred to the laptop timer:", exc, file=sys.stderr)
    publish()
    print("Shared on GitHub:", read("rev-parse", "HEAD"), flush=True)
    if target == "mobile" and result.returncode == 0:
        config = Path.home() / ".config/devnet/apk-publisher.json"
        if config.is_file():
            subprocess.run([sys.executable, str(ROOT / "tools/publish-mobile.py"), str(out), str(config)], check=True)
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("sync", *OUTPUT))
    action = parser.parse_args().action
    if (read("rev-parse", "--show-toplevel") != str(ROOT) or read("branch", "--show-current") != "main"
            or read("remote", "get-url", "origin") not in REMOTES
            or read("remote", "get-url", "--push", "origin") not in REMOTES):
        raise ValueError("Run this from the DEV-NET main checkout with the project GitHub remote.")
    gitdir = Path(read("rev-parse", "--absolute-git-dir"))
    with (gitdir / "devnet-build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if any((gitdir / name).exists() for name in
               ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer")):
            raise ValueError("Finish the current Git operation before syncing.")
        if action == "sync":
            publish()
            print("Shared main:", read("rev-parse", "HEAD"))
            return 0
        before = read("rev-parse", "HEAD")
        update()
        if before != read("rev-parse", "HEAD"):
            # Run the entry point that just arrived from the other device.
            os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), action])
        return build(action)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
