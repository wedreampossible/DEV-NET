"""Verify and package a completed Slate AX ImageBuilder run into an offline laptop kit."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess as sp
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
BOARD = "glinet_gl-axt1800"
SIGNER = "8A8BC12F46B836C0F9CDB36F1D53D1877742E911"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def get_ubi(image, vol):
    blocks = {}
    for start in range(0, len(image), 131072):
        block = image[start:start + 131072]
        if len(block) != 131072 or block[:4] != b"UBI#":
            raise ValueError("Invalid erase block in recovery image")
        header, data = struct.unpack_from(">II", block, 16)
        vid, index = struct.unpack_from(">II", block, header + 8)
        if vid == vol:
            if index in blocks:
                raise ValueError("Duplicate logical erase block")
            blocks[index] = block[data:]
    return b"".join(blocks[i] for i in range(len(blocks)))


def package(ib, pilot, files, out):
    target = ib / "bin/targets/qualcommax/ipq60xx"
    profile = json.loads((target / "profiles.json").read_text())["profiles"][BOARD]
    evidence = pilot / "release-evidence"
    builder = next((pilot / "build-inputs").glob("openwrt-imagebuilder-*.tar.zst"))
    if out.exists():
        raise ValueError("Choose a new output folder")
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        key = work / "key.gpg"
        sp.run(["gpg", "--batch", "--dearmor", "-o", key, evidence / "signer.asc"], check=True)
        status = sp.check_output(["gpgv", "--status-fd", "1", "--keyring", key,
                                  evidence / "sha256sums.asc", evidence / "sha256sums"], text=True)
        if not any(line.startswith("[GNUPG:] VALIDSIG ") and SIGNER in line.split() for line in status.splitlines()):
            raise ValueError("Unexpected OpenWrt release signer")
        signed = {line.split()[1].lstrip("*"): line.split()[0] for line in (evidence / "sha256sums").read_text().splitlines()}
        if sha(builder) != signed[builder.name] or sha(evidence / "profiles.json") != signed["profiles.json"]:
            raise ValueError("Upstream release input checksum mismatch")
        kit = work / "kit"
        image_dir = kit / "firmware"
        image_dir.mkdir(parents=True)
        images = {}
        for spec in profile["images"]:
            name = spec["name"]
            if Path(name).name != name or BOARD not in name:
                raise ValueError("Unexpected image name")
            shutil.copyfile(target / name, image_dir / name)
            images[name] = sha(image_dir / name)
            if images[name] != spec["sha256"]:
                raise ValueError("ImageBuilder output checksum mismatch")
        factory = next(image_dir.glob("*factory.ubi")).read_bytes()
        if not next(image_dir.glob("*factory.bin")).read_bytes().startswith(factory):
            raise ValueError("Factory and recovery volumes differ")
        sysupgrade = next(image_dir.glob("*sysupgrade.bin"))
        host = ib / "staging_dir/host/bin"
        meta = json.loads(sp.check_output([host / "fwtool", "-i", "/dev/stdout", sysupgrade]))
        if "glinet,gl-axt1800" not in meta["supported_devices"] or meta["version"]["target"] != "qualcommax/ipq60xx":
            raise ValueError("Firmware board or target mismatch")
        with tarfile.open(sysupgrade) as archive:
            root = archive.extractfile("sysupgrade-" + BOARD + "/root").read()
            kernel = archive.extractfile("sysupgrade-" + BOARD + "/kernel").read()
        used = struct.unpack_from("<Q", root, 40)[0]
        if root[:4] != b"hsqs" or not 0 < used <= len(root) or get_ubi(factory, 1)[:used] != root[:used] or not get_ubi(factory, 0).startswith(kernel):
            raise ValueError("Packaged factory payload differs from sysupgrade")
        squash = work / "root.squashfs"
        squash.write_bytes(root)
        unsquash = host / "unsquashfs4"
        for path in files.rglob("*"):
            if path.is_file() and sp.check_output([unsquash, "-cat", squash, path.relative_to(files)]) != path.read_bytes():
                raise ValueError("Embedded application mismatch: " + path.name)
        listed = sp.check_output([unsquash, "-ls", squash], text=True)
        for forbidden in ("etc/dropbear/authorized_keys", "etc/uci-defaults/98-vm-test", "etc/tailscale/tailscaled.state",
                          "etc/shadow-", "etc/devnet-unit/layout", "etc/devnet-web/studio.pem"):
            if ("squashfs-root/" + forbidden) in listed.splitlines():
                raise ValueError("Unexpected enrollment state in image: " + forbidden)
        cfg = {"board": "glinet,gl-axt1800", "release": meta["version"]["version"], "images": images}
        (kit / "kit.json").write_text(json.dumps(cfg, indent=2) + "\n")
        for name in ("laptop.py", "START-HERE.md", "rebuild.sh"):
            shutil.copy2(HERE / name, kit / name)
        inputs = kit / "inputs"
        inputs.mkdir()
        shutil.copyfile(builder, inputs / builder.name)
        shutil.copytree(evidence, inputs / "upstream-release")
        shutil.copyfile(pilot / "package-lock.txt", inputs / "package-lock.txt")
        shutil.copyfile(next(target.glob("*.manifest")), kit / "installed-packages.txt")
        sp.run(["tar", "--zstd", "-cf", inputs / "files.tar.zst", "-C", files, "."], check=True)
        sp.run(["tar", "--zstd", "-cf", inputs / "packages.tar.zst", "-C", ib, "dl"], check=True)
        (kit / "SHA256SUMS").write_text("".join(sha(p) + "  " + p.relative_to(kit).as_posix() + "\n"
                                               for p in sorted(kit.rglob("*")) if p.is_file()))
        sp.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=kit, check=True)
        kit.rename(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("imagebuilder", "pilot", "overlay", "output"):
        parser.add_argument(arg, type=lambda s: Path(s).resolve())
    a = parser.parse_args()
    package(a.imagebuilder, a.pilot, a.overlay, a.output)
