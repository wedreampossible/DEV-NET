"""Stage verified upstream images for the DEV-NET Slate AX pilot on a workstation."""
import argparse
import hashlib
from pathlib import Path
import sys
import tempfile
from urllib.request import urlopen

RELEASE = "25.12.6"
BASE = f"https://downloads.openwrt.org/releases/{RELEASE}/targets/qualcommax/ipq60xx/"
PREFIX = f"openwrt-{RELEASE}-qualcommax-ipq60xx-glinet_gl-axt1800-squashfs-"
# From the OpenWrt-signed release checksums and matching GL-AXT1800 profile.
IMAGES = {
    "factory.bin": (13369685, "a79357f0631a988de989f1737fb05dc7e3bc3d52a61c90ca5685b487b280b482"),
    "factory.ubi": (13369344, "77dd3bc94093d06da539c6d0b22284bb3e5a66dd0b6b695b6c2f6bbec1d7024a"),
    "sysupgrade.bin": (12667173, "efa0a939e069ff27be6837e8a1397960e1d7d48ed6a08c5620e6f07617485f31"),
}


def verify(path, size, digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"Unexpected file or size: {path}")
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch: {path}")


def prepare(destination, cache):
    destination.mkdir(parents=True, exist_ok=True)
    for suffix, (size, digest) in IMAGES.items():
        name = PREFIX + suffix
        target = destination / name
        if not target.exists():
            cached = cache / name if cache else None
            with tempfile.TemporaryDirectory(dir=destination) as tmp:
                stage = Path(tmp) / name
                source = cached.open("rb") if cached and cached.is_file() else urlopen(BASE + name, timeout=45)
                with source as src, stage.open("xb") as out:
                    left = size
                    while left:
                        chunk = src.read(min(left, 1024 * 1024))
                        if not chunk:
                            raise ValueError(f"Incomplete image: {name}")
                        out.write(chunk)
                        left -= len(chunk)
                    if src.read(1):
                        raise ValueError(f"Image exceeds expected size: {name}")
                verify(stage, size, digest)
                try:
                    target.hardlink_to(stage)
                except FileExistsError:
                    pass  # Another invocation may have staged this image.
        verify(target, size, digest)
        print(f"Verified {target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="Local workstation directory for the three images")
    parser.add_argument("--cache", type=Path, help="Prefer these existing images where available")
    args = parser.parse_args()
    prepare(args.destination, args.cache)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
