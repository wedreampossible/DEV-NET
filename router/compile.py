"""Test the router helpers locally and build a reproducible Linux/ARM64 bundle."""
import gzip
import os
import shutil
from pathlib import Path
import subprocess
import tarfile
import tempfile


def main():
    root = Path(__file__).resolve().parent
    scripts = root / "Scripts"
    dashboard = scripts / "Dashboard"
    targets = {
        "wilko-dashboard-speed": [dashboard / f for f in ("speed.go", "split_compare.go", "large_download.go")],
        "wilko-uplink-policy": [scripts / "SmartWAN/uplinks.go"],
        "wilko-usb-usage": [dashboard / "usb-usage/meter.go"],
        "devnet-media": [dashboard / "media" / f for f in ("admin.go", "guest.go", "library.go", "logins.go", "release.go", "unit.go")],
        "studio-default-acl": [scripts / "SMB/studio/default_acl.go"],
    }
    go = os.environ.get("GO", "go")
    env = dict(os.environ, GO111MODULE="off", GOWORK="off", CGO_ENABLED="0")
    node = shutil.which("node") or "/usr/lib/chatgpt/resources/node"
    subprocess.run([node, dashboard / "traffic/test-rates.cjs"], check=True)
    (root / "build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root / "build") as tmp:
        stage = Path(tmp)
        files = {f.relative_to(root).as_posix(): f for f in scripts.rglob("*") if f.is_file()}
        for name, sources in targets.items():
            tests = sorted(sources[0].parent.glob("*_test.go"))
            if tests:
                subprocess.run([go, "test", *sources, *tests], env=env, check=True)
            output = stage / name
            subprocess.run([go, "build", "-trimpath", "-ldflags=-s -w -buildid=", "-o", output, *sources],
                           env=dict(env, GOOS="linux", GOARCH="arm64"), check=True)
            files["bin/" + name] = output
        archive = stage / "devnet-router-arm64.tar.gz"
        with archive.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w|") as tar:
                for name, path in sorted(files.items()):
                    info = tar.gettarinfo(str(path), arcname=name)
                    info.uid = info.gid = info.mtime = 0
                    info.uname = info.gname = ""
                    info.mode = 0o755 if info.mode & 0o111 else 0o644
                    with path.open("rb") as src:
                        tar.addfile(info, src)
        archive.replace(root / "build" / archive.name)


if __name__ == "__main__":
    main()
